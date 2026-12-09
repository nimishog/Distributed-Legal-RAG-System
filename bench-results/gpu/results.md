**Environment:** cpu: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, threads: 16, memory_gb: 30.1, gpu: NVIDIA GeForce RTX 4060 Laptop GPU, kernel: 7.0.0-48-generic, embedding_device: cuda, embedding_batching: True, endpoint: search, stack_cpus: 0-11, k6_cpus: 12-15, git_commit: 657dcf3

| Target req/s | Achieved req/s | p50 ms | p95 ms | p99 ms | Errors | Throttled | Ramp p95 ms | Dropped | Result |
|---|---|---|---|---|---|---|---|---|---|
| 250 | 250.0 | 8 | 9 | 10 | 0.00% | 0.00% | 9 | 0 | PASS |
| 500 | 500.0 | 8 | 11 | 13 | 0.00% | 0.00% | 11 | 0 | PASS |
| 1000 | 1000.0 | 42 | 164 | 217 | 0.00% | 0.00% | 63 | 0 | PASS |
| 1500 | 1137.2 | 2609 | 3004 | 3176 | 0.00% | 0.00% | 1110 | 68614 | FAIL |
| 2000 | 1132.3 | 2494 | 3990 | 4179 | 0.00% | 0.00% | 2759 | 172571 | FAIL |

**Sustained capacity:** 1000 req/s (≈ 5,000 users at 1 query / 5 s), steady p95 164 ms, p99 217 ms, errors 0.00%.
