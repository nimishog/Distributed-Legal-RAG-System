**Environment:** cpu: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, threads: 16, memory_gb: 30.1, gpu: NVIDIA GeForce RTX 4060 Laptop GPU, kernel: 7.0.0-48-generic, embedding_device: cuda, embedding_batching: True, endpoint: search, stack_cpus: 0-11, k6_cpus: 12-15, git_commit: 510118c

| Target req/s | Achieved req/s | p50 ms | p95 ms | p99 ms | Errors | Throttled | Ramp p95 ms | Dropped | Result |
|---|---|---|---|---|---|---|---|---|---|
| 250 | 250.0 | 9 | 10 | 11 | 0.00% | 0.00% | 10 | 0 | PASS |
| 500 | 500.0 | 12 | 19 | 25 | 0.00% | 0.00% | 15 | 0 | PASS |
| 1000 | 957.4 | 2084 | 3493 | 3725 | 0.00% | 0.00% | 336 | 7861 | FAIL |

**Sustained capacity:** 500 req/s (≈ 2,500 users at 1 query / 5 s), steady p95 19 ms, p99 25 ms, errors 0.00%.
