import time
import json
import logging
import asyncio
from typing import AsyncIterator, Optional
from fastapi import APIRouter, HTTPException, Request, Depends
from fastapi.responses import StreamingResponse
from prometheus_client import Histogram, Counter, Gauge
from openai import OpenAIError, RateLimitError

from ..config import get_settings
from ..dependencies import (
    get_answer_cache,
    get_client_limiter,
    get_llm_client,
    get_router_client,
    get_semaphore,
    get_usage_limiter,
)
from ..services.client_rate_limit import ClientRateLimiter
from ..schemas.models import AskRequest, AskResponse, Citation, SearchRequest, SearchResponse
from ..schemas.models import SearchResult as SearchHit
from ..services.answer_cache import AnswerCache
from ..services.db_client import RouterError
from ..services.llm_client import LLMClient
from ..services.usage_limits import LimitExceeded, UsageLimiter, client_id, start_meter
from ..utils.retry import CircuitBreakerOpenError
from ..utils.auth import verify_api_key
from ..utils.tracing import start_span, add_span_attributes

logger = logging.getLogger(__name__)

async def limit_client(
    request: Request,
    limiter: ClientRateLimiter = Depends(get_client_limiter),
    usage: UsageLimiter = Depends(get_usage_limiter),
):
    """Requests per minute per client, before any work is done. Applies to
    every /api route, cached answers and /api/search included: they cost no
    LLM tokens but still cost compute."""
    if not limiter.enabled:
        return
    host = request.client.host if request.client else ""
    wait = limiter.check(client_id(request.headers, host, usage.salt))
    if wait is not None:
        USAGE_LIMITED.labels(kind="client_rate").inc()
        raise HTTPException(
            status_code=429,
            detail="Too many requests from your address. Please wait a moment and try again.",
            headers={"Retry-After": str(wait)},
        )


router = APIRouter(prefix="/api", tags=["ask"], dependencies=[Depends(verify_api_key), Depends(limit_client)])

# RED Metrics (Rate, Errors, Duration)
REQUEST_RATE = Counter(
    "api_gateway_http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
)

REQUEST_DURATION = Histogram(
    "api_gateway_http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "endpoint"],
    buckets=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0],
)

REQUEST_ERRORS = Counter(
    "api_gateway_http_request_errors_total",
    "Total HTTP request errors",
    ["method", "endpoint", "error_type"],
)

# Business metrics
LLM_LATENCY = Histogram(
    "api_gateway_llm_latency_seconds",
    "LLM generation latency in seconds",
    buckets=[0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0],
)

PROMPT_TOKENS = Counter(
    "api_gateway_llm_prompt_tokens_total",
    "Total prompt tokens",
)

COMPLETION_TOKENS = Counter(
    "api_gateway_llm_completion_tokens_total",
    "Total completion tokens",
)

# Dependency metrics
DEPENDENCY_LATENCY = Histogram(
    "api_gateway_dependency_latency_seconds",
    "Downstream dependency latency",
    ["dependency", "operation"],
    buckets=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0],
)

DEPENDENCY_ERRORS = Counter(
    "api_gateway_dependency_errors_total",
    "Downstream dependency errors",
    ["dependency", "operation", "error_type"],
)

QUERY_EXPANSIONS = Counter(
    "api_gateway_query_expansion_total",
    "Searches for /api/ask, by how the query was expanded",
    ["method"],  # hyde | fallback | off
)

USAGE_LIMITED = Counter(
    "api_gateway_usage_limited_total",
    "Questions refused by the per-user limits or the LLM budget",
    ["kind"],  # user_hour | user_day | budget_day | budget_month | unavailable | client_rate
)

LLM_SPEND = Counter(
    "api_gateway_llm_spend_usd_total",
    "Estimated LLM spend in USD (token usage x configured prices)",
)

FOLLOW_UPS = Counter(
    "api_gateway_follow_up_total",
    "Follow-up questions, by how the search query was obtained",
    ["method"],  # rewritten | fallback
)

CACHE_RESULTS = Counter(
    "api_gateway_answer_cache_total",
    "Answer cache lookups",
    ["result"],
)


class EmbeddingError(Exception):
    """The query could not be embedded (model or runtime failure)."""


async def _embed(llm_client: LLMClient, question: str):
    # Wrapped so an embedding failure is reported as one, not as an LLM or
    # search failure (it would otherwise hit the generic RuntimeError handler).
    try:
        return await llm_client.embed_query_async(question)
    except Exception as e:
        raise EmbeddingError(str(e)) from e


class LLMError(Exception):
    """Answer generation failed in the LLM client (e.g. no API client configured)."""


async def _generate(llm_client: LLMClient, question: str, search_results, history=None):
    # Only a RuntimeError raised by answer generation is an LLM failure. The
    # same exception type from anywhere else is an internal error (500).
    try:
        return await llm_client.generate_answer(question=question, search_results=search_results, history=history)
    except RuntimeError as e:
        raise LLMError(str(e)) from e


def _embedding_error(e: EmbeddingError) -> HTTPException:
    DEPENDENCY_ERRORS.labels(dependency="embedding", operation="embed", error_type="embedding_error").inc()
    logger.error(f"Embedding error: {e}")
    return _error(503, "Embedding service unavailable", "embedding_error", retry_after=1)


def _error(status: int, detail: str, error_type: str, retry_after: Optional[int] = None) -> HTTPException:
    REQUEST_RATE.labels(method="POST", endpoint="/ask", status=str(status)).inc()
    REQUEST_ERRORS.labels(method="POST", endpoint="/ask", error_type=error_type).inc()
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return HTTPException(status_code=status, detail=detail, headers=headers)


_request_context_checked = False


def _warn_if_no_request_context(request: Request) -> None:
    """On Lambda, per-user identity comes from the Function URL's request
    context. Without it every caller shares the adapter's local address, so
    per-user limits would act as one global limit: say so once per instance."""
    global _request_context_checked
    if _request_context_checked:
        return
    _request_context_checked = True
    import os

    if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        if "x-amzn-request-context" in request.headers:
            logger.warning("usage limits: per-user identity from the Lambda request context")
        else:
            logger.warning("usage limits: no x-amzn-request-context header; per-user limits are shared")


async def _reserve(limiter: UsageLimiter, request: Request):
    """Per-user limits and the LLM budget, checked after a cache miss (cached
    answers cost nothing). Raises a 429 HTTPException when a limit is hit."""
    host = request.client.host if request.client else ""
    _warn_if_no_request_context(request)
    try:
        return await limiter.reserve(client_id(request.headers, host, limiter.salt))
    except LimitExceeded as e:
        USAGE_LIMITED.labels(kind=e.kind).inc()
        raise _error(429, e.message, e.kind, retry_after=e.retry_after)
    except Exception as e:
        # Fail closed: without the counters the budget cannot be enforced, so
        # no LLM call is made. Cached answers (checked before this) still work.
        USAGE_LIMITED.labels(kind="unavailable").inc()
        logger.error(f"Usage limits unavailable, refusing new questions: {e}")
        raise _error(
            503,
            "New questions are paused for a moment: the usage counters are unavailable. "
            "Questions already asked still answer.",
            "limits_unavailable",
            retry_after=30,
        )


async def _settle(limiter: UsageLimiter, reservation, usage) -> None:
    try:
        LLM_SPEND.inc(await limiter.settle(reservation, usage))
    except Exception as e:  # accounting must never fail an answer
        logger.warning(f"LLM spend accounting failed: {e}")


def _from_cache(payload: dict, ask_request: AskRequest, start_time: float) -> AskResponse:
    total_latency = (time.perf_counter() - start_time) * 1000
    REQUEST_RATE.labels(method="POST", endpoint="/ask", status="200").inc()
    REQUEST_DURATION.labels(method="POST", endpoint="/ask").observe(total_latency / 1000)
    return AskResponse(
        answer=payload["answer"],
        citations=[Citation(**c) for c in payload.get("citations", [])] if ask_request.include_citations else [],
        search_latency_ms=0.0,
        llm_latency_ms=0.0,
        total_latency_ms=total_latency,
        model=payload["model"],
        partial=False,
        search_results_count=payload.get("search_results_count", 0),
        cached=True,
        grounded=payload.get("grounded", True),
        truncated=payload.get("truncated", False),
    )


@router.post("/ask", response_model=AskResponse)
async def ask_question(
    request: Request,
    ask_request: AskRequest,
    router_client=Depends(get_router_client),
    llm_client: LLMClient = Depends(get_llm_client),
    semaphore: asyncio.Semaphore = Depends(get_semaphore),
    answer_cache: AnswerCache = Depends(get_answer_cache),
    limiter: UsageLimiter = Depends(get_usage_limiter),
):
    start_time = time.perf_counter()
    settings = get_settings()

    if not ask_request.question.strip():
        raise _error(400, "Question cannot be empty", "bad_request")

    # 1. Answer cache: repeated questions cost no embedding, search or LLM.
    #    Follow-ups are never cached: their meaning depends on the conversation.
    history = ask_request.history
    cache_key = None if history else answer_cache.key(ask_request.question, ask_request.top_k)
    if cache_key:
        cached = await answer_cache.get(cache_key)
        if cached is not None:
            CACHE_RESULTS.labels(result="hit").inc()
            return _from_cache(cached, ask_request, start_time)
        CACHE_RESULTS.labels(result="miss").inc()

    # 2. Per-user limits and the LLM budget (only questions that reach the LLM).
    reservation = await _reserve(limiter, request)
    usage = start_meter()

    # 3. Bounded concurrency with fail-fast: under overload a quick 503 keeps
    #    the service responsive instead of queueing requests into timeouts.
    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=settings.queue_timeout_seconds)
    except asyncio.TimeoutError:
        await _settle(limiter, reservation, usage)
        raise _error(503, "Server busy, please retry", "server_busy", retry_after=1)

    try:
        if await request.is_disconnected():
            raise HTTPException(status_code=499, detail="Client disconnected")

        search_query, how = await llm_client.condense_question(history, ask_request.question)
        if history:
            FOLLOW_UPS.labels(method=how).inc()
        search_text, expansion = await llm_client.expand_query(search_query)
        QUERY_EXPANSIONS.labels(method=expansion).inc()

        with start_span("embed_query") as span:
            add_span_attributes({"question.length": len(ask_request.question)})
            embed_start = time.perf_counter()
            query_embedding = await _embed(llm_client, search_text)
            if span:
                span.set_attribute("embed.latency_ms", (time.perf_counter() - embed_start) * 1000)

        with start_span("vector_search") as span:
            search_start = time.perf_counter()
            outcome = await router_client.search(embedding=query_embedding, top_k=ask_request.top_k)
            search_latency = (time.perf_counter() - search_start) * 1000
            if span:
                span.set_attribute("search.latency_ms", search_latency)
                span.set_attribute("search.results_count", len(outcome.results))

        with start_span("llm_generate") as span:
            if await request.is_disconnected():
                raise HTTPException(status_code=499, detail="Client disconnected")
            llm_response = await _generate(llm_client, ask_request.question, outcome.results, history)
            if span:
                span.set_attribute("llm.latency_ms", llm_response.latency_ms)
                span.set_attribute("llm.prompt_tokens", llm_response.prompt_tokens)
                span.set_attribute("llm.completion_tokens", llm_response.completion_tokens)

        total_latency = (time.perf_counter() - start_time) * 1000

        REQUEST_RATE.labels(method="POST", endpoint="/ask", status="200").inc()
        REQUEST_DURATION.labels(method="POST", endpoint="/ask").observe(total_latency / 1000)
        LLM_LATENCY.observe(llm_response.latency_ms / 1000)
        PROMPT_TOKENS.inc(llm_response.prompt_tokens)
        COMPLETION_TOKENS.inc(llm_response.completion_tokens)
        DEPENDENCY_LATENCY.labels(dependency="router", operation="search").observe(search_latency / 1000)
        DEPENDENCY_LATENCY.labels(dependency="llm", operation="generate").observe(llm_response.latency_ms / 1000)

        # 3. Cache complete answers only: a partial search may have missed
        #    relevant passages, so it must not be served to later askers.
        if cache_key and not outcome.partial:
            await answer_cache.put(cache_key, {
                "answer": llm_response.answer,
                "citations": [c.model_dump(mode="json") for c in llm_response.citations],
                "model": settings.openai_model,
                "search_results_count": len(outcome.results),
                "grounded": llm_response.grounded,
                "truncated": llm_response.truncated,
            })

        return AskResponse(
            answer=llm_response.answer,
            citations=llm_response.citations if ask_request.include_citations else [],
            search_latency_ms=search_latency,
            llm_latency_ms=llm_response.latency_ms,
            total_latency_ms=total_latency,
            model=settings.openai_model,
            partial=outcome.partial,
            search_results_count=len(outcome.results),
            cached=False,
            standalone_question=search_query if how == "rewritten" else None,
            grounded=llm_response.grounded,
            truncated=llm_response.truncated,
        )

    except HTTPException:
        raise

    except Exception as e:
        raise _ask_failure(e)

    finally:
        semaphore.release()
        await _settle(limiter, reservation, usage)


def _ask_failure(e: Exception) -> HTTPException:
    """Map a failure while answering a question to an HTTP error (and metrics).

    Shared by /ask and /ask/stream. The order matters: the router raises the
    built-in TimeoutError/ConnectionError, the LLM SDK its own error types.
    Must be called from inside an `except` block (logs the traceback).
    """
    if isinstance(e, EmbeddingError):
        return _embedding_error(e)
    if isinstance(e, CircuitBreakerOpenError):
        logger.error(f"Circuit breaker open for {e.component}.{e.operation}")
        dependency = "router" if e.component == "router" else "llm"
        DEPENDENCY_ERRORS.labels(dependency=dependency, operation=e.operation, error_type="circuit_open").inc()
        what = "Search" if dependency == "router" else "LLM"
        return _error(503, f"{what} service temporarily unavailable (circuit open)", "circuit_open", retry_after=5)
    if isinstance(e, RouterError):
        DEPENDENCY_ERRORS.labels(dependency="router", operation="search", error_type=e.code).inc()
        logger.error(f"Router error: {e}")
        return _error(502, "Search service returned an error", "router_error")
    if isinstance(e, TimeoutError):
        DEPENDENCY_ERRORS.labels(dependency="router", operation="search", error_type="timeout").inc()
        logger.error(f"Timeout: {e}")
        return _error(504, "Search service timed out", "timeout")
    if isinstance(e, ConnectionError):
        DEPENDENCY_ERRORS.labels(dependency="router", operation="search", error_type="connection_error").inc()
        logger.error(f"Router connection error: {e}")
        return _error(503, "Search service unavailable", "connection_error", retry_after=1)
    if isinstance(e, RateLimitError):
        DEPENDENCY_ERRORS.labels(dependency="llm", operation="generate", error_type="rate_limited").inc()
        logger.error(f"LLM provider rate limit: {e}")
        return _error(503, "LLM service unavailable (rate limited)", "llm_rate_limited", retry_after=5)
    if isinstance(e, OpenAIError):
        DEPENDENCY_ERRORS.labels(dependency="llm", operation="generate", error_type="llm_api_error").inc()
        logger.error(f"LLM API error: {e}")
        return _error(503, "LLM service unavailable", "llm_error")
    if isinstance(e, LLMError):
        DEPENDENCY_ERRORS.labels(dependency="llm", operation="generate", error_type="runtime_error").inc()
        logger.error(f"LLM error: {e}")
        return _error(503, "LLM service unavailable", "llm_error")
    logger.exception(f"Internal error: {e}")
    return _error(500, "Internal server error", "internal_error")


def _search_backend_error(e: Exception) -> HTTPException:
    """Map a search-path failure to the same HTTP semantics as /ask."""
    if isinstance(e, EmbeddingError):
        return _embedding_error(e)
    if isinstance(e, CircuitBreakerOpenError):
        return _error(503, "Search service temporarily unavailable (circuit open)", "circuit_open", retry_after=5)
    if isinstance(e, RouterError):
        DEPENDENCY_ERRORS.labels(dependency="router", operation="search", error_type=e.code).inc()
        return _error(502, "Search service returned an error", "router_error")
    if isinstance(e, TimeoutError):
        DEPENDENCY_ERRORS.labels(dependency="router", operation="search", error_type="timeout").inc()
        return _error(504, "Search service timed out", "timeout")
    if isinstance(e, ConnectionError):
        DEPENDENCY_ERRORS.labels(dependency="router", operation="search", error_type="connection_error").inc()
        return _error(503, "Search service unavailable", "connection_error", retry_after=1)
    logger.exception(f"Internal error: {e}")
    return _error(500, "Internal server error", "internal_error")


@router.get("/quota")
async def quota(request: Request, limiter: UsageLimiter = Depends(get_usage_limiter)):
    """The caller's remaining new questions (hour and day) and whether the
    shared daily LLM budget is open. Read-only: costs nothing, counts nothing."""
    host = request.client.host if request.client else ""
    try:
        return await limiter.status(client_id(request.headers, host, limiter.salt))
    except Exception as e:  # never break the UI over a counter
        logger.warning(f"Quota status failed: {e}")
        return {"enabled": False}


@router.post("/search", response_model=SearchResponse)
async def search(
    search_request: SearchRequest,
    router_client=Depends(get_router_client),
    llm_client: LLMClient = Depends(get_llm_client),
    semaphore: asyncio.Semaphore = Depends(get_semaphore),
):
    """Retrieval only: embedding + sharded vector search, no LLM, no cache.

    Used by the retrieval benchmark (eval/retrieval_eval.py) and for
    measuring search throughput independently of the LLM.
    """
    start_time = time.perf_counter()
    if not search_request.question.strip():
        raise _error(400, "Question cannot be empty", "bad_request")

    try:
        await asyncio.wait_for(semaphore.acquire(), timeout=get_settings().queue_timeout_seconds)
    except asyncio.TimeoutError:
        raise _error(503, "Server busy, please retry", "server_busy", retry_after=1)

    try:
        embed_start = time.perf_counter()
        embedding = await _embed(llm_client, search_request.question)
        embed_latency = (time.perf_counter() - embed_start) * 1000

        search_start = time.perf_counter()
        outcome = await router_client.search(embedding=embedding, top_k=search_request.top_k)
        search_latency = (time.perf_counter() - search_start) * 1000
    except HTTPException:
        raise
    except Exception as e:
        raise _search_backend_error(e)
    finally:
        semaphore.release()

    total_latency = (time.perf_counter() - start_time) * 1000
    REQUEST_RATE.labels(method="POST", endpoint="/search", status="200").inc()
    REQUEST_DURATION.labels(method="POST", endpoint="/search").observe(total_latency / 1000)
    DEPENDENCY_LATENCY.labels(dependency="router", operation="search").observe(search_latency / 1000)

    return SearchResponse(
        results=[SearchHit(id=r.id, text=r.text, score=r.score, metadata=r.metadata) for r in outcome.results],
        partial=outcome.partial,
        embed_latency_ms=embed_latency,
        search_latency_ms=search_latency,
        total_latency_ms=total_latency,
    )


# ---------------------------------------------------------------------------
# Streaming answers (Server-Sent Events)
# ---------------------------------------------------------------------------

def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'), default=str)}\n\n"


def _sse_error(exc: HTTPException) -> str:
    retry_after = (exc.headers or {}).get("Retry-After")
    return _sse("error", {
        "status": exc.status_code,
        "detail": exc.detail,
        "retry_after": int(retry_after) if retry_after else None,
    })


@router.post("/ask/stream")
async def ask_stream(
    request: Request,
    ask_request: AskRequest,
    router_client=Depends(get_router_client),
    llm_client: LLMClient = Depends(get_llm_client),
    semaphore: asyncio.Semaphore = Depends(get_semaphore),
    answer_cache: AnswerCache = Depends(get_answer_cache),
    limiter: UsageLimiter = Depends(get_usage_limiter),
):
    """Answer a question as a stream of Server-Sent Events.

    Same pipeline, limits and error mapping as /ask, but the client sees real
    progress and the answer as it is generated:

      status   {"stage": "understanding" | "searching" | "reading" | "writing", ...}
               ("understanding" has follow_up; "searching" has the rewritten
               standalone query for a follow-up, else null)
      sources  {"citations": [...]}   every retrieved passage, numbered as in the prompt
      delta    {"text": "..."}        the next piece of the answer
      done     {...AskResponse...}    final answer, the passages it cited, latencies
      error    {"status", "detail", "retry_after"}   instead of done, on failure

    A cached answer is sent as a single `done`. Errors after the stream has
    started arrive as an `error` event (the HTTP status is already 200).
    """
    settings = get_settings()
    if not ask_request.question.strip():
        raise _error(400, "Question cannot be empty", "bad_request")

    history = ask_request.history

    async def events() -> AsyncIterator[str]:
        start_time = time.perf_counter()
        # Follow-ups are never cached: their meaning depends on the conversation.
        cache_key = None if history else answer_cache.key(ask_request.question, ask_request.top_k)
        if cache_key:
            cached = await answer_cache.get(cache_key)
            if cached is not None:
                CACHE_RESULTS.labels(result="hit").inc()
                yield _sse("done", _from_cache(cached, ask_request, start_time).model_dump(mode="json"))
                return
            CACHE_RESULTS.labels(result="miss").inc()

        try:
            reservation = await _reserve(limiter, request)
        except HTTPException as e:
            yield _sse_error(e)
            return
        usage = start_meter()

        # Acquired inside the generator, so a client that disconnects before
        # the stream starts never holds (or leaks) a slot.
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=settings.queue_timeout_seconds)
        except asyncio.TimeoutError:
            await _settle(limiter, reservation, usage)
            yield _sse_error(_error(503, "Server busy, please retry", "server_busy", retry_after=1))
            return

        answer_stream = None
        try:
            yield _sse("status", {"stage": "understanding", "follow_up": bool(history)})
            search_query, how = await llm_client.condense_question(history, ask_request.question)
            if history:
                FOLLOW_UPS.labels(method=how).inc()
            search_text, expansion = await llm_client.expand_query(search_query)
            QUERY_EXPANSIONS.labels(method=expansion).inc()
            query_embedding = await _embed(llm_client, search_text)

            yield _sse("status", {"stage": "searching", "query": search_query if how == "rewritten" else None})
            search_start = time.perf_counter()
            outcome = await router_client.search(embedding=query_embedding, top_k=ask_request.top_k)
            search_latency = (time.perf_counter() - search_start) * 1000

            yield _sse("status", {"stage": "reading", "passages": len(outcome.results), "partial": outcome.partial})
            yield _sse("sources", {"citations": [
                Citation(index=i, source_id=r.id, text=r.text[:500] + ("..." if len(r.text) > 500 else ""),
                         score=r.score, metadata=r.metadata).model_dump(mode="json")
                for i, r in enumerate(outcome.results, 1)
            ]})

            yield _sse("status", {"stage": "writing"})
            answer_stream = llm_client.stream_answer(ask_request.question, outcome.results, history=history)
            llm_response = None
            try:
                async for kind, value in answer_stream:
                    if kind == "delta":
                        yield _sse("delta", {"text": value})
                    else:
                        llm_response = value
            except RuntimeError as e:
                # Same meaning as in /ask: a RuntimeError from generation is an LLM failure.
                raise LLMError(str(e)) from e

            total_latency = (time.perf_counter() - start_time) * 1000
            REQUEST_RATE.labels(method="POST", endpoint="/ask/stream", status="200").inc()
            REQUEST_DURATION.labels(method="POST", endpoint="/ask/stream").observe(total_latency / 1000)
            LLM_LATENCY.observe(llm_response.latency_ms / 1000)
            PROMPT_TOKENS.inc(llm_response.prompt_tokens)
            COMPLETION_TOKENS.inc(llm_response.completion_tokens)
            DEPENDENCY_LATENCY.labels(dependency="router", operation="search").observe(search_latency / 1000)
            DEPENDENCY_LATENCY.labels(dependency="llm", operation="generate").observe(llm_response.latency_ms / 1000)

            if cache_key and not outcome.partial:
                await answer_cache.put(cache_key, {
                    "answer": llm_response.answer,
                    "citations": [c.model_dump(mode="json") for c in llm_response.citations],
                    "model": settings.openai_model,
                    "search_results_count": len(outcome.results),
                    "grounded": llm_response.grounded,
                    "truncated": llm_response.truncated,
                })

            yield _sse("done", AskResponse(
                answer=llm_response.answer,
                citations=llm_response.citations if ask_request.include_citations else [],
                search_latency_ms=search_latency,
                llm_latency_ms=llm_response.latency_ms,
                total_latency_ms=total_latency,
                model=settings.openai_model,
                partial=outcome.partial,
                search_results_count=len(outcome.results),
                cached=False,
                standalone_question=search_query if how == "rewritten" else None,
                grounded=llm_response.grounded,
                truncated=llm_response.truncated,
            ).model_dump(mode="json"))

        except asyncio.CancelledError:
            raise  # client went away: just clean up
        except HTTPException as e:
            yield _sse_error(e)
        except Exception as e:
            yield _sse_error(_ask_failure(e))
        finally:
            if answer_stream is not None:
                await answer_stream.aclose()
            semaphore.release()
            await _settle(limiter, reservation, usage)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # Stop proxies (nginx and similar) from buffering the stream.
            "X-Accel-Buffering": "no",
        },
    )
