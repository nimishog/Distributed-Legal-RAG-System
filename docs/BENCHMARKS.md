# Local benchmarks

These steps produce two kinds of numbers on a single machine, with no cloud
cost:

- **Retrieval quality**: recall@k and MRR on the 100 labelled
  `legal-rag-bench` questions (`make eval`).
- **Capacity**: the highest request rate the stack sustains with every
  steady-state threshold met (`make bench-local`), on CPU or with GPU query
  embeddings.

The defaults assume a 16-thread host (e.g. Ryzen 7 7840HS, 32 GB):
- the stack runs on threads `0-11` (`STACK_CPUS`);
- k6 runs on threads `12-15` (`K6_CPUS`).

Adjust both variables for other machines. Run on native Linux: WSL2 adds
virtualisation overhead to Docker networking and CPU scheduling.

## One-time setup

```bash
# Docker Engine, then the standalone docker-compose v2 binary
sudo curl -fsSL -o /usr/local/bin/docker-compose \
  https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64
sudo chmod +x /usr/local/bin/docker-compose
# k6: https://grafana.com/docs/k6/latest/set-up/install-k6/
# Network limits for high request rates
sudo sysctl -w net.core.somaxconn=4096 net.ipv4.ip_local_port_range="1024 65535" net.ipv4.tcp_tw_reuse=1
```

**GPU runs only** (NVIDIA, e.g. RTX 4060):
- install the NVIDIA driver (`nvidia-smi` must work);
- install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html),
  then `sudo nvidia-ctk runtime configure --runtime=docker && sudo systemctl restart docker`;
- check that `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi`
  prints your GPU.

## Run

```bash
cp .env.example .env              # mock LLM by default: no LLM API cost
make bench-up                     # CPU embeddings   (GPU: make bench-up GPU=1)
make bench-ingest                 # full corpus, once per fresh volume
make eval                         # recall@k / MRR -> eval/results/
make bench-local                  # stepped capacity test -> bench-results/<time>-search/
```

What `bench-up` changes compared with `make up`:
- every container is pinned to `STACK_CPUS`;
- pool and thread sizes are tuned for 12 threads;
- the answer cache is off and the LLM is mocked;
- cAdvisor and the frontend are not started, so the Container Memory panel
  stays empty.

Prometheus and Grafana (http://localhost:3000) stay up, so you can take
screenshots during a run. The capacity numbers below come from k6, not from
Grafana. Before the multiprocess-metrics fix, the gateway request-rate and
latency panels showed a single random worker, so screenshots of those panels
from the 2026-12-09 runs are not reliable. The CPU, RAM and Postgres panels
were, although Postgres then showed shard 0 only.

What `bench-local` does:
- runs the `users_10k` k6 scenario once per step (default
  `250 500 1000 1500 2000` req/s);
- each step runs warm-up → ramp → **steady (3 min)** → ramp-down;
- each step passes only if its steady phase meets every threshold:
  p95 < 500 ms, under 1 % errors, under 1 % throttled;
- it stops at the first failing step;
- `results.md` in the results folder holds the table and the sustained
  capacity.

Useful variations:

```bash
BENCH_STEPS="1200 1400 1600 1800" make bench-local   # refine around the limit
ENDPOINT=ask make bench-local                        # full RAG path (mock LLM)
HOLD_DURATION=5m BENCH_STEPS=2000 make bench-local   # a longer headline run
make bench-down                                      # stop (GPU stack: make bench-down GPU=1)
```

## Reading the results

- **Sustained capacity**: the highest step that passed, with no dropped
  iterations. 1 query every 5 s per user means `users = req/s × 5`, so
  2,000 req/s is 10,000 users.
- **Dropped iterations** mean k6 could not start requests on schedule. There
  are two possible causes:
  - k6 is short of CPU. The result then reflects the load generator, so give
    k6 more threads (`K6_CPUS`) or the stack fewer (`STACK_CPUS`).
  - The stack is so slow that every VU is waiting on a response and k6 hits
    `MAX_VUS` (3,000). The stack is then the limit.

  To tell them apart, check the CPU use of the k6 threads in Grafana or
  node_exporter. In the failing steps below, k6's threads were only 14–33 % busy,
  so the stack was the limit.
- **Ramp p95** is reported separately. It captures scale-up behaviour; on
  this local stack there are no cold starts once the warm-up has run.
- `environment.json` records the CPU, GPU, embedding device, CPU split and
  git commit for each run. Keep it with the numbers.

## Results

### Current: snowflake-arctic-embed-s with title-prefixed chunks (2026-12-10, `510118c`)

Measured on 2026-12-10 with `/api/search` (embedding plus sharded search, no LLM), full corpus (8,940 chunks, 17,880 rows with RF = 2), answer cache off, default steps with `BENCH_STOP_ON_FAIL=1` (each run stops after its first failing step).

**Environment:** cpu: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, threads: 16, memory_gb: 30.1, gpu: NVIDIA GeForce RTX 4060 Laptop GPU, kernel: 7.0.0-48-generic (native Linux), stack_cpus: 0-11, k6_cpus: 12-15, git_commit: 510118c, embedding batching on. Mock LLM. Unlike the 2026-12-09 run, cAdvisor and the frontend were not running.

#### Capacity: CPU vs GPU query embeddings

- **CPU (ONNX, micro-batched):** sustained **250 req/s** (≈ 1,250 users at 1 query / 5 s), steady p95 37 ms, p99 43 ms, errors 0.00%.
- **GPU (CUDA, RTX 4060 Laptop, micro-batched):** sustained **500 req/s** (≈ 2,500 users at 1 query / 5 s), steady p95 19 ms, p99 25 ms, errors 0.00%.

| Target req/s | CPU achieved | CPU p95 / p99 ms | CPU errors | CPU | GPU achieved | GPU p95 / p99 ms | GPU errors | GPU |
|---|---|---|---|---|---|---|---|---|
| 250 | 250.0 | 37 / 43 | 0.00% | PASS | 250.0 | 10 / 11 | 0.00% | PASS |
| 500 | 463.5 | 7472 / 7752 | 40.07% | FAIL (8,069 dropped) | 500.0 | 19 / 25 | 0.00% | PASS |
| 1,000 | not run | | | | 957.4 | 3493 / 3725 | 0.00% | FAIL (7,861 dropped) |
| 1,500 / 2,000 | not run | | | | not run | | | |

Every CPU error at 500 req/s was a throttled response: the gateway counted only `server_busy` errors (requests that waited out the 5 s queue timeout).

What the numbers show:
- Compared with the MiniLM run below, the highest passing step halved: CPU 500 → 250 req/s, GPU 1,000 → 500 req/s. The steps are coarse, so the true limits lie between 250 and 500 req/s (CPU) and between 500 and 1,000 req/s (GPU). Refine with `BENCH_STEPS`.
- The two runs differ in model and in code (`657dcf3` → `510118c`, which includes router changes, notably a shared upstream thread pool), so the drop is not attributed to the model alone. The evidence points at CPU: arctic-s has twice MiniLM's layers, and the failing steps saturated the stack's threads.
- CPU, 500 req/s steady phase: threads 0-11 were 11.7 of 12 cores busy (node_exporter), k6's threads 12-15 only 14 % busy, router search p95 234 ms. The 12 stack threads were the limit.
- GPU, 1,000 req/s steady phase: threads 0-11 were 11.6 of 12 cores busy, k6's threads 26 % busy, GPU utilisation 24.5 % mean (max 47 %, `bench-results/gpu-arctic-s/gpu-util.csv`; steady window taken from the k6 summary's end time, ±a few seconds). The GPU is not the limit; the CPU threads shared by gateway, router, shard nodes and pgvector are.
- Below capacity, arctic-s latency stayed low (steady p95 37 ms on CPU at 250 req/s, 19 ms on GPU at 500 req/s).
- **The 2,000 req/s (10,000-user) target is not met on this machine.**

#### Retrieval quality (same stacks, measured before each load test)

| Run | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 | Not in top 30 chunks | Eval p50 / p95 latency |
|---|---|---|---|---|---|---|---|
| CPU | 0.23 | 0.36 | 0.42 | 0.48 | 0.311 | 41/100 | 36 / 60 ms |
| GPU | 0.23 | 0.36 | 0.42 | 0.48 | 0.311 | 41/100 | 11 / 117 ms |

CPU and GPU give identical recall, matching the offline numbers in [RETRIEVAL_EXPERIMENTS.md](RETRIEVAL_EXPERIMENTS.md).

Raw outputs: `bench-results/cpu-arctic-s/` and `bench-results/gpu-arctic-s/` (per-step k6 summaries, `results.md`, `environment.json`), `eval/results/retrieval-20261210T003524Z.json` (CPU) and `eval/results/retrieval-20261210T010000Z.json` (GPU).

### Before: all-MiniLM-L6-v2 (2026-12-09, `657dcf3`)

Measured on 2026-12-09 with `/api/search` (embedding plus sharded search, no LLM), full corpus (8,940 chunks, RF = 2), answer cache off.

**Environment:** cpu: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, threads: 16, memory_gb: 30.1, gpu: NVIDIA GeForce RTX 4060 Laptop GPU, kernel: 7.0.0-48-generic, stack_cpus: 0-11, k6_cpus: 12-15, git_commit: 657dcf3. The stack ran on threads 0-11 (6 physical cores) and k6 on whole cores 6-7. Mock LLM. cAdvisor and the frontend were left running, unpinned.

#### Capacity: CPU vs GPU query embeddings

- **CPU (ONNX, micro-batched):** sustained **500 req/s** (≈ 2,500 users at 1 query / 5 s), steady p95 38 ms, p99 58 ms, errors 0.00%.
- **GPU (CUDA, RTX 4060 Laptop, micro-batched):** sustained **1,000 req/s** (≈ 5,000 users at 1 query / 5 s), steady p95 164 ms, p99 217 ms, errors 0.00%.

| Target req/s | CPU achieved | CPU p95 ms | CPU errors | CPU | GPU achieved | GPU p95 ms | GPU errors | GPU |
|---|---|---|---|---|---|---|---|---|
| 250 | 250.0 | 18 | 0.00% | PASS | 250.0 | 9 | 0.00% | PASS |
| 500 | 500.0 | 38 | 0.00% | PASS | 500.0 | 11 | 0.00% | PASS |
| 1,000 | 599.3 | 5980 | 0.80% | FAIL (78,037 dropped) | 1000.0 | 164 | 0.00% | PASS |
| 1,500 | 616.2 | 6083 | 3.82% | FAIL (182,633 dropped) | 1137.2 | 3004 | 0.00% | FAIL (68,614 dropped) |
| 2,000 | 632.0 | 6203 | 6.40% | FAIL (289,961 dropped) | 1132.3 | 3990 | 0.00% | FAIL (172,571 dropped) |

A step passes when its 3-minute steady phase meets every threshold (p95 < 500 ms, < 1 % errors, < 1 % throttled) with no dropped iterations. Every error in these runs was a throttled response (HTTP 429/503): requests that waited out the gateway's 5 s queue timeout.

What the numbers show:
- GPU embeddings doubled sustained throughput, from 500 to 1,000 req/s, and cut low-load latency by about 70 % (p95 at 500 req/s: 38 → 11 ms).
- Above capacity, the CPU stack plateaus at about 600–630 req/s and sheds load (up to 6.40% throttled at 2,000). The GPU stack plateaus at about 1,135 req/s with no errors but multi-second queueing.
- The GPU is not the limit at the plateau: utilisation during the 2,000 req/s steady phase averaged 13 % (max 20 %, `bench-results/gpu/gpu-util.csv`). The remaining bottleneck is the 12 CPU threads shared by the gateway, router, shard nodes and pgvector. In both 2,000 req/s steady phases, node_exporter shows threads 0-11 at 96–100 % busy, while k6's threads 12-15 were only 24–33 % busy.
- In the failing steps, dropped iterations mean k6 reached its 3,000-VU cap because requests were queueing for seconds. The stack set the limit, not the load generator.
- **The 2,000 req/s (10,000-user) target is not met on this machine.**

#### Retrieval quality (100 legal-rag-bench questions, passage level)

| Run | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 | Not in top 30 chunks | Eval p95 latency |
|---|---|---|---|---|---|---|---|
| CPU | 0.14 | 0.24 | 0.34 | 0.42 | 0.216 | 48/100 | 33 ms |
| GPU | 0.14 | 0.24 | 0.35 | 0.42 | 0.216 | 48/100 | 12 ms |

The two runs differ by one question at recall@5, because CPU and CUDA embeddings differ slightly numerically. Retrieval quality is low: all-MiniLM-L6-v2 is a small general-purpose model, and 48 of 100 relevant passages are not in the top 30 chunks. The default model has since changed to snowflake-arctic-embed-s; its re-measured numbers are above.

Raw outputs for this run: `bench-results/cpu/` and `bench-results/gpu/` (per-step k6 summaries, `results.md`, `environment.json`, `grafana-links.md`), and `eval/results/`.

## Writing it up

State exactly what was measured. With the results above:

> Sustained **500 req/s** (≈ 2,500 concurrent users at one query per 5 s)
> retrieval throughput with p95 **19 ms** and 0 % errors on 6 cores
> (12 threads) of a Ryzen 7 7840HS with GPU query embeddings (RTX 4060
> Laptop), fanning each query out to 3 replicated C++ shards (pgvector).
> Recall@5 = **0.42** on legal-rag-bench.

> GPU micro-batched embeddings raised sustained throughput from 250 to
> 500 req/s.

For a new run, replace the numbers and keep the same structure. Don't present
these figures as LLM answers per second: the load test uses the mock LLM.
Don't claim the 2,000 req/s target from this machine either: it was not met
locally.

These are local results from 2026-12-10. Since then, 2,000 req/s has been
measured on AWS Lambda (README, "Load test on AWS"), and recall@5 rose to
0.72 with a fine-tuned embedding model and HyDE
([RETRIEVAL_EXPERIMENTS.md](RETRIEVAL_EXPERIMENTS.md), round 2). Quote those
for the current system, and keep the local numbers labelled as local.
