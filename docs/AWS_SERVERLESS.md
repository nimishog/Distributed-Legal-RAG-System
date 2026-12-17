# Serverless deployment (AWS Lambda, scales to zero)

Production runs entirely on AWS Lambda in `ap-south-1`. Nothing is billed for
compute while there is no traffic; only storage (S3 snapshots, DynamoDB cache
items, ECR images, 7-day logs) costs anything at idle.

```
Vercel SPA ──HTTPS──▶ Lambda Function URL
  gateway Lambda   (api_gateway image: FastAPI + Lambda Web Adapter)
    1. answer cache: in-process LRU → DynamoDB (on-demand, TTL)
    2. ONNX snowflake-arctic-embed-s query embedding (fastembed, no torch)
    3. lambda:Invoke router  ──▶  router Lambda (C++, ROLE=router)
                                    parallel Invoke → shard-0 / shard-1 / shard-2
                                    (C++, ROLE=shard, snapshots in memory)
    4. LLM answer: OpenAI gpt-4o-mini by default, or Gemma 4 via the Gemini
       API (LlmModel / LlmBaseUrl), or LLM_MODE=mock → cache complete answers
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
| gateway | 1024 MB | ~60–80 ms (embed ~15, router ~35, DynamoDB ~10) | ~160 |
| router | 256 MB | ~30–40 ms est. (measured p50 14 ms) | ~80 |
| shard ×3 | 512 MB | ~5–10 ms est. (measured p50 2 ms) | ~20 each |

These figures assume `LLM_MODE=mock` and requests that miss the cache. With
the real LLM, each request holds its gateway instance for 1–3 s. Real traffic
at that volume depends on the answer cache, and on the LLM provider's rate
limits: about 500 req/s on gpt-4o-mini even at OpenAI's top usage tier, and
far less on the Gemini API's free tier if you use Gemma.

Back-pressure comes from Lambda concurrency: the account quota, and
optionally `GatewayReservedConcurrency`. Requests above the limit get
**HTTP 429** immediately instead of queueing up, which also limits spend.

## Lambda concurrency quota

**Why it matters.** "Concurrent executions" (Service Quotas code
`L-B99A9384`) is the account-wide, per-Region number of Lambda instances that
can run at once. The documented default is 1,000, but new accounts often
start much lower, sometimes 10. Every request above the limit is rejected
with **HTTP 429**. Each question here keeps 5 functions busy at once
(gateway, router, 3 shards), so 2,000 req/s needs about 350 concurrent
executions. On top of that, AWS keeps 100 unreserved for every other
function in the account.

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

The prod deploy reserves **10** by default: the Function URL is public, and
the cap bounds how many questions can reach the LLM provider at once. That needs a
quota of at least 110. On a smaller quota, set the repository variable
`PROD_GATEWAY_CONCURRENCY` to `0` (no reservation; the account quota is then
the only cap). The loadtest stack defaults to no reservation. Either way, also
set a monthly spending limit with the LLM provider.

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
   * **OpenAI (default):** an OpenAI key. Set a monthly hard usage limit in
     the OpenAI dashboard.
   * **Gemma 4 via the Gemini API:** a Google AI Studio key, plus the
     repository variables `LLM_MODEL` (`gemma-4-26b-a4b-it` or
     `gemma-4-31b-it`) and `LLM_BASE_URL`
     (`https://generativelanguage.googleapis.com/v1beta/openai/`). The free
     tier has low rate limits and is sometimes overloaded ("high demand");
     excess requests get a 503 with `Retry-After`. Prefer the 26B model: in
     testing it answered in about 2 s, the 31B in about 17 s, which leaves
     little room under the gateway's 30 s Lambda timeout.
   Add `--overwrite` to replace an existing key.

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
```

The workflow runs fetch → chunk → embed on the GitHub runner, builds the 3
shard snapshots with `shard_builder`, uploads them to
`s3://<bucket>/corpus/<version>/`, then updates the stack's `CorpusVersion`.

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
