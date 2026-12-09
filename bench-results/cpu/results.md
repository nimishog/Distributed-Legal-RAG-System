**Environment:** cpu: AMD Ryzen 7 7840HS w/ Radeon 780M Graphics, threads: 16, memory_gb: 30.1, gpu: NVIDIA GeForce RTX 4060 Laptop GPU, kernel: 7.0.0-48-generic, embedding_device: cpu, embedding_batching: True, endpoint: search, stack_cpus: 0-11, k6_cpus: 12-15, git_commit: 657dcf3

| Target req/s | Achieved req/s | p50 ms | p95 ms | p99 ms | Errors | Throttled | Ramp p95 ms | Dropped | Result |
|---|---|---|---|---|---|---|---|---|---|
| 250 | 250.0 | 15 | 18 | 22 | 0.00% | 0.00% | 17 | 0 | PASS |
| 500 | 500.0 | 19 | 38 | 58 | 0.00% | 0.00% | 23 | 0 | PASS |
| 1000 | 599.3 | 4951 | 5980 | 6225 | 0.80% | 0.80% | 3677 | 78037 | FAIL |
| 1500 | 616.2 | 4891 | 6083 | 6452 | 3.82% | 3.82% | 5903 | 182633 | FAIL |
| 2000 | 632.0 | 4635 | 6203 | 6768 | 6.40% | 6.40% | 6004 | 289961 | FAIL |

**Sustained capacity:** 500 req/s (≈ 2,500 users at 1 query / 5 s), steady p95 38 ms, p99 58 ms, errors 0.00%.
