# Distributed Legal RAG System

Retrieval-Augmented Generation over a legal corpus, with sharded vector search
across three C++ shard nodes placed by consistent hashing. The same code runs
in two modes:

| Mode | Where | Transport | Vector storage |
|------|-------|-----------|----------------|
| **Serverless** (production) | AWS Lambda, `ap-south-1`; **scales to zero** | `lambda:Invoke` | In-memory shard snapshots loaded from S3 |
| **Local** (development) | `docker-compose` | Length-prefixed JSON over TCP | PostgreSQL 16 + pgvector (one per shard) |

The production design targets **10,000 users each sending one query every
5 seconds (2,000 req/s)**, and has been **measured sustaining 2,000 req/s of
retrieval on AWS** in both search topologies, with **0 errors** in the
merged one ([load test on AWS](#load-test-on-aws-measured)). When idle it
costs nothing beyond storage. See [docs/AWS_SERVERLESS.md](docs/AWS_SERVERLESS.md).

Answers find the right passage in the top 5 for **72 %** of the benchmark's
questions (recall@5, up from 33 %), using a **fine-tuned embedding model** and
**HyDE query expansion** ([retrieval benchmark](#retrieval-benchmark)).
Questions the corpus does not cover still get an answer, clearly marked in
the UI as a general, uncited answer from the model.

How it got here (problems, measurements and fixes, step by step):
[docs/IMPROVEMENTS.md](docs/IMPROVEMENTS.md).

- **Frontend (Vercel):** https://distributed-legal-rag.vercel.app
- **Corpus:** [isaacus/legal-rag-bench](https://huggingface.co/datasets/isaacus/legal-rag-bench):
  passages from the Victorian (Australia) Criminal Charge Book

## Screenshots

An answered question, with numbered citations to the six retrieved Charge
Book passages and their similarity scores:

![Chat: the elements of theft, with six cited sources](docs/images/chat-answer.png)

The landing page:

![Juris Core landing page](docs/images/landing.png)

Captured from the production site on 2026-12-19 (fine-tuned
snowflake-arctic-embed-s, HyDE, answers from Gemini 3.8 Flash) with
`FRONTEND_URL=https://distributed-legal-rag.vercel.app python scripts/take_screenshots.py --only chat`
(and `--only landing`).

---

## Architecture

### Serverless (production)

```
React SPA (Vercel) ──HTTPS──▶ Lambda Function URL (CORS, reserved-concurrency cap → 429)
  gateway Lambda  — FastAPI via Lambda Web Adapter
    answer cache (LRU → DynamoDB, TTL)  ── hit ──▶ response
    client limit: 120 requests/min per IP across /api ── over ──▶ 429
    usage limits: 6/h and 15/day per user, LLM spend ≤ $1/month ── over ──▶ 429
    HyDE: the LLM writes a hypothetical answering passage (/api/ask only)
    ONNX embedding of question + passage: snowflake-arctic-embed-s
      fine-tuned on the corpus (384-d, local:arctic-s-ft-v1)
    lambda:Invoke ─▶ router Lambda (C++)
                       ├─ parallel Invoke ─▶ shard-0 Lambda (C++)  ┐ snapshots of
                       ├─ parallel Invoke ─▶ shard-1 Lambda (C++)  ├ s3://…/corpus/<version>/
                       └─ parallel Invoke ─▶ shard-2 Lambda (C++)  ┘ (RF = 2)
                       merge: dedupe by id, top-k, `partial` if ≥ RF shards failed
    answer from the top 6 passages with [n] citations: Gemini 3.8 Flash
      (any OpenAI-compatible model; LLM_MODE=mock for load tests). No passage
      answers it → a general answer, returned with grounded=false
```

The search tier has two topologies, selected by the `SearchTopology` stack
parameter (repository variable `SEARCH_TOPOLOGY`):

| | `fanout` (default, shown above) | `merged` |
|---|---|---|
| Layout | router Lambda invokes 3 shard Lambdas in parallel | one C++ search Lambda holds all 3 shards and searches them in parallel threads |
| Lambda invocations per question | 5 | 2 |
| Throughput ceiling (Lambda allows 10 × quota invocations/s) | 2 × quota req/s | 5 × quota req/s |
| A failed shard | isolated: replicas on the other shards cover it | only if its snapshot failed to load; a crash takes out all 3 |
| Fits when | shards are large or need independent scaling | the corpus fits in one Lambda (here: 45 MB of snapshots) |

Both use the same consistent-hash snapshots and the same C++ scatter-gather
and merge code (`route_request`); only the transport differs (`lambda:Invoke`
vs in-process calls). `make serverless-merged-check` runs both locally and
requires identical results.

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
| Embeddings | snowflake-arctic-embed-s, fine-tuned (`eval/finetune.py`), ONNX | 384-d, shared by ingestion and query time (`rag_common/`); chunks embedded with their section title |
| LLM | Gemini 3.8 Flash in prod; any OpenAI-compatible model (OpenAI, Gemma 4, …) | HyDE query expansion, answers with `[n]` citations, flagged general answers out of scope |
| Infra | AWS SAM (`infra/`) | Lambda, S3, DynamoDB, budget alert |

---

## Quick start (local)

Prerequisites: Docker with the standalone **docker-compose** v2 binary,
Python 3.11+, Node 22 (the version CI uses), CMake + g++ (for the C++ unit tests).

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
raised recall@5 from 0.33 to 0.42 offline. Round 2 took it to **0.72**:

| Test set (100 questions) | recall@5 | recall@10 |
|---|---|---|
| all-MiniLM-L6-v2 (original) | 0.33 | 0.42 |
| arctic-embed-s, title-prefixed chunks | 0.42 | 0.48 |
| + HyDE query expansion | 0.63 | 0.71 |
| **+ fine-tuned on 1,365 LLM-written questions** | **0.72** | **0.79** |

Choices were made on a separate 276-question generated dev set; 768-d models
(arctic-m, bge-base, nomic) did not beat the 384-d one once HyDE was added.
Live, `make eval URL=…` on `/api/search` (fine-tuned model, no HyDE) gives
recall@5 0.57 and recall@10 0.64, the same as offline. **Re-ingest after
changing the embedding model** (`ingest.yml -f embedding_model=…` switches
corpus and query model together).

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

All runs use [`load-test.yml`](.github/workflows/load-test.yml): k6 on a
GitHub-hosted runner in the US against the production stack in Mumbai, the
`users_10k` scenario on `/api/search` (embedding + sharded C++ search, no
LLM), with unique questions so the cache never answers. Each run warms up for
2 min, ramps for 5 min, holds the target for 10 min, then ramps down.

**2,000 req/s (10,000 users × 1 query / 5 s), Lambda quota 1,000, 2026-12-17** (`9affa1c`):

| Steady phase (10 min, 1.2M requests) | `fanout`: router + 3 shard Lambdas | `merged`: one search Lambda |
|---|---|---|
| Throughput held | **2,000 req/s** | **2,000 req/s** |
| Errors | 0.12 % (1,493 throttled by Lambda) | **0** |
| Client latency (includes ~230 ms US → Mumbai round trip) | p50 348 ms · p95 376 ms · p99 395 ms | p50 337 ms · p95 372 ms · p99 377 ms |
| Sharded search, as seen by the gateway | p50 38 ms · p95 52 ms | **p50 20 ms · p95 38 ms** |
| Query embedding (ONNX) | p50 62 ms · p95 89 ms | p50 71 ms · p95 91 ms |
| Gateway Lambda duration | p50 107 ms · p95 140 ms | p50 97 ms · p95 134 ms |
| Router / search Lambda duration | p50 17 ms (shard Lambdas p50 2 ms) | p50 4.5 ms |
| Lambda invocations (whole run) | 8.1M | **3.3M (−60 %)** |
| Peak concurrent executions | 487 | **316 (−35 %)** |
| Throughput ceiling at this quota | ~2,000 req/s: running at its limit | ~5,000 req/s: 2.5× headroom |
| Runs | [log](https://github.com/nimishog/Distributed-Legal-RAG-System/actions/runs/50064448820) | [log](https://github.com/nimishog/Distributed-Legal-RAG-System/actions/runs/50069267717) |

The load generator used at most 717 VUs and dropped no iterations, so it was
not the bottleneck. Production runs `fanout`, which keeps each shard's
failures isolated; `merged` is one deploy away (`SEARCH_TOPOLOGY=merged`).

**Earlier run: 1,500 req/s offered, quota 400, 2026-12-15** (`d09f432`,
`fanout`, [log](https://github.com/nimishog/Distributed-Legal-RAG-System/actions/runs/49670786413)).
It served **~850 req/s**; 43 % of requests were rejected (HTTP 429, then fast
503s from the gateway's circuit breaker). Peak concurrency was only 242 of
400: the limit was Lambda's invocation rate (10 × quota = 4,000/s ÷ 5
invocations per question ≈ 800 req/s). That finding led to the quota
increase and the `merged` topology above. Rejected requests failed fast, so
the latency of served requests stayed flat (p95 390 ms).

Since 2026-12-19 the production stack is capped for the public demo (10
reserved gateway instances, 120 requests a minute per IP; see
[Compute limits](#gateway-api)), so these results cannot be reproduced
against it: rerun them on the isolated `loadtest` stack, which has neither
cap ([docs/AWS_SERVERLESS.md](docs/AWS_SERVERLESS.md#load-test-2000-reqs)).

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
| `GET /api/quota` | The caller's remaining new questions (hour and day) and whether today's LLM budget is open; read-only, counts nothing |
| `GET /health`, `/ready`, `/metrics` | Health, readiness, Prometheus metrics |

`/api/ask/stream` sends these events, in order:

```
status   {"stage": "understanding" | "searching" | "reading" | "writing", "passages": 6, "partial": false}
sources  {"citations": [...]}      every retrieved passage, numbered as in the prompt
delta    {"text": "..."}           the next piece of the answer
done     {...same body as /api/ask...}
error    {"status": 503, "detail": "...", "retry_after": 5}   instead of done, on failure
```

**Out-of-scope questions.** When no retrieved passage answers the question,
the model answers it from general knowledge instead of refusing, without
citations, and the response says so with `"grounded": false` (also set for
any answer that cites no passage). The chat UI ends such answers with a
blue "Outside the Charge Book" note: a general answer from the model,
uncited and unverified.

**Long answers.** Answers are capped at `OPENAI_MAX_TOKENS` (500) output
tokens, thinking included. When the model stops at that cap, the response
has `"truncated": true` and the chat UI ends the answer with an "Answer cut
short" note, instead of the text silently stopping. This mostly happens on
out-of-scope requests for long code.

**Usage limits (public demo).** A question that misses the answer cache
counts against its user's limits (6 per hour, 15 per day, by IP) and the
LLM budget ($0.10 a day, $1.00 a month). Every LLM call's tokens are priced
and charged to the budget, with the cost of each question reserved before
any call, so concurrent requests cannot overshoot it. Over a limit,
`/api/ask` returns **429** with `Retry-After` and a message saying which
limit applies (the stream sends an `error` event). Cached answers and
`/api/search` use no LLM budget. A new question costs about
$0.0055 at Gemini 3.8 Flash's 2027 prices: roughly 180 a month. A refused
question never uses up the reader's allowance (its counters are rolled
back). If the counters themselves are unavailable, new questions are refused
with a 503 rather than allowed unmetered (fail closed); cached answers still
work. `GET /api/quota` reports a caller's remaining questions without using
any. Real-DynamoDB concurrency tests:
`LIMITS_IT_TABLE=<table> pytest api_gateway/tests/test_usage_limits_dynamodb.py`.

**Compute limits (public demo).** Cached answers and `/api/search` cost no
LLM tokens but still run Lambda, so production also caps compute: the
gateway has **10 reserved concurrent instances** (Lambda answers 429 beyond
that, which bounds the worst case at about $1 an hour), and each client may
make **120 requests a minute** across `/api` (429 with `Retry-After`). Both
apply to the prod stack only; the load-test stack is unlimited. Clients are
identified by a salted hash of their IP; the salt is a random SecureString in
SSM Parameter Store (`/legal-rag/usage_salt`), never the public default.

**Follow-up questions.** Both `/api/ask` endpoints accept the earlier turns:
`{"question": "...", "history": [{"question": "...", "answer": "..."}]}` (the
chat UI sends them; the gateway uses the last 4). A follow-up is first
rewritten by the LLM into a standalone question, which is what gets searched
(`standalone_question` in the response); if that rewrite fails, e.g. the
provider is overloaded, the previous question plus the follow-up is searched
instead. The answer prompt includes the conversation, but cited answers still come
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
| `OPENAI_MODEL` / `LLM_BASE_URL` | `gpt-4o-mini` / _(empty)_ | Answer model and its OpenAI-compatible endpoint (empty = OpenAI). Gemini API (`https://generativelanguage.googleapis.com/v1beta/openai/`, Google AI Studio key in `OPENAI_API_KEY`): prod uses `gemini-3.8-flash` (thinking set to low automatically); Gemma 4 `gemma-4-26b-a4b-it` also works (thinking off). On AWS: repository variables `LLM_MODEL` / `LLM_BASE_URL`. The provider's tokens-per-minute quota caps new questions per minute; repeats come from the answer cache. |
| `USAGE_LIMITS` | `on` | Per-user limits and the LLM spend cap below (off in `LLM_MODE=mock`). Only questions that reach the LLM count: cached answers and `/api/search` use no LLM budget (the per-client limit below still applies to them). Over a limit: HTTP 429 with `Retry-After` (an `error` event in the stream). |
| `USER_QUESTIONS_PER_HOUR` / `_PER_DAY` | `6` / `15` | New questions per user (salted hash of the client IP from the Lambda request context, never `X-Forwarded-For`). |
| `CLIENT_REQUESTS_PER_MINUTE` | `0` (off) | Requests per minute per client across `/api`, counted per instance; 120 in prod (`ClientRequestsPerMinute` stack parameter). Over it: 429 with `Retry-After`. |
| `USAGE_SALT` / `USAGE_SALT_SSM_PARAM` | `legal-rag` / _(empty)_ | Salt for hashing client IPs. The default is public, so the stack reads a random SecureString from SSM (`/legal-rag/usage_salt`); if that read fails it falls back and logs an error. |
| `LLM_BUDGET_MONTHLY_USD` / `LLM_BUDGET_DAILY_USD` | `1.00` / `0.10` | Hard caps on LLM spend per UTC month and day (stack parameters `LlmBudgetMonthlyUsd` / `LlmBudgetDailyUsd`). Each question reserves `LLM_COST_ESTIMATE_USD` (0.01) atomically in DynamoDB, then settles at its real token cost. |
| `LLM_PRICE_INPUT_PER_MTOK` / `_OUTPUT_PER_MTOK` | `1.50` / `7.50` | Prices used for the spend cap: Gemini 3.8 Flash's standard rates from 2027-01-01 (thinking tokens count as output). Update them if you change model. |
| `OPENAI_MAX_TOKENS` | `500` | Output-token cap per answer (thinking included). An answer that hits it is returned with `truncated: true` and labelled "Answer cut short" in the UI. Raising it lets long answers finish, at a higher cost per answer. |
| `QUERY_EXPANSION` | `hyde` | `/api/ask` only: search question + an LLM-written hypothetical passage (recall@5 +0.15–0.21). `none` = the question alone. |
| `EMBEDDING_MODEL` | `snowflake/snowflake-arctic-embed-s` | A fastembed model, or `local:<name>` for an ONNX model under `LOCAL_MODELS_DIR` (prod: `local:arctic-s-ft-v1`, baked into the image from S3). Must match the corpus; on AWS it is the `EmbeddingModel` stack parameter, set by `ingest.yml`. |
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
- load testing (the [measured results](#load-test-on-aws-measured), switching `SEARCH_TOPOLOGY`, and the isolated `loadtest` stack);
- cost guardrails and teardown.

## Cost (ap-south-1, approximate)

| Scenario | Cost |
|----------|------|
| Idle | **$0 compute.** Storage (S3, DynamoDB, ECR, 7-day logs) ≈ $1–3/yr |
| Low traffic (≤ ~200k questions/month) | Within the Lambda always-free tier → ≈ $5–20/yr |
| LLM (Gemini API) | **≤ $1/month**, enforced by the gateway's spend cap (~$0.0055 per new question; cached answers are free) |
| One 15-minute 2,000 req/s load test (mock LLM) | ≈ $5 |
| One measured 19-minute 2,000 req/s run (1.6M requests) | ≈ $4–5 `fanout`, ≈ $3–4 `merged` (fewer invocations) |
| The 2026-12-15 1,500 req/s run (1.2M requests, ~775k served) | ≈ $2–3 (throttled requests are not billed) |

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
- [Gemini](https://ai.google.dev/) and [Gemma](https://ai.google.dev/gemma) via the Gemini API, or [OpenAI](https://openai.com/) (HyDE and answer generation)
