# Grafana links: GPU run, 2,000 req/s step

Times come from the k6 process start/exit (watcher), plus the fixed phase
lengths: warm-up 30 s, ramp 1 m, steady 3 m, ramp-down 30 s. Accuracy is
about ±2 s.

| Window | Start | End | Link |
|---|---|---|---|
| Steady phase (3 min) | 2026-12-09 17:17:45 IST | 2026-12-09 17:20:45 IST | [open](http://localhost:3000/d/legal-rag-overview?from=1796816865310&to=1796817045310) |
| Whole 2,000 req/s step | 2026-12-09 17:16:15 IST | 2026-12-09 17:21:16 IST | [open](http://localhost:3000/d/legal-rag-overview?from=1796816775310&to=1796817076751) |

Steady phase epoch ms: from=1796816865310 to=1796817045310

GPU utilisation during the steady phase: mean 13 %, max 20 %; memory up to 2794 MiB (179 samples, from gpu-util.csv).
