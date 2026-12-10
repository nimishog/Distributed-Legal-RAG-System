**Environment:** cpu: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, threads: 16, memory_gb: 30.1, gpu: NVIDIA GeForce RTX 4060 Laptop GPU, kernel: 7.0.0-48-generic, embedding_device: cpu, embedding_batching: True, endpoint: search, stack_cpus: 0-11, k6_cpus: 12-15, git_commit: 510118c

| Target req/s | Achieved req/s | p50 ms | p95 ms | p99 ms | Errors | Throttled | Ramp p95 ms | Dropped | Result |
|---|---|---|---|---|---|---|---|---|---|
| 250 | 250.0 | 29 | 37 | 43 | 0.00% | 0.00% | 32 | 0 | PASS |
| 500 | 463.5 | 6590 | 7472 | 7752 | 40.07% | 40.07% | 4616 | 8069 | FAIL |

**Sustained capacity:** 250 req/s (≈ 1,250 users at 1 query / 5 s), steady p95 37 ms, p99 43 ms, errors 0.00%.
