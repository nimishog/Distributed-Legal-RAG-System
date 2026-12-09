"""Prometheus exposition that works with several uvicorn workers.

Each uvicorn worker is a separate process with its own metric values. Without
multiprocess mode, every scrape of /metrics reads whichever worker answers,
so counters jump between workers and rate() reports phantom traffic.

When PROMETHEUS_MULTIPROC_DIR is set (the local docker-compose stack sets it),
prometheus_client writes each worker's values to files in that directory and
this module aggregates them on every scrape. When it is not set (AWS Lambda,
unit tests, a single worker) the default in-process registry is used.

The directory must exist and be emptied before the workers start; the
gateway Dockerfiles do that in their CMD.
"""
import os

from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, CollectorRegistry, generate_latest
from prometheus_client import multiprocess

MULTIPROC_ENV = "PROMETHEUS_MULTIPROC_DIR"


def multiprocess_enabled() -> bool:
    return bool(os.environ.get(MULTIPROC_ENV))


def render_metrics() -> bytes:
    """Return the Prometheus text exposition for all workers."""
    if multiprocess_enabled():
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)
        return generate_latest(registry)
    return generate_latest(REGISTRY)


__all__ = ["CONTENT_TYPE_LATEST", "render_metrics", "multiprocess_enabled"]
