"""/metrics must aggregate every uvicorn worker in multiprocess mode.

prometheus_client reads PROMETHEUS_MULTIPROC_DIR when it is imported, so
each "worker" runs in its own subprocess, just as uvicorn's workers do.
"""
import os
import subprocess
import sys
from pathlib import Path

GATEWAY_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = GATEWAY_DIR.parent

WORKER = """
import sys
from src.routers.ask import REQUEST_RATE
from src.utils.retry import CIRCUIT_BREAKER_STATE
REQUEST_RATE.labels(method="POST", endpoint="/api/search", status="200").inc(int(sys.argv[1]))
CIRCUIT_BREAKER_STATE.labels(component="router", operation="search").set(int(sys.argv[2]))
"""

SCRAPE = """
from src.utils.metrics import render_metrics
print(render_metrics().decode())
"""


def _run(code, env, *args):
    result = subprocess.run(
        [sys.executable, "-c", code, *args],
        cwd=GATEWAY_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def _value(exposition, prefix):
    for line in exposition.splitlines():
        if line.startswith(prefix):
            return float(line.rsplit(" ", 1)[1])
    raise AssertionError(f"{prefix} not found in:\n{exposition}")


def test_metrics_sum_across_worker_processes(tmp_path):
    env = dict(os.environ)
    env["PROMETHEUS_MULTIPROC_DIR"] = str(tmp_path)
    env["PYTHONPATH"] = os.pathsep.join([str(GATEWAY_DIR), str(REPO_ROOT)])

    # Two workers: 3 and 4 requests; breaker states closed (0) and open (1).
    _run(WORKER, env, "3", "0")
    _run(WORKER, env, "4", "1")

    exposition = _run(SCRAPE, env)
    total = _value(
        exposition,
        'api_gateway_http_requests_total{endpoint="/api/search",method="POST",status="200"}',
    )
    assert total == 7
    # The gauge reports the worst state across workers.
    assert _value(
        exposition, 'circuit_breaker_state{component="router",operation="search"}'
    ) == 1


def test_metrics_use_default_registry_without_multiproc_dir(monkeypatch):
    monkeypatch.delenv("PROMETHEUS_MULTIPROC_DIR", raising=False)
    from src.utils.metrics import multiprocess_enabled, render_metrics

    assert not multiprocess_enabled()
    # The default registry includes the in-process collectors.
    assert b"python_info" in render_metrics()
