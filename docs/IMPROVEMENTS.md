# How the system improved

The project's history as a sequence of problems, measurements and fixes. Each
step names the commit and the doc that holds the details and raw numbers.

| | Before | After |
|---|---|---|
| Hosting | one EC2 server, always on | AWS Lambda, $0 compute when idle |
| Throughput on AWS | 850 req/s (quota 400) | 2,000 req/s, 0 errors (`merged`, quota 1,000) |
| Lambda invocations per query | 5 | 2 (`merged`) |
| Retrieval recall@5 | 0.33 | 0.72 |
| Out-of-scope questions | "Insufficient context" | general answer, labelled as such |
| Tokens per answer | ~3,000 | ~1,500 |
| LLM spend | uncapped | ≤ $1/month, enforced and tested on real DynamoDB; 6/h and 15/day per user |
| Public compute (Lambda) | uncapped (~$20/hour at the measured 2,000 req/s) | 10 reserved instances (~$1/hour worst case), 120 requests/min per IP |
| Answers cut off at the length limit | stopped mid-sentence, silently | labelled "Answer cut short" |

## 1. Single server (Oct 2026)

The first version ran everything with docker-compose on one EC2 instance:
- nginx with TLS and a 2 req/s rate limit;
- a FastAPI gateway on gpt-4o-mini;
- the C++ router and 3 C++ database nodes, each backed by PostgreSQL +
  pgvector (HNSW);
- Prometheus and Grafana.

Stress tests with k6 at 10,000 virtual users exposed bugs:
- a gateway crash loop caused by router thread exhaustion (`7b322fd`);
- deduplication caching search responses it shouldn't (`0160b48`);
- broken connections that were never recycled (`c00cca8`).

These were fixed and the stack tuned (`b3c2771`, `57edc7e`). But the server
cost money around the clock, and one machine capped capacity.

## 2. Serverless, scaling to zero (6 Dec)

The same C++ search code was moved to AWS Lambda (`cca8202`):
- the router and shards became Lambdas that load versioned in-memory
  snapshots from S3;
- the gateway became a Lambda behind a Function URL;
- answers are cached in DynamoDB.

The AWS C++ SDK was replaced by a small libcurl client with its own SigV4
signing (`c97aba2`), to keep images small. The EC2 deployment was removed
(`9e784aa`). Idle cost went to storage only.

## 3. Measure before optimizing (6–10 Dec)

Two benchmarks came first (`a528d9d`, `c6e0bdd`, `b87e866`):
- **Retrieval quality:** recall@k on legal-rag-bench's 100 labelled
  questions.
- **Capacity:** a stepped local load test, with the load generator pinned to
  its own CPU cores.

Baseline: recall@5 **0.33** with all-MiniLM-L6-v2. The local stack peaked at
500 req/s with GPU query embeddings and 250 req/s on CPU, short of the
2,000 req/s target because its CPU threads saturated first.
Details: [BENCHMARKS.md](BENCHMARKS.md).

A correctness fix came out of the same work (`be53cbb`). With 2 of 3 shards
down, answers missing a third of the corpus had been returned as complete
and cached. They are now flagged `partial` and never cached.

## 4. Retrieval, round 1: 0.33 → 0.42 (9 Dec)

An offline harness reproduced production retrieval exactly, so experiments
took seconds instead of a re-deploy. Findings:
- The embedding model mattered most, and public leaderboard rankings did not
  predict which one worked here.
- Prefixing every chunk with its section title helped; until then only a
  passage's first chunk carried it.
- Two small rerankers made results worse (an MS MARCO cross-encoder: 0.32 →
  0.18). The questions are long fact scenarios those models weren't trained
  for.

Shipped: snowflake-arctic-embed-s with title-prefixed chunks, recall@5
**0.42** (`ec72a36`). Details: [RETRIEVAL_EXPERIMENTS.md](RETRIEVAL_EXPERIMENTS.md).

## 5. Answers and UX (10 Dec)

- Gemma 4 via the Gemini API, with its reasoning ("thinking") switched off:
  it had used up the whole token budget before writing the answer.
- Answers streamed over Server-Sent Events, with live progress stages.
- Follow-up questions rewritten into standalone searches.
- Saved conversations.

(`9f805a6`, `7437097`)

## 6. First AWS load test: the hidden ceiling (15 Dec)

k6 on GitHub Actions offered 1,500 req/s of retrieval. Prod served
**~850 req/s** and rejected 43 % of requests (`8782828`).

Concurrency wasn't the limit: only 242 of the 400 allowed instances were
busy. The cause is a second, less visible limit. Lambda allows 10 × the
concurrency quota invocations per second (4,000/s), and each query made 5
invocations (gateway, router, 3 shards). 4,000 ÷ 5 = 800 req/s, matching
the measurement.

Rejected requests failed fast, so the latency of served requests stayed flat
(p95 390 ms). Two CI fixes came out of this run:
- k6 is installed from its release binary (`a92444d`);
- the pre-test smoke check no longer goes through the rate-limited LLM
  (`d09f432`).

## 7. Merged topology: 5 invocations → 2 (17 Dec)

A new `ROLE=search` Lambda holds all 3 shard snapshots and searches them in
parallel threads (`9affa1c`). It reuses the router's scatter-gather and merge
code through an in-process transport, and returned identical results in
20/20 local comparisons.

The `SearchTopology` parameter switches between the two designs. Tested at
**2,000 req/s for 10 minutes**, with the quota raised to 1,000 (`5aa0366`):

| | `fanout` (5 invocations) | `merged` (2) |
|---|---|---|
| Errors | 0.12 % (at its ceiling) | **0** |
| Lambda invocations | 8.1M | **3.3M (−60 %)** |
| Peak concurrency | 487 | **316 (−35 %)** |
| Search p50 / p95 | 38 / 52 ms | **20 / 38 ms** |
| Ceiling at this quota | ~2,000 req/s | ~5,000 req/s |

Prod still runs `fanout`, which keeps a shard failure isolated to one
function; `merged` is one deploy away.

## 8. Retrieval, round 2: 0.42 → 0.72 (18–19 Dec)

**Method.** With an LLM key available, Gemma wrote a 276-question dev set.
Every choice was made on the dev set; the 100 test questions were scored
once per finalist.

- **768-d models** (arctic-m, bge-base, nomic): no clear gain once HyDE was
  added, at ~3× the embedding cost. Not adopted.
- **HyDE** (`2da8fc9`): the LLM drafts the passage that would answer the
  question, and the search embeds question + draft. Recall@5 0.42 → **0.63**.
  Appending the draft worked; replacing the question with it made things
  worse.
- **Fine-tuning** (`d07e132`): arctic-embed-s, trained on 1,365 more
  LLM-written questions (none from dev or test passages) with mined hard
  negatives. It took 40 s on an RTX 4060, despite a 1.5 GB WSL GPU memory
  cap. The model is the same size, so latency and the load test still hold.
  - Fine-tuning alone: recall@5 0.57.
  - With HyDE: **0.72** (recall@10 0.79).
- **Shipping:** the model is stored in S3 and baked into the gateway image.
  The ingest workflow switches the corpus and the query model in one stack
  update. Live recall matched offline exactly (0.57 on the search-only
  endpoint).

Details: [RETRIEVAL_EXPERIMENTS.md](RETRIEVAL_EXPERIMENTS.md), round 2.

## 9. Answer behaviour and LLM quota (19 Dec)

- **Out-of-scope questions** (`4dc5e5f`): instead of refusing, the model
  answers from general knowledge and marks the answer. The API returns
  `grounded: false`, and the UI ends the answer with an "Outside the Charge
  Book" note.
- **Quota** (`d29ec81`): Gemma allowed the account 16,000 input tokens per
  minute, about 4–5 new questions a minute site-wide. The LLM now gets 6
  passages instead of 10 (~1,500 instead of ~3,000 tokens; recall@6 0.73)
  and runs on Gemini 3.8 Flash with thinking set to low. A new question
  takes ~6–7 s; repeats come from the cache.

## 10. A hard cap on LLM spend (19 Dec)

The demo is public and unauthenticated, so anyone could run up the LLM bill.
The gateway now prices every LLM call's tokens: the follow-up rewrite,
HyDE, the answer, retries and streamed answers, with thinking tokens billed
as output (`ce51392`).

- **Global cap:** before a new question reaches the LLM, it reserves $0.01
  against the day's ($0.10) and month's ($1.00) spend. The reservation is a
  conditional DynamoDB write, so concurrent requests cannot overshoot. It is
  then settled at the real cost (measured: ~$0.0055).
- **Per-user limits:** 6 new questions an hour and 15 a day, keyed by a
  salted hash of the IP that AWS records for the request. The
  `X-Forwarded-For` header is not used, because any client can forge it;
  checked on prod.
- **What stays free:** cached answers and search-only requests never count.
  Over a limit, users get a 429 that says which limit applies and when it
  resets.

Prices are Gemini 3.8 Flash's 2027 standard rates, so the cap still holds
when the introductory pricing ends on 1 January.

## 11. Saying when an answer is incomplete (19 Dec)

A friend testing the demo asked it to build a game, and the answer stopped
mid-program with no explanation. Reproduced on prod: answers are capped at
500 output tokens (thinking included), and long code reaches the cap.
Raising the cap would make every long answer cost more, so the cap stays
and the app now says when it was hit (`0b339b7`):
- the gateway returns `truncated: true` when the model's `finish_reason` is
  `length`, for streamed and regular answers, and the answer cache keeps the
  flag;
- the chat UI ends such answers with an amber "Answer cut short" note;
- the cache version was bumped, so old cached answers without the flag are
  not served.

In the same change, the retry button's countdown for usage limits switched
from seconds to readable units ("1 h 20 min", "2 days 5 h").

## 12. Testing the cap until it holds (19 Dec)

Unit tests passed, but the cap had never met real DynamoDB or a real failure.
Checking it found two problems and ruled out two more (`7ad9f13`, `1556048`):

- **Refused questions used up the allowance.** A visitor's hour and day
  counters were taken before the shared budget was checked, so on a day with
  the budget spent, every retry burned one of their questions. Counters taken
  before a later refusal are now rolled back; verified live (three refused
  questions, counters unchanged).
- **Counters unreachable meant a 500.** The limiter now fails closed: a 503
  with Retry-After and no LLM call; cached answers keep working.
- **Concurrency against the real table:** 60 parallel requests on a $0.10 day
  allowed exactly 10; 25 from one visitor allowed exactly 6. The tests run
  in their own namespace and clean up after themselves.
- **Ruled out:** a forged `X-Forwarded-For` or request-context header does
  not change a visitor's identity, and streamed answers do report token
  usage, so the main chat path is charged.
- `GET /api/quota` reports a visitor's remaining questions without using any.

## 13. Capping compute, not just the LLM (19 Dec)

The spend cap covered LLM tokens only. Cached answers and `/api/search` cost
no tokens but still run Lambda, and the prod gateway had no reserved
concurrency, so anyone could drive the public stack at the 2,000 req/s the
load test proved: roughly $20 an hour, with only a budget email to notice
(`21706df`, [AWS_SERVERLESS.md](AWS_SERVERLESS.md#cost-guardrails)):

- **A hard ceiling:** the prod gateway reserves 10 concurrent instances
  again; Lambda answers 429 beyond them, so the worst case is about $1 an
  hour.
- **A per-client limit:** 120 requests a minute per IP across `/api`,
  counted per instance, 429 with `Retry-After`. With only 10 instances, one
  caller cannot spread over many counters. Prod only: the `loadtest` stack
  keeps neither cap.
- **A secret salt:** client IPs were hashed with the default salt, which is
  public in this repository, so the stored hashes could be reversed by
  trying every IPv4 address. The salt is now a random SecureString in SSM,
  read at startup.

## 14. Redesign and explainers (19 Dec)

The frontend moved to a look inspired by Google AI Studio (Google Sans Flex,
cool greys, one blue accent) with a new logo, and the landing page now
explains the system by showing it: the example chat plays as a loop, a
diagram follows a question through embedding, scatter, merge and answer
(with step controls), and an interactive hash ring shows coverage staying
complete with one shard down and partial with two. A new chat starts with
the question box centred; when the box sits idle it freezes into a frozen
lake with small winter scenes (`d4914a3`, screenshots in the README).

## Lessons

- **Measure the real limit.** The first AWS bottleneck was a per-second
  invocation cap, not the concurrency quota that the docs and dashboards
  emphasize.
- **Benchmarks don't transfer.** Leaderboard-ranked models and rerankers did
  worse on long legal scenario questions; only measurement on this corpus
  settled it.
- **Keep the test set clean.** A generated dev set, test scoring once per
  finalist, and training data that excludes every dev and test passage made
  0.72 a number that held in production.
- **The LLM provider is part of the capacity plan.** Retrieval scales to
  2,000 req/s; answers are bounded by the provider's tokens-per-minute
  quota, and a billing problem on its account took answers down twice.
- **A silent failure is worse than a visible one.** Truncated answers looked
  like a broken app; one flag and a note made the same limit
  understandable.
- **Put a hard cap on anything public that costs per call.** Rate limits
  slow abuse; only a budget enforced before each call bounds the bill. And
  check what the cap does not cover: the LLM budget left cached answers and
  search, which still bill compute, uncapped until step 13.
