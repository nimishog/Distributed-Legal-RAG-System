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
cp .env.example .env              # mock LLM by default: no OpenAI cost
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
  node_exporter. In the runs below, k6's threads were only 24–33 % busy, so
  the stack was the limit.
- **Ramp p95** is reported separately. It captures scale-up behaviour; on
  this local stack there are no cold starts once the warm-up has run.
- `environment.json` records the CPU, GPU, embedding device, CPU split and
  git commit for each run. Keep it with the numbers.

## Results

Measured on 2026-12-09 with `/api/search` (embedding plus sharded search, no LLM), full corpus (8,940 chunks, RF = 2), answer cache off.

**Environment:** cpu: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, threads: 16, memory_gb: 30.1, gpu: NVIDIA GeForce RTX 4060 Laptop GPU, kernel: 7.0.0-48-generic, stack_cpus: 0-11, k6_cpus: 12-15, git_commit: 657dcf3. The stack ran on threads 0-11 (6 physical cores) and k6 on whole cores 6-7. Mock LLM. cAdvisor and the frontend were left running, unpinned.

### Capacity: CPU vs GPU query embeddings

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

### Retrieval quality (100 legal-rag-bench questions, passage level)

| Run | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 | Not in top 30 chunks | Eval p95 latency |
|---|---|---|---|---|---|---|---|
| CPU | 0.14 | 0.24 | 0.34 | 0.42 | 0.216 | 48/100 | 33 ms |
| GPU | 0.14 | 0.24 | 0.35 | 0.42 | 0.216 | 48/100 | 12 ms |

The two runs differ by one question at recall@5, because CPU and CUDA embeddings differ slightly numerically. Retrieval quality is low: all-MiniLM-L6-v2 is a small general-purpose model, and 48 of 100 relevant passages are not in the top 30 chunks. The default model has since changed to snowflake-arctic-embed-s with title-prefixed chunks (recall@5 0.42 offline; see [RETRIEVAL_EXPERIMENTS.md](RETRIEVAL_EXPERIMENTS.md)). These capacity and latency figures were measured with MiniLM and should be re-run.

Raw outputs: `bench-results/cpu/` and `bench-results/gpu/` (per-step k6 summaries, `results.md`, `environment.json`, `grafana-links.md`), and `eval/results/`.

## Writing it up

State exactly what was measured. With the results above:

> Sustained **1,000 req/s** (≈ 5,000 concurrent users at one query per 5 s)
> retrieval throughput with p95 **164 ms** and 0 % errors on 6 cores
> (12 threads) of a Ryzen 7 7840HS with GPU query embeddings (RTX 4060
> Laptop), fanning each query out to 3 replicated C++ shards (pgvector).
> Recall@5 = **0.35** on legal-rag-bench.

> GPU micro-batched embeddings raised sustained throughput from 500 to
> 1,000 req/s.

For a new run, replace the numbers and keep the same structure. Don't present
these figures as LLM answers per second: the load test uses the mock LLM.
Don't claim the 2,000 req/s target either: it was not met locally.
