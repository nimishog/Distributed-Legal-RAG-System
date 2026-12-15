# Distributed Legal RAG System

Retrieval-Augmented Generation over a legal corpus, with sharded vector search
across three C++ shard nodes placed by consistent hashing. The same code runs
in two modes:

| Mode | Where | Transport | Vector storage |
|------|-------|-----------|----------------|
| **Serverless** (production) | AWS Lambda, `ap-south-1`; **scales to zero** | `lambda:Invoke` | In-memory shard snapshots loaded from S3 |
| **Local** (development) | `docker-compose` | Length-prefixed JSON over TCP | PostgreSQL 16 + pgvector (one per shard) |

The production design targets **10,000 users each sending one query every
5 seconds (2,000 req/s)**. When idle it costs nothing beyond storage. On the
current Lambda quota it has been measured at **~850 req/s of retrieval**
([load test on AWS](#load-test-on-aws-measured)). See
[docs/AWS_SERVERLESS.md](docs/AWS_SERVERLESS.md).

- **Frontend (Vercel):** https://distributed-legal-rag.vercel.app
- **Corpus:** [isaacus/legal-rag-bench](https://huggingface.co/datasets/isaacus/legal-rag-bench):
  passages from the Victorian (Australia) Criminal Charge Book

## Screenshots

An answered question, with numbered citations to the retrieved Charge Book
passages and the per-request timings (search 5 ms, answer generation 4.3 s):

![Chat: the elements of theft, with five cited sources](docs/images/chat-answer.png)

The landing page:

![Juris Core landing page](docs/images/landing.png)

Captured from the local stack (full corpus, snowflake-arctic-embed-s, answers
from Gemma 4 via the Gemini API) with `scripts/take_screenshots.py`.

---

## Architecture

### Serverless (production)

```
React SPA (Vercel) ──HTTPS──▶ Lambda Function URL (CORS, reserved-concurrency cap → 429)
  gateway Lambda  — FastAPI via Lambda Web Adapter
    answer cache (LRU → DynamoDB, TTL)  ── hit ──▶ response
    ONNX snowflake-arctic-embed-s embedding (384-d, fastembed)
    lambda:Invoke ─▶ router Lambda (C++)
                       ├─ parallel Invoke ─▶ shard-0 Lambda (C++)  ┐ snapshots of
                       ├─ parallel Invoke ─▶ shard-1 Lambda (C++)  ├ s3://…/corpus/<version>/
                       └─ parallel Invoke ─▶ shard-2 Lambda (C++)  ┘ (RF = 2)
                       merge: dedupe by id, top-k, `partial` if ≥ RF shards failed
    OpenAI gpt-4o-mini, or Gemma 4 via the Gemini API (or LLM_MODE=mock)
```

### Local (docker-compose)

```
React (Vite/nginx :5173) ─▶ FastAPI gateway :8000 ──TCP──▶ C++ router :8080
                                                    ├─▶ cpp_database_0 :8081 ─▶ postgres_0
                                                    ├─▶ cpp_database_1 :8082 ─▶ postgres_1
                                                    └─▶ cpp_database_2 :8083 ─▶ postgres_2
Prometheus :9090 · Grafana :3000 · exporters
```

| Component | Technology | Purpose |
|-----------|------------|---------|
| Frontend | React 18 + Vite | Chat UI, deployed on Vercel |
| API gateway | FastAPI | Embedding, answer cache, fail-fast concurrency limit, LLM orchestration |
| Router | C++17 | Consistent hashing, scatter-gather search, replicated writes (TCP mode) |
| Shard nodes | C++17 | pgvector-backed (TCP mode) or in-memory AVX2 scan (Lambda mode) |
| Embeddings | snowflake-arctic-embed-s via ONNX (fastembed) | 384-d, shared by ingestion and query time (`rag_common/`); chunks embedded with their section title |
| LLM | OpenAI gpt-4o-mini (default) or any OpenAI-compatible model, e.g. Gemma 4 | Answer generation with `[n]` citations |
| Infra | AWS SAM (`infra/`) | Lambda, S3, DynamoDB, budget alert |

---

## Quick start (local)

Prerequisites: Docker with the standalone **docker-compose** v2 binary,
Python 3.11+, Node 18+, CMake + g++ (for the C++ unit tests).

```bash
cp .env.example .env            # add an LLM key (OpenAI, or Gemini API for Gemma), or keep LLM_MODE=mock
make up                         # postgres ×3, db nodes ×3, router, gateway, frontend, monitoring
make ingest                     # full corpus (~4,900 passages) → chunk → embed → load via the router
make health

curl -X POST http://localhost:8000/api/ask -H 'Content-Type: application/json' \
  -d '{"question": "What must the prosecution prove for the offence of theft?"}'
```

- Frontend: http://localhost:5173
- Grafana: http://localhost:3000 (admin/admin)

### Retrieval benchmark

`legal-rag-bench` ships 100 questions, each labelled with the passage that
answers it. `make eval` sends them to the retrieval-only endpoint
(`POST /api/search`: embedding + sharded search, no LLM). It reports:
- **recall@1/3/5/10** (how often the right passage is in the top k);
- **MRR@10** (how high it ranks);
- client-side latency.

```bash
make eval                         # local stack
make eval URL=<GatewayUrl>        # deployed stack
```

Results are written to `eval/results/retrieval-<timestamp>.json`. Ingest the
full corpus first (the default), otherwise relevant passages may be missing.

To compare models, chunking or hybrid search without the stack, use the
offline harness (`eval/offline_eval.py`). Results and method:
[docs/RETRIEVAL_EXPERIMENTS.md](docs/RETRIEVAL_EXPERIMENTS.md). Switching
from all-MiniLM-L6-v2 to snowflake-arctic-embed-s with title-prefixed chunks
raised recall@5 from 0.33 to 0.42 offline. **Re-ingest after changing the
embedding model.**

### Capacity benchmark (local, no cloud cost)

`make bench-up` (add `GPU=1` for GPU embeddings), then `make bench-ingest`,
then `make bench-local`. This runs a stepped k6 test with k6 pinned to its
own CPU threads and reports the highest request rate that meets every
steady-state threshold. See [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

Measured on a Ryzen 7 7840HS, with the stack on 6 cores and the mock LLM
(retrieval only, `/api/search`), steps of 250 / 500 / 1,000 req/s:

| Query embeddings | Model (commit, date) | Sustained | Steady p95 | recall@5 / recall@10 |
|---|---|---|---|---|
| CPU (ONNX) | arctic-embed-s (`510118c`, 2026-12-10) | 250 req/s (≈ 1,250 users) | 37 ms | 0.42 / 0.48 |
| GPU (RTX 4060 Laptop) | arctic-embed-s (`510118c`, 2026-12-10) | 500 req/s (≈ 2,500 users) | 19 ms | 0.42 / 0.48 |
| _Before:_ CPU (ONNX) | all-MiniLM-L6-v2 (`657dcf3`, 2026-12-09) | 500 req/s (≈ 2,500 users) | 38 ms | 0.34 / 0.42 |
| _Before:_ GPU (RTX 4060 Laptop) | all-MiniLM-L6-v2 (`657dcf3`, 2026-12-09) | 1,000 req/s (≈ 5,000 users) | 164 ms | 0.35 / 0.42 |

Between the two runs the highest passing step halved on both CPU and GPU,
while recall@5 rose from 0.34 to 0.42. The runs also differ in code (router
changes in `510118c`), so the drop is not attributed to the model alone.
The 2,000 req/s target is not met locally: the stack's CPU threads saturate
first. Details: [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

### Load test on AWS (measured)

Run on 2026-12-15 against the production stack (`d09f432`) with
[`load-test.yml`](.github/workflows/load-test.yml): k6 on a GitHub-hosted
runner in the US, the `users_10k` scenario retrieving from `/api/search`
(embedding + sharded C++ search, no LLM), unique questions so the cache is
never hit. It warmed up for 2 min, ramped for 5 min, held **1,500 req/s offered**
for 10 min, then ramped down: 1.23M requests in total.
[Run log](https://github.com/nimishog/Distributed-Legal-RAG-System/actions/runs/49670786413).

| Steady phase (10 min) | Result |
|---|---|
| Offered load | 1,500 req/s (900,000 requests) |
| **Served successfully** | **~850 req/s** (509,280 requests, 0 empty results) |
| Rejected | 43 %: HTTP 429 from Lambda, plus fast 503s once the gateway's circuit breaker opened |
| Client latency, successful requests | p50 320 ms · p95 390 ms · p99 414 ms (~200 ms of it is the US → Mumbai round trip) |
| Gateway Lambda duration | p50 107 ms · p95 179 ms |
| Query embedding (ONNX) | p50 63 ms · p95 88 ms |
| Sharded search (router → 3 shards) | p50 38 ms · p95 107 ms; router Lambda p50 14 ms, shard Lambda p50 2 ms |
| Load generator | 465 of 2,000 VUs used, no dropped iterations, so the runner was not the bottleneck |

**What limited it:** Lambda's invocation rate, not concurrency. Peak concurrency was 242
of the account's 400. Lambda also caps invocations at 10 × the concurrency
quota per second (4,000/s here). Each question invokes 5 functions (gateway,
router, 3 shards), so the ceiling is ~800 questions/s, matching what was
measured. The rejected requests failed fast instead of queueing, so the
latency of the requests that were served stayed flat. Reaching 2,000 req/s needs a quota of
at least 1,000 (an increase is pending). Batching the 3 shard calls into one
invocation would raise the ceiling further.

### Serverless parity check (local)

Runs the actual Lambda images through the Runtime Interface Emulator, using
snapshots built from your local ingestion:

```bash
INGEST_TARGET=snapshots make ingest   # writes data_ingestion/data/embedded_chunks.json
make shards                           # consistent-hash snapshots → data_ingestion/data/shards/
make serverless-up                    # gateway on :8001 using SEARCH_BACKEND=lambda
make serverless-health
```

---

## Gateway API

| Endpoint | Purpose |
|----------|---------|
| `POST /api/ask` | Question → cited answer, as one JSON response |
| `POST /api/ask/stream` | Same answer as Server-Sent Events: live progress, then the text as it is generated (used by the chat UI) |
| `POST /api/search` | Retrieval only: ranked passages, no LLM (used by the benchmarks) |
| `GET /health`, `/ready`, `/metrics` | Health, readiness, Prometheus metrics |

`/api/ask/stream` sends these events, in order:

```
status   {"stage": "understanding" | "searching" | "reading" | "writing", "passages": 5, "partial": false}
sources  {"citations": [...]}      every retrieved passage, numbered as in the prompt
delta    {"text": "..."}           the next piece of the answer
done     {...same body as /api/ask...}
error    {"status": 503, "detail": "...", "retry_after": 5}   instead of done, on failure
```

**Follow-up questions.** Both `/api/ask` endpoints accept the earlier turns:
`{"question": "...", "history": [{"question": "...", "answer": "..."}]}` (the
chat UI sends them; the gateway uses the last 4). A follow-up is first
rewritten by the LLM into a standalone question, which is what gets searched
(`standalone_question` in the response); if that rewrite fails, e.g. the
provider is overloaded, the previous question plus the follow-up is searched
instead. The answer prompt includes the conversation, but answers still come
only from the retrieved passages. Follow-ups are never cached.

**Saved conversations.** The chat UI saves conversations in the browser
(`localStorage`; nothing is stored on the server), lists them in the sidebar
by date, and lets users reopen, rename or delete them. A reopened chat sends
its own history, so follow-ups keep working days later. Up to 100 chats are
kept; if browser storage fills up, the oldest are removed first.

A cached answer arrives as a single `done`. Both endpoints share the answer
cache, the concurrency limit and the error mapping. The chat UI paces the
progress display (each stage shows for at least ~0.45 s) and reveals the
streamed text at the stream's average rate, so bursty provider output reads
as a steady flow.

On AWS the gateway's Function URL uses `InvokeMode: BUFFERED`, so the events
arrive together when the answer is complete: the UI still works (progress,
then a smooth reveal), but not token by token. Live streaming there needs
`InvokeMode: RESPONSE_STREAM` and `AWS_LWA_INVOKE_MODE=response_stream` on
the gateway; this has not been tested yet.

## Protocol

Both modes speak the same JSON protocol. Over TCP each message is framed as
`[uint32 big-endian length][JSON]`.

```
SEARCH:       {"op":"search","embedding":[384 floats],"top_k":10,"filter":{}}
INSERT:       {"op":"insert","id":"<uuid>","text":"...","embedding":[...],"metadata":{}}   (TCP mode)
BATCH_INSERT: {"op":"batch_insert","chunks":[{...}, ...]}                                (TCP mode)
DELETE:       {"op":"delete","ids":["<uuid>", ...]}                                       (TCP mode)
HEALTH:       {"op":"health"}

RESPONSE:     {"status":"ok","results":[{"id":"…","text":"…","score":0.92,"metadata":{}}],"partial":false}
ERROR:        {"status":"error","code":"INVALID_ARG|UPSTREAM_FAILED|INTERNAL","message":"..."}
```

How the router handles each operation:
- **health:** reports the shards as the router's background checks last saw
  them: `healthy` is true while at least one shard is up, `partial` when any
  is down, with a per-shard `shards` list. The gateway's `/health` uses it,
  so it turns unhealthy when no shard can serve searches. (Same fields as the
  router Lambda.)
- **search:** queries every healthy shard, dedupes by id (keeping the highest
  score) and returns the top-k. `partial` is true only when passages may be
  missing: at least as many shards failed (or are unhealthy) as the
  replication factor. With RF = 2, one shard down still gives full coverage.
- **insert / batch_insert:** each chunk goes to the 2 shards its own id hashes
  to (primary + replica). A batch can therefore fan out to every shard.
- **delete:** broadcast to every shard. If any shard is marked unhealthy the
  delete is refused (`UPSTREAM_FAILED`) rather than applied to the others, so
  the deleted chunk cannot reappear when that shard recovers. Deletes are
  idempotent; retry once the shard is back.

Every write is executed; the router keeps no response cache. Inserts are
upserts and deletes are idempotent, so a client may safely retry either.

Local shards search pgvector's HNSW index with `hnsw.ef_search = 200`
(`DB_HNSW_EF_SEARCH`, max 1000; pgvector's default is 40). That keeps the
approximate search closer to the exact scan the Lambda shards do: on 3,000
random 384-d vectors, top-10 agreement with the exact result rose from 0.55
(ef 40) to 0.78 (ef 200). A query whose `top_k` exceeds it widens it for that
query only, because pgvector < 0.8 stops an HNSW scan after `ef_search` rows.

In Lambda mode the corpus is immutable: the ingestion workflow publishes a new
snapshot version instead of writing in place.

Consistent hashing details:
- SHA-256 hash, 50 virtual nodes per shard;
- replication factor 2;
- the TCP router marks a shard unhealthy after 3 failed checks, 10 s apart.

---

## Configuration (gateway)

| Variable | Default | Purpose |
|----------|---------|---------|
| `SEARCH_BACKEND` | `tcp` | `tcp` (local router) or `lambda` (router Lambda) |
| `LLM_MODE` | `openai` | `mock` for load tests |
| `OPENAI_MODEL` / `LLM_BASE_URL` | `gpt-4o-mini` / _(empty)_ | Answer model and its OpenAI-compatible endpoint (empty = OpenAI). Gemma 4: `gemma-4-26b-a4b-it` or `gemma-4-31b-it` with `https://generativelanguage.googleapis.com/v1beta/openai/` and a Google AI Studio key in `OPENAI_API_KEY` (thinking is switched off automatically; 31B needs `OPENAI_TIMEOUT` ≈ 40). On AWS: repository variables `LLM_MODEL` / `LLM_BASE_URL`. |
| `ANSWER_CACHE` / `ANSWER_CACHE_TABLE` | `on` / _(empty)_ | In-process LRU, plus DynamoDB when a table is set. Turn it off for load tests (`AnswerCache=off` in the stack). |
| `RATE_LIMIT_CONCURRENT` | `64` | Concurrent embed+search+LLM requests per worker |
| `QUEUE_TIMEOUT_SECONDS` | `5` | Wait for a slot before failing fast with 503 |
| `UVICORN_WORKERS` | `1` | Worker processes (local stack uses 6) |
| `ROUTER_POOL_SIZE` | `32` | TCP connections per worker; keep workers × pool below the router's threads |
| `CORS_MODE` | `app` | `none` when CORS is set on the Lambda Function URL |
| `EMBEDDING_DEVICE` | `cpu` | `cuda` runs query embeddings on an NVIDIA GPU (needs `api_gateway/Dockerfile.gpu`) |
| `EMBEDDING_BATCHING` | `off` | `on` micro-batches concurrent query embeddings (`EMBEDDING_MAX_BATCH`, `EMBEDDING_MAX_WAIT_MS`) |
| `API_KEY` | _(empty)_ | Optional `X-API-Key` check. Not a secret if the browser sends it. |

---

## Development commands

```bash
make help            # all commands
make up / make down  # local stack
make test            # C++ (database, router, serverless core) + Python + frontend
make ingest          # ingestion into the local router (INGEST_TARGET=snapshots for Lambda)
make eval            # retrieval benchmark (recall@k, MRR) against URL=... or localhost
make shards          # build shard snapshots with cpp_serverless/build/shard_builder
make build-serverless
make sam-validate    # needs the AWS SAM CLI
```

## Deployment

Covered in [docs/AWS_SERVERLESS.md](docs/AWS_SERVERLESS.md):
- the one-time bootstrap (Lambda concurrency quota, ECR, GitHub OIDC role, SSM key);
- CI deploys (after tests pass on `main`);
- corpus publishing (`ingest.yml`);
- load testing (the [measured result](#load-test-on-aws-measured), and the isolated `loadtest` stack);
- cost guardrails and teardown.

## Cost (ap-south-1, approximate)

| Scenario | Cost |
|----------|------|
| Idle | **$0 compute.** Storage (S3, DynamoDB, ECR, 7-day logs) ≈ $1–3/yr |
| Low traffic (≤ ~200k questions/month) | Within the Lambda always-free tier → ≈ $5–20/yr, plus LLM API usage (OpenAI, or the Gemini API for Gemma) |
| One 15-minute 2,000 req/s load test (mock LLM) | ≈ $5 |
| The measured 19-minute run above (1.2M requests, ~775k served) | ≈ $2–3 (throttled requests are not billed) |

## Monitoring (local)

Prometheus (http://localhost:9090) and Grafana (http://localhost:3000)
dashboards cover:
- host RAM, swap and CPU;
- gateway request rate, latency and answer-cache hits and misses, summed
  across all uvicorn workers;
- LLM tokens;
- Postgres commits and connections for each of the three shards;
- container memory.

See [GRAFANA_DASHBOARD.md](GRAFANA_DASHBOARD.md) for the queries.

![Grafana dashboard: host usage, service health, gateway rate and latency, LLM tokens and per-shard Postgres commits](docs/images/grafana-dashboard.png)

In AWS, use the built-in Lambda metrics in CloudWatch: invocations, duration,
throttles and `ConcurrentExecutions`.

## Acknowledgments

- [pgvector](https://github.com/pgvector/pgvector)
- [fastembed](https://github.com/qdrant/fastembed) and [sentence-transformers](https://www.sbert.net/)
- [Legal RAG Bench](https://huggingface.co/datasets/isaacus/legal-rag-bench)
- [OpenAI](https://openai.com/) and [Gemma](https://ai.google.dev/gemma) (answer generation)
