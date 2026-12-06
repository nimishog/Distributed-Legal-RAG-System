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
- cAdvisor and the frontend are not started.

Prometheus and Grafana (http://localhost:3000) stay up, so you can take
screenshots during a run.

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
- **Dropped iterations** mean k6 itself could not generate the load, so the
  result reflects the load generator, not the stack. Give k6 more threads
  (`K6_CPUS`) or fewer to the stack (`STACK_CPUS`).
- **Ramp p95** is reported separately. It captures scale-up behaviour; on
  this local stack there are no cold starts once the warm-up has run.
- `environment.json` records the CPU, GPU, embedding device, CPU split and
  git commit for each run. Keep it with the numbers.

## Writing it up

State exactly what was measured:

> Sustained **N req/s** (≈ 5N concurrent users at one query per 5 s)
> retrieval throughput with p95 **X ms** and under 1 % errors on a single
> 8-core Ryzen 7 7840HS, fanning each query out to 3 replicated C++ shards
> (pgvector). Recall@5 = **R** on legal-rag-bench.

If the GPU result is better, compare the two runs: "GPU micro-batched
embeddings raised sustained throughput from A to B req/s." Don't present
these figures as LLM answers per second: the load test uses the mock LLM.
