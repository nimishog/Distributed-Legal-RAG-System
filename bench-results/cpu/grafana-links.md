# Grafana links: CPU run, 2,000 req/s step

Times come from the k6 process start/exit (watcher), plus the fixed phase
lengths: warm-up 30 s, ramp 1 m, steady 3 m, ramp-down 30 s. Accuracy is
about ±2 s.

| Window | Start | End | Link |
|---|---|---|---|
| Steady phase (3 min) | 2026-12-09 16:45:58 IST | 2026-12-09 16:48:58 IST | [open](http://localhost:3000/d/legal-rag-overview?from=1796814958580&to=1796815138580) |
| Whole 2,000 req/s step | 2026-12-09 16:44:28 IST | 2026-12-09 16:49:30 IST | [open](http://localhost:3000/d/legal-rag-overview?from=1796814868580&to=1796815170597) |

Steady phase epoch ms: from=1796814958580 to=1796815138580
