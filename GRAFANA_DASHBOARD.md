# Grafana Dashboard Documentation

## Dashboard Overview

The Grafana dashboard (`grafana-dashboard.json`) monitors the Distributed Legal
RAG stack. It is provisioned automatically by `docker-compose.local.yml`:

- `provisioning/datasource.yaml` registers the Prometheus datasource.
- `provisioning/dashboards.yaml` points at `/var/lib/grafana/dashboards`.
- `grafana-dashboard.json` is mounted at `/var/lib/grafana/dashboards/home.json`.

![The dashboard during a retrieval benchmark run and a few answered questions](docs/images/grafana-dashboard.png)

Only metrics that are actually exported are shown. The router and C++ database
nodes do not expose Prometheus metrics, so there are no fictional
`cpp_router_*` / `cpp_database_*` panels.

## Accessing the Dashboard

```
URL: http://localhost:3000
Username: admin
Password: admin
```

## Panel Layout

### Row 1: System Resources (node-exporter)
| Panel | Metric |
|-------|--------|
| System RAM Usage | `(1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100` |
| System Swap Usage | `(node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes) / node_memory_SwapTotal_bytes * 100` |
| System CPU Usage | `100 - (avg by(instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)` |
| Service Health | `min by (job) (up)`: one tile per scrape job (the three postgres exporters share one) |

### Row 2: API Gateway
| Panel | Metric |
|-------|--------|
| API Gateway Request Rate | `sum(rate(api_gateway_http_requests_total[1m])) by (endpoint, status)` |
| API Gateway Latency | `histogram_quantile(0.50/0.95, sum(rate(api_gateway_http_request_duration_seconds_bucket[5m])) by (le, endpoint))` + LLM latency |

The gateway runs several uvicorn workers (6 locally, 8–10 in the bench
stacks). `PROMETHEUS_MULTIPROC_DIR` makes `/metrics` aggregate all of them
(prometheus_client multiprocess mode, `api_gateway/src/utils/metrics.py`).
Without it, each scrape reads one random worker: counters jump between
workers, and `rate()` treats every drop as a reset, so the panels show
phantom traffic of thousands of req/s with no load.

### Row 3: LLM & Database
| Panel | Metric |
|-------|--------|
| LLM Token Throughput | `rate(api_gateway_llm_prompt_tokens_total[1m])`, `rate(api_gateway_llm_completion_tokens_total[1m])` |
| Postgres Transaction Rate | `sum by (shard) (rate(pg_stat_database_xact_commit{datname="legal_rag"}[1m]))`, plus the all-shard total |

### Row 4: Containers
| Panel | Metric |
|-------|--------|
| Container Memory Usage | `container_memory_usage_bytes{name=~"legal-rag-.*"}` (cAdvisor v0.61; v0.55+ is needed with Docker's containerd image store) |
| Postgres Connections | `sum by (shard) (pg_stat_database_numbackends{datname="legal_rag"})` |
| Answer Cache | `sum by (result) (rate(api_gateway_answer_cache_total[1m]))`: hits and misses |

One postgres_exporter runs per shard (`postgres_exporter`, `_1`, `_2`), and
Prometheus labels them `shard-0/1/2`.

## Expected Metrics for a Healthy System

| Metric | Expected Range |
|--------|----------------|
| RAM Usage | 60-85% |
| Swap Usage | 10-40% |
| CPU Usage | 20-60% |
| API Gateway p95 Latency | < 2s (includes LLM) |
| LLM Latency | 500-2000ms |
| Container Memory | < 80% of limits |
| All Services | UP (1) |

## Using Grafana During k6 Stress Tests (for Screenshots)

1. **Start the monitoring stack** (if it is not already running):
   ```bash
   chmod +x scripts/setup-monitoring.sh
   ./scripts/setup-monitoring.sh
   ```
   This starts Prometheus, Grafana, and the exporters defined in
   `docker-compose.local.yml`.

2. **Verify Prometheus is scraping the gateway**:
   Open http://localhost:9090/targets and confirm `api-gateway` shows `UP`.

3. **Open Grafana**:
   http://localhost:3000 (admin/admin). The "Distributed Legal RAG - System
   Overview" dashboard is auto-provisioned from `grafana-dashboard.json`.

4. **Run your k6 test** in another terminal:
   ```bash
   make load-test
   # or against a deployed stack (GatewayUrl output):
   k6 run -e BASE_URL=<GatewayUrl> k6-load-test.js
   ```

5. **Take screenshots** while the test is running. The most useful panels for
   load-test evidence are:
   - API Gateway Request Rate (req/s)
   - API Gateway Latency (seconds) — watch p95 climb
   - LLM Token Throughput
   - System RAM / Swap / CPU Usage
   - Container Memory Usage

6. **After the test**, leave Grafana running for a few minutes so the
   `rate()` queries have data to display in the final screenshots.

## Troubleshooting

### No Data in Panels
- Verify scrape targets: http://localhost:9090/targets
- Ensure the exporters are running: `docker-compose -f docker-compose.local.yml ps`
- Check the API Gateway `/metrics` endpoint responds.
- Container Memory empty: the benchmark stack does not start cAdvisor (it is
  in the `full` profile). On the normal stack, check the cAdvisor logs for
  `failed to identify the read-write layer`: an old cAdvisor cannot read
  Docker's containerd image store.
- The Answer Cache panel is flat during benchmarks: the bench stack turns the
  cache off.

### Service Health DOWN
- Check container logs: `docker-compose -f docker-compose.local.yml logs <service>`
- Verify network connectivity between containers.
