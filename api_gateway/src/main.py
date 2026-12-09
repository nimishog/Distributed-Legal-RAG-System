import logging
import time
from contextlib import asynccontextmanager

import psutil
from fastapi import FastAPI, Depends, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .config import get_settings
from .dependencies import get_answer_cache, get_llm_client, get_router_client
from .routers.ask import router as ask_router
from .schemas.models import HealthResponse, SystemHealthResponse
from .services.llm_client import LLMClient
from .utils.auth import APIKeyAuthMiddleware
from .utils.metrics import CONTENT_TYPE_LATEST, render_metrics
from .utils.tracing import init_tracing

settings = get_settings()

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

_start_time = time.time()


class _BackendHealth:
    """Caches the search backend's health so /health stays cheap.

    Probing the router on every /health call opened a new router connection
    per probe; under load those probes queued behind real traffic and made a
    busy-but-working gateway report itself as down.
    """

    def __init__(self, ttl: float):
        self.ttl = ttl
        self.checked_at = 0.0
        self.healthy = False

    async def get(self, backend) -> bool:
        now = time.monotonic()
        if now - self.checked_at >= self.ttl:
            self.healthy = await backend.health_check()
            self.checked_at = now
        return self.healthy


_backend_health = _BackendHealth(ttl=settings.health_cache_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting API Gateway...")

    router_client = get_router_client()
    await router_client.initialize()

    llm_client = get_llm_client()
    await llm_client.initialize()
    get_answer_cache()

    logger.info(
        "Startup complete: search_backend=%s embedding_loaded=%s embedding_device=%s "
        "embedding_batching=%s llm_mode=%s concurrency=%d queue_timeout=%.1fs corpus_version=%s",
        settings.search_backend,
        llm_client._embedding_model is not None,
        llm_client.embedding_device,
        settings.embedding_batching,
        settings.llm_mode,
        settings.rate_limit_concurrent,
        settings.queue_timeout_seconds,
        settings.corpus_version,
    )

    yield

    logger.info("Shutting down API Gateway...")
    await router_client.close()
    await llm_client.close()
    logger.info("Shutdown complete")


app = FastAPI(
    title="Legal RAG API Gateway",
    description="Distributed Legal RAG System - API Gateway",
    version="2.0.0",
    lifespan=lifespan,
)

# Instrumentation must happen before the ASGI app starts (adds middleware)
init_tracing(app)

app.add_middleware(APIKeyAuthMiddleware)

# Added last so it is the outermost middleware: CORS preflights and error
# responses (including 401s from the API-key check) carry CORS headers.
if settings.cors_mode.lower() == "app":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_origin_regex=settings.cors_origin_regex or None,
        allow_credentials=settings.cors_allow_credentials,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-API-Key", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Retry-After"],
    )

app.include_router(ask_router)


@app.get("/ready")
async def ready(llm_client: LLMClient = Depends(get_llm_client)):
    """Process readiness (model loaded). Does not touch the search backend.

    Used by the Lambda Web Adapter's readiness check, so a slow or cold
    router never blocks the gateway from starting.
    """
    if llm_client._embedding_model is None:
        return JSONResponse(status_code=503, content={"ready": False})
    return {
        "ready": True,
        "embedding_device": llm_client.embedding_device,
        "embedding_batching": llm_client.batching_enabled,
    }


@app.get("/health", response_model=HealthResponse)
async def health_check(
    router_client=Depends(get_router_client),
    llm_client: LLMClient = Depends(get_llm_client),
):
    router_healthy = await _backend_health.get(router_client)
    embedding_loaded = llm_client._embedding_model is not None
    llm_ready = getattr(llm_client, "llm_ready", True)

    healthy = router_healthy and embedding_loaded and llm_ready

    body = HealthResponse(
        status="healthy" if healthy else "degraded",
        healthy=healthy,
        router_connected=router_healthy,
        embedding_model_loaded=embedding_loaded,
    )
    if not healthy:
        return JSONResponse(status_code=503, content=body.model_dump(mode="json"))
    return body


@app.get("/system-health", response_model=SystemHealthResponse)
async def system_health():
    if not settings.expose_system_health:
        raise HTTPException(status_code=404, detail="Not found")
    cpu_percent = psutil.cpu_percent(interval=0.1)
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = psutil.disk_usage("/")

    return SystemHealthResponse(
        status="ok",
        cpu_percent=cpu_percent,
        memory_percent=memory.percent,
        memory_available_mb=memory.available / (1024 * 1024),
        swap_percent=swap.percent,
        disk_percent=disk.percent,
        uptime_seconds=time.time() - _start_time,
    )


@app.get("/metrics")
async def metrics():
    # Aggregates every uvicorn worker when PROMETHEUS_MULTIPROC_DIR is set.
    return Response(content=render_metrics(), media_type=CONTENT_TYPE_LATEST)


@app.get("/")
async def root():
    return {
        "service": "Legal RAG API Gateway",
        "version": "2.0.0",
        "docs": "/docs",
        "health": "/health",
        "metrics": "/metrics",
    }
