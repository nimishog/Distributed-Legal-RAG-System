"""POST /api/ask/stream: progress events, streamed answer, errors as events."""

import asyncio
import json

import pytest

from src.dependencies import get_semaphore
from src.schemas.models import Citation
from src.services.db_client import RouterError, SearchOutcome
from src.services.llm_client import LLMResponse


def parse_sse(body: str):
    """[(event, data), ...] from a text/event-stream body."""
    events = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((fields["event"], json.loads(fields["data"])))
    return events


def streaming_llm(chunks, fail_after=None):
    """A stream_answer replacement: yields deltas, then done (or raises)."""

    async def stream_answer(question, results, history=None):
        for i, chunk in enumerate(chunks):
            if fail_after is not None and i == fail_after:
                raise RuntimeError("model fell over")
            yield ("delta", chunk)
        answer = "".join(chunks)
        yield ("done", LLMResponse(
            answer=answer,
            citations=[Citation(index=1, source_id=results[0].id, text=results[0].text, score=results[0].score,
                                metadata=results[0].metadata)],
            prompt_tokens=10, completion_tokens=5, latency_ms=50.0,
        ))

    return stream_answer


@pytest.fixture
def shared_semaphore(test_app):
    sem = asyncio.Semaphore(2)
    test_app.dependency_overrides[get_semaphore] = lambda: sem
    return sem


async def ask(async_client, question="What is theft?", **extra):
    r = await async_client.post("/api/ask/stream", json={"question": question, "top_k": 5, **extra})
    return r, (parse_sse(r.text) if r.status_code == 200 else None)


@pytest.mark.asyncio
async def test_streams_progress_sources_text_then_done(async_client, mock_llm_client, shared_semaphore):
    mock_llm_client.stream_answer = streaming_llm(["Theft is ", "dishonest ", "appropriation [1]."])
    r, events = await ask(async_client)

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    kinds = [e for e, _ in events]
    assert kinds == ["status", "status", "status", "sources", "status", "delta", "delta", "delta", "done"]
    stages = [d["stage"] for e, d in events if e == "status"]
    assert stages == ["understanding", "searching", "reading", "writing"]
    assert events[2][1]["passages"] == 2

    sources = events[3][1]["citations"]
    assert [c["index"] for c in sources] == [1, 2]

    streamed = "".join(d["text"] for e, d in events if e == "delta")
    done = events[-1][1]
    assert done["answer"] == streamed == "Theft is dishonest appropriation [1]."
    assert [c["index"] for c in done["citations"]] == [1]
    assert done["cached"] is False
    assert shared_semaphore._value == 2  # slot released


@pytest.mark.asyncio
async def test_second_identical_question_is_one_cached_done_event(async_client, mock_llm_client, mock_router_client):
    mock_llm_client.stream_answer = streaming_llm(["Answer [1]."])
    await ask(async_client, "Cache me")
    r, events = await ask(async_client, "cache  ME")

    assert [e for e, _ in events] == ["done"]
    assert events[0][1]["cached"] is True
    assert events[0][1]["answer"] == "Answer [1]."
    assert mock_router_client.search.await_count == 1


@pytest.mark.asyncio
async def test_stream_and_ask_share_the_cache(async_client, mock_llm_client):
    mock_llm_client.stream_answer = streaming_llm(["Streamed [1]."])
    await ask(async_client, "Shared")
    r = await async_client.post("/api/ask", json={"question": "Shared", "top_k": 5})
    assert r.json()["cached"] is True
    assert r.json()["answer"] == "Streamed [1]."


@pytest.mark.asyncio
async def test_partial_search_is_flagged_and_not_cached(async_client, mock_llm_client, mock_router_client):
    outcome = mock_router_client.search.return_value
    mock_router_client.search.return_value = SearchOutcome(results=outcome.results, partial=True)
    mock_llm_client.stream_answer = streaming_llm(["Maybe [1]."])
    for _ in range(2):
        _, events = await ask(async_client, "Partial?")
        assert events[2][1]["partial"] is True
        assert events[-1][1]["partial"] is True and events[-1][1]["cached"] is False
    assert mock_router_client.search.await_count == 2


@pytest.mark.asyncio
async def test_search_failure_is_an_error_event_with_the_ask_status(async_client, mock_router_client, shared_semaphore):
    mock_router_client.search.side_effect = RouterError("UPSTREAM_FAILED", "all shards down")
    r, events = await ask(async_client)
    assert r.status_code == 200
    assert events[-1] == ("error", {"status": 502, "detail": "Search service returned an error", "retry_after": None})
    assert shared_semaphore._value == 2


@pytest.mark.asyncio
async def test_llm_failure_mid_stream_is_an_llm_error_event(async_client, mock_llm_client, shared_semaphore):
    mock_llm_client.stream_answer = streaming_llm(["Partly ", "written"], fail_after=1)
    _, events = await ask(async_client, "Fails midway")
    assert ("delta", {"text": "Partly "}) in events
    assert events[-1][0] == "error"
    assert events[-1][1]["status"] == 503
    assert events[-1][1]["detail"] == "LLM service unavailable"
    assert shared_semaphore._value == 2


@pytest.mark.asyncio
async def test_busy_server_is_an_error_event_with_retry_after(async_client, test_app):
    from src.config import get_settings

    full = asyncio.Semaphore(0)
    test_app.dependency_overrides[get_semaphore] = lambda: full
    settings = get_settings()
    old_timeout = settings.queue_timeout_seconds
    settings.queue_timeout_seconds = 0.05
    try:
        _, events = await ask(async_client, "Busy?")
    finally:
        settings.queue_timeout_seconds = old_timeout
    assert events == [("error", {"status": 503, "detail": "Server busy, please retry", "retry_after": 1})]


@pytest.mark.asyncio
async def test_empty_question_is_a_plain_400(async_client):
    r = await async_client.post("/api/ask/stream", json={"question": "   ", "top_k": 5})
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_mock_mode_streams_word_by_word():
    from src.services.db_client import SearchResult
    from src.services.llm_client import LLMClient, MOCK_ANSWER

    client = LLMClient()
    client.llm_mode = "mock"
    results = [SearchResult(id="a", text="t", score=0.9, metadata={})]
    events = [e async for e in client.stream_answer("q", results)]
    deltas = [v for k, v in events if k == "delta"]
    assert len(deltas) > 3
    assert "".join(deltas) == MOCK_ANSWER
    assert events[-1][0] == "done" and events[-1][1].answer == MOCK_ANSWER
