# Serverless deployment (AWS Lambda, scales to zero)

Production runs entirely on AWS Lambda in `ap-south-1`. Nothing is billed for
compute while there is no traffic; only storage (S3 snapshots, DynamoDB cache
items, ECR images, 7-day logs) costs anything at idle.

```
Vercel SPA ──HTTPS──▶ Lambda Function URL
  gateway Lambda   (api_gateway image: FastAPI + Lambda Web Adapter)
    1. answer cache: in-process LRU → DynamoDB (on-demand, TTL)
    2. /api/ask only: HyDE, the LLM writes a hypothetical answering passage
    3. ONNX query embedding (no torch): snowflake-arctic-embed-s fine-tuned
       on the corpus, EmbeddingModel=local:arctic-s-ft-v1 (384-d)
    4. lambda:Invoke router  ──▶  router Lambda (C++, ROLE=router)
                                    parallel Invoke → shard-0 / shard-1 / shard-2
                                    (C++, ROLE=shard, snapshots in memory)
                                  or SearchTopology=merged: one search Lambda
    5. LLM answer from the top 6 passages: Gemini 3.8 Flash (LlmModel /
       LlmBaseUrl; any OpenAI-compatible model), or LLM_MODE=mock. If no
       passage answers, a general answer with grounded=false. Complete
       answers are cached.
```

* **Sharding.** Each chunk is stored on 2 of the 3 shards, placed by
  consistent hashing (SHA-256, 50 virtual nodes). The ring is the same one
  the TCP router uses. Search fans out to every shard, dedupes by id and
  returns the top-k. If one shard fails, the data is still fully covered by
  replicas and the response is flagged `partial`.
* **Writes.** In this mode the corpus can't be modified in place. The
  ingestion workflow builds a new versioned set of shard snapshots, uploads it
  to S3 and points the stack at that version. Lambda instances started after
  the switch load the new snapshots. The answer cache is keyed by corpus
  version, so cached answers from the old corpus are not reused.
* **Local stack.** It is unchanged: `docker-compose.local.yml` still runs the
  TCP router, database nodes and PostgreSQL/pgvector.

## Capacity: 10,000 users × 1 query / 5 s = 2,000 req/s

| Function | Memory | Warm latency | Concurrency at 2,000 req/s |
|---|---|---|---|
| gateway | 1024 MB | p50 ~100 ms (embedding ~65, search ~38) | ~200 |
| router (`fanout`) | 256 MB | p50 ~17 ms | ~35 |
| shard ×3 (`fanout`) | 512 MB | p50 ~2 ms | a few each |

Measured at 2,000 req/s of `/api/search` (README, "Load test on AWS"): peak
concurrency 487 in `fanout`, 316 in `merged`.

That is retrieval. A full answer (`/api/ask`) holds its gateway instance for
the LLM calls too (HyDE + answer, ~6 s with Gemini 3.8 Flash), and the LLM
provider's per-minute quota caps it far below 2,000 req/s: on 2026-12-19 the
account's Gemini tier allowed Gemma 4 16,000 input tokens per minute (~1.5k
tokens per answer with 6 passages). The gateway's spend cap (below) bounds
it further: $0.10 a day, about 18 new questions. Repeated questions are
served from the answer cache without an LLM call.

Back-pressure comes from Lambda concurrency: the account quota, and
optionally `GatewayReservedConcurrency`. Requests above the limit get
**HTTP 429** immediately instead of queueing up, which also limits spend.

## Lambda concurrency quota

**Why it matters.** "Concurrent executions" (Service Quotas code
`L-B99A9384`) is the account-wide, per-Region number of Lambda instances that
can run at once. The documented default is 1,000, but new accounts often
start much lower, sometimes 10. Every request above the limit is rejected
with **HTTP 429**. Each question here keeps 5 functions busy at once
(gateway, router, 3 shards); at 2,000 req/s the measured peak was 487
concurrent executions (316 in `merged`). On top of that, AWS keeps 100
unreserved for every other function in the account.

**Check it:**
```bash
make aws-quota      # prints "limit  unreserved" and any pending increase requests
```

**Request an increase.** CLI:
```bash
make aws-quota-request QUOTA=1000
```
Or use the console: Service Quotas → AWS services → AWS Lambda →
*Concurrent executions* → *Request increase at account level* → 1000, in
region **ap-south-1**.

- **Turnaround.** It is often approved automatically within minutes to
  hours. Brand-new accounts with no billing history may be reviewed by hand
  or granted less than requested.
- **If it is reviewed:** reply to the support case with the use case ("load
  testing a serverless API, 15-minute test at 2,000 req/s, fronted by a
  reserved-concurrency cap") and the planned date.
- **Follow-up:** run `make aws-quota` until the request shows `APPROVED` and
  the limit has changed.

**The invocation-rate limit binds first.** Lambda also caps invocations
at **10 × the concurrency quota per second**, account-wide. The ceiling is
therefore `quota × 10 ÷ invocations per question`, whatever the concurrency:

* `fanout` (gateway, router, 3 shards): 5 invocations, so `quota × 2` req/s.
* `merged` (gateway, search Lambda holding all shards): 2 invocations, so
  `quota × 5` req/s.

Concurrency-seconds per question are ~0.10–0.13 (gateway ~100 ms, router or
search ~5–17 ms, shards ~2 ms), so concurrency becomes the limit only at much
higher quotas. Measured (see the README's "Load test on AWS"):

* **Quota 400, `fanout`:** served ~850 req/s at a peak concurrency of only 242.
* **Quota 1,000, 2,000 req/s:** `fanout` held it with 0.12 % throttled (its
  ceiling); `merged` held it with 0 errors and a peak concurrency of 316.

| Quota | Gateway reservation | Ceiling `fanout` | Ceiling `merged` | Max steady load to test |
|---|---|---|---|---|
| 10 (new-account default) | 0 (none) | ~20 req/s | ~50 req/s | ~15 / ~40 req/s |
| 400 | 0 or ≤ 300 | ~800 req/s (measured ~850) | ~2,000 req/s | ~700 / ~1,500 req/s |
| 1,000 | 0, or ≤ 900 | ~2,000 req/s (measured: 2,000 at 0.12 % throttled) | ~5,000 req/s (measured: 2,000 at 0 errors) | 2,000 req/s |

**Reservations need headroom.** `GatewayReservedConcurrency` reserves
capacity for the gateway and also caps it. AWS rejects a reservation that
would leave the rest of the account under its unreserved minimum, so a
reservation only works when `limit − reservation ≥ 100`.

Without the repository variable `PROD_GATEWAY_CONCURRENCY`, the prod deploy
reserves **10**, which bounds how many requests run at once (and so the
compute bill) and needs a quota of at least 110. This deployment sets it to
`10` (since 2026-12-19; it was `0`, no reservation, a choice made when the
quota was 10, which left Lambda spend uncapped). LLM spend is bounded
separately by the gateway's spend cap (see "Cost guardrails"), and the
loadtest stack defaults to no reservation. As a
backstop, also set a spending limit with the LLM provider: the offline
experiments in `eval/` use the same key and are not covered by the cap.

## One-time setup

1. **Raise the Lambda concurrency quota** (see "Lambda concurrency quota"
   below). Do this first, because approval can take hours to a day.
2. **Bootstrap stack.** This creates the ECR repositories and the GitHub OIDC
   deploy role, so no AWS keys are stored in GitHub:
   ```bash
   aws cloudformation deploy --region ap-south-1 \
     --template-file infra/bootstrap.yaml --stack-name legal-rag-bootstrap \
     --capabilities CAPABILITY_NAMED_IAM \
     --parameter-overrides GitHubRepo=<owner>/<repo>
   # If token.actions.githubusercontent.com already exists in the account:
   #   add CreateOidcProvider=false
   ```
   The deploy role can only be assumed by workflows running on `main`.
   Re-run this command whenever `infra/bootstrap.yaml` changes.
3. **Repository settings** (GitHub → Settings → Secrets and variables → Actions):
   * secret `AWS_DEPLOY_ROLE_ARN`: the `DeployRoleArn` output of the bootstrap stack
   * secret `BUDGET_EMAIL` (optional): address for the monthly budget alert
   * variable `CORS_ORIGIN` (optional): defaults to `https://distributed-legal-rag.vercel.app`
4. **LLM API key** (stored as an SSM SecureString). The parameter keeps its
   name `/legal-rag/openai_api_key` whichever provider you use:
   ```bash
   aws ssm put-parameter --region ap-south-1 --type SecureString \
     --name /legal-rag/openai_api_key --value '<key>'
   ```
   * **Gemini API (prod):** a Google AI Studio key, plus the repository
     variables `LLM_MODEL=gemini-3.8-flash` and
     `LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/`.
     Thinking is set to "low" automatically (3.x Flash rejects "minimal").
     Gemma 4 (`gemma-4-26b-a4b-it`) also works, with thinking off; avoid the
     31B (~17 s per answer against the 30 s Lambda timeout). Check the
     per-model limits at https://aistudio.google.com/rate-limit: the
     tokens-per-minute quota decides how many new questions a minute the
     demo serves, and excess requests get a 503 with `Retry-After`. A billing
     problem on the Google project (403/402) stops all answers.
   * **OpenAI:** an OpenAI key and `LLM_MODEL` (e.g. `gpt-4o-mini`), no
     `LLM_BASE_URL`. Set a monthly hard usage limit in the OpenAI dashboard.
   Add `--overwrite` to replace an existing key. The same key is used by the
   offline experiments in `eval/`; bulk runs there share the demo's quota.

## Deploy

* **prod.** Every push to `main` runs `Tests`. Only when it succeeds,
  `Deploy (serverless)` builds both images, pushes them to ECR and deploys
  the SAM template with `aws cloudformation deploy`.
* **Search topology.** Prod runs `fanout`. To switch (each is one deploy,
  ~2 min; nothing else changes, so it can be flipped back the same way):
  ```bash
  gh variable set SEARCH_TOPOLOGY --body merged   # or fanout
  gh workflow run deploy.yml                      # or -f search_topology=merged for one deploy
  ```
  Check with `aws lambda invoke --function-name legal-rag-prod-router --payload '{"op":"health"}' …`:
  shard names are `local:0..2` in `merged`, function names in `fanout`.
* **loadtest.** This is an isolated copy with the mock LLM and a higher
  concurrency cap. It costs nothing while idle:
  ```bash
  gh workflow run deploy.yml -f stage=loadtest -f llm_mode=mock -f answer_cache=off -f gateway_reserved_concurrency=500
  ```

## Ingest (publish a corpus version)

```bash
gh workflow run ingest.yml -f stage=prod   # max_chunks defaults to 0 = full corpus
gh workflow run ingest.yml -f stage=prod -f embedding_model=local:arctic-s-ft-v1
```

The workflow runs fetch → chunk → embed on the GitHub runner, builds the 3
shard snapshots with `shard_builder`, uploads them to
`s3://<bucket>/corpus/<version>/`, then updates the stack's `CorpusVersion`
**and `EmbeddingModel` in one update**, so queries are always embedded by the
model that embedded the corpus. `embedding_model` defaults to the repository
variable `EMBEDDING_MODEL`, else the base arctic-embed-s.

**Fine-tuned models** (`local:<name>`): train and export with
`eval/finetune.py`, upload the ONNX directory to
`s3://<bucket>/models/<name>/`, push (the deploy workflow bakes
`models/` into the gateway image), then run the ingest above.

A new stack returns `503` from `/health` until its first ingestion has run.

## Retrieval benchmark

After ingesting, measure retrieval quality against the deployed stack:

```bash
make eval URL=<GatewayUrl> LABEL="lambda prod"
```

The script sends the 100 legal-rag-bench questions to `POST /api/search` and
reports recall@k and MRR.

## Frontend

On Vercel, set `VITE_API_URL` to the `GatewayUrl` output of `legal-rag-prod`,
then redeploy.

## Load test (2,000 req/s)

Run it against the **loadtest** stack from a machine with spare CPU and
bandwidth: a beefy VM, or `load-test.yml` on GitHub Actions. Don't run it from
the machine that runs the local stack.

```bash
k6 run -e SCENARIO=users_10k -e UNIQUE=true -e BASE_URL=<loadtest GatewayUrl> k6-load-test.js
```

* `UNIQUE=true` defeats the answer cache, so the full embed + search path is
  exercised.
* Pass criteria: 2,000 req/s sustained, < 1 % errors and throttles, p95 < 800 ms.
* If k6 reports `dropped_iterations`, the load generator itself was the
  bottleneck.

A 15-minute run costs roughly **$5**:
* ~1.8M requests per function plus GB-seconds;
* DynamoDB reads ≈ $0.50;
* logs < $0.50.

Check Cost Explorer the next day.

## Cost guardrails

* **LLM spend cap ($1/month by default):** the gateway counts every LLM
  call's tokens (follow-up rewrite, HyDE, answer; thinking included) and
  prices them with `LLM_PRICE_*`. Before a new question reaches the LLM it
  reserves $0.01 against the day's ($0.10) and month's ($1.00) spend with a
  conditional DynamoDB write, then settles at the real cost. Over a cap:
  HTTP 429 until the next UTC day or month; cached answers and search still
  work. Change the caps with the `LlmBudgetMonthlyUsd` / `LlmBudgetDailyUsd`
  stack parameters. Measured: ~$0.0055 per new question (2027 prices), so
  $1 is ~180 new questions a month.
* **Fail closed:** if DynamoDB cannot be reached, new questions get a 503
  (no LLM call); cached answers keep working. Verified against the real table
  under concurrency (60 parallel requests on a $0.10 day: exactly 10 allowed;
  25 parallel requests from one user: exactly 6), see
  `api_gateway/tests/test_usage_limits_dynamodb.py`.
* **Per-user limits:** 6 new questions per hour and 15 per day per client IP
  (salted hash, from the Lambda request context). Users behind one public IP
  (an office or campus network) share these limits, and changing IP resets
  them. They are fair-use limits, not authentication; the spend cap is the
  hard guarantee.
* **Compute caps:** the LLM budget does not cover cached answers or
  `/api/search`, which still run Lambda. The prod gateway therefore has 10
  reserved concurrent instances (repository variable
  `PROD_GATEWAY_CONCURRENCY`; requests beyond them get 429 at once), which
  bounds the worst case at roughly $1 an hour, and each client may make 120
  requests a minute across `/api` (`ClientRequestsPerMinute`, per instance;
  429 with `Retry-After`). With few instances, one caller cannot spread
  across many counters. Prod only: the load-test stack is never limited.
* **IP salt:** client IPs are hashed with a random salt kept as an SSM
  SecureString (`UsageSaltParameter`, default `/legal-rag/usage_salt`), so
  stored hashes cannot be reversed with the public default salt. Create it
  once:
  ```bash
  aws ssm put-parameter --region ap-south-1 --name /legal-rag/usage_salt \
    --type SecureString --value "$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
  ```
  If it is missing the gateway logs an error and uses the default salt.
* **Budget alert:** sends email at 80 % of actual spend and 100 % of
  forecast. Created by the prod stack when `BUDGET_EMAIL` is set.
* **Kill switch:** throttles all traffic instantly. Undo by redeploying.
  ```bash
  aws lambda put-function-concurrency --region ap-south-1 \
    --function-name legal-rag-prod-gateway --reserved-concurrent-executions 0
  ```
* **Logs:** 7-day retention; prod logs at WARNING level.

## Teardown

```bash
aws cloudformation delete-stack --stack-name legal-rag-loadtest
aws cloudformation delete-stack --stack-name legal-rag-prod
# The corpus bucket is retained on purpose; empty and delete it by hand:
aws s3 rm --recursive s3://<bucket> && aws s3 rb s3://<bucket>
```

## Retiring the old EC2 deployment (one time)

The EC2 files have been removed from the repository. If an instance from the
old `deployment/aws_setup.sh` still exists, delete its resources by hand
(double-check the IDs):

1. Terminate the EC2 instance.
2. Release any Elastic IP (it is billed even when detached).
3. Delete leftover EBS volumes and snapshots.
4. Delete the security group, route table, subnets, internet gateway and VPC.
