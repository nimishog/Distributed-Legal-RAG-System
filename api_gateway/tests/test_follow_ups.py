"""Conversation history: follow-up questions are rewritten for search,
answered with the conversation in the prompt, and never cached."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config import Settings
from src.schemas.models import ChatTurn
from src.services.db_client import SearchResult
from src.services.llm_client import (
    MAX_HISTORY_TURNS,
    LLMClient,
    build_prompt,
    clean_condensed,
    fallback_search_query,
    history_text,
)

HISTORY = [{"question": "What must the prosecution prove for theft?", "answer": "Appropriation [1] and intent [2][3]."}]
TURNS = [ChatTurn(**t) for t in HISTORY]
RESULTS = [SearchResult(id="a", text="Body", score=0.9, metadata={"title": "7.5.1 Theft"})]


def parse_sse(body):
    out = []
    for block in body.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        out.append((fields["event"], json.loads(fields["data"])))
    return out


# --- prompt and history formatting -------------------------------------------

def test_first_question_prompt_has_no_conversation_block():
    assert "Conversation so far" not in build_prompt("Q?", RESULTS)
    assert "Conversation so far" not in build_prompt("Q?", RESULTS, [])


def test_follow_up_prompt_includes_the_conversation_before_the_passages():
    prompt = build_prompt("What about the second element?", RESULTS, TURNS)
    assert prompt.index("Conversation so far") < prompt.index("Passages:") < prompt.index("Question:")
    assert "User: What must the prosecution prove for theft?" in prompt
    assert "Question: What about the second element?" in prompt


def test_history_drops_old_citation_numbers_and_long_tails():
    turns = [ChatTurn(question=f"Q{i}", answer="Cited [1][2] and [3, 4]. " + "x " * 2000) for i in range(6)]
    text = history_text(turns)
    assert "[1]" not in text and "[3, 4]" not in text
    assert text.count("User: ") == MAX_HISTORY_TURNS  # only the most recent turns
    assert "User: Q5" in text and "User: Q0" not in text
    assert all(len(block) < 1400 for block in text.split("\n\n"))


def test_condensed_reply_is_cleaned():
    assert clean_condensed('Standalone question: "What is X?"\nextra line') == "What is X?"
    assert clean_condensed("<thought>hmm</thought>What is Y?") == "What is Y?"


# --- rewriting the follow-up -------------------------------------------------

def make_client(**env):
    client = LLMClient()
    client.settings = Settings(**{"OPENAI_API_KEY": "k", "LLM_MODE": "openai", "OPENAI_MODEL": "gemma-4-26b-a4b-it",
                                  "LLM_BASE_URL": "https://generativelanguage.googleapis.com/v1beta/openai/", **env})
    client.llm_mode = "openai"
    client.client = MagicMock()
    return client


def reply(text):
    r = MagicMock()
    r.choices = [MagicMock()]
    r.choices[0].message.content = text
    return r


@pytest.mark.asyncio
async def test_no_history_searches_the_question_itself():
    client = make_client()
    assert await client.condense_question([], "What is theft?") == ("What is theft?", "none")


@pytest.mark.asyncio
async def test_follow_up_is_rewritten_by_the_model():
    client = make_client()
    client.client.chat.completions.create = AsyncMock(
        return_value=reply("What must the prosecution prove about intention to permanently deprive for theft?")
    )
    query, how = await client.condense_question(TURNS, "What about the second element?")
    assert how == "rewritten"
    assert "intention to permanently deprive" in query
    kwargs = client.client.chat.completions.create.call_args.kwargs
    assert kwargs["timeout"] <= 10 and kwargs["max_tokens"] <= 200
    assert "What about the second element?" in kwargs["messages"][0]["content"]


@pytest.mark.asyncio
async def test_rewrite_failure_falls_back_instead_of_failing():
    client = make_client()
    client.client.chat.completions.create = AsyncMock(side_effect=RuntimeError("503 high demand"))
    query, how = await client.condense_question(TURNS, "And the second element?")
    assert how == "fallback"
    assert query == fallback_search_query(TURNS, "And the second element?")
    assert query.startswith("What must the prosecution prove for theft?")


@pytest.mark.asyncio
async def test_rewrite_is_skipped_while_the_llm_circuit_is_open():
    from src.utils.retry import CircuitState

    client = make_client()
    client.client.chat.completions.create = AsyncMock()
    with patch("src.services.llm_client._llm_circuit_breaker.get_state", return_value=CircuitState.OPEN):
        _, how = await client.condense_question(TURNS, "And then?")
    assert how == "fallback"
    client.client.chat.completions.create.assert_not_called()


@pytest.mark.asyncio
async def test_mock_mode_uses_the_fallback_query():
    client = make_client()
    client.llm_mode = "mock"
    assert (await client.condense_question(TURNS, "And then?"))[1] == "fallback"


# --- endpoints ---------------------------------------------------------------

@pytest.mark.asyncio
async def test_ask_follow_up_searches_with_the_standalone_question(async_client, mock_llm_client, mock_router_client):
    body = {"question": "What about the second element?", "top_k": 5, "history": HISTORY}
    r = await async_client.post("/api/ask", json=body)
    assert r.status_code == 200
    assert r.json()["standalone_question"] == "Standalone: What about the second element?"
    mock_llm_client.embed_query_async.assert_awaited_with("Standalone: What about the second element?")
    history_sent = mock_llm_client.generate_answer.call_args.kwargs["history"]
    assert [t.question for t in history_sent] == [HISTORY[0]["question"]]


@pytest.mark.asyncio
async def test_follow_ups_are_never_cached(async_client, mock_router_client):
    body = {"question": "And the second element?", "top_k": 5, "history": HISTORY}
    first = await async_client.post("/api/ask", json=body)
    second = await async_client.post("/api/ask", json=body)
    assert first.json()["cached"] is False and second.json()["cached"] is False
    assert mock_router_client.search.await_count == 2
    # ...and a follow-up does not fill the cache for the same words asked fresh.
    fresh = await async_client.post("/api/ask", json={"question": "And the second element?", "top_k": 5})
    assert fresh.json()["cached"] is False


@pytest.mark.asyncio
async def test_first_question_has_no_standalone_question(async_client, mock_llm_client):
    r = await async_client.post("/api/ask", json={"question": "What is theft?", "top_k": 5})
    assert r.json()["standalone_question"] is None
    mock_llm_client.embed_query_async.assert_awaited_with("What is theft?")


@pytest.mark.asyncio
async def test_stream_follow_up_reports_the_rewrite(async_client, mock_llm_client):
    async def stream_answer(question, results, history=None):
        assert [t.question for t in history] == [HISTORY[0]["question"]]
        yield ("delta", "It is intention [1].")
        from src.services.llm_client import LLMResponse
        yield ("done", LLMResponse(answer="It is intention [1].", citations=[], prompt_tokens=1, completion_tokens=1, latency_ms=1.0))

    mock_llm_client.stream_answer = stream_answer
    r = await async_client.post("/api/ask/stream", json={"question": "And the second?", "top_k": 5, "history": HISTORY})
    events = parse_sse(r.text)
    statuses = {d["stage"]: d for e, d in events if e == "status"}
    assert statuses["understanding"]["follow_up"] is True
    assert statuses["searching"]["query"] == "Standalone: And the second?"
    assert events[-1][0] == "done"
    assert events[-1][1]["standalone_question"] == "Standalone: And the second?"
    assert events[-1][1]["cached"] is False


@pytest.mark.asyncio
async def test_history_is_validated(async_client):
    too_many = {"question": "Q", "top_k": 5, "history": HISTORY * 21}
    assert (await async_client.post("/api/ask", json=too_many)).status_code == 422
    too_long = {"question": "Q", "top_k": 5, "history": [{"question": "Q", "answer": "x" * 8001}]}
    assert (await async_client.post("/api/ask/stream", json=too_long)).status_code == 422


def test_follow_ups_may_explain_or_illustrate_but_first_questions_are_unchanged():
    follow_up = build_prompt("give an example", RESULTS, TURNS)
    assert "Hypothetical example" in follow_up
    assert "every legal rule in it must come from the passages" in follow_up
    # The general rules (and their refusal wording) are the same for both.
    first = build_prompt("What is theft?", RESULTS)
    assert "Hypothetical example" not in first
    assert 'If the passages do not contain enough information to answer, reply exactly: "Insufficient context to answer this question."' in first
    assert 'reply exactly: "Insufficient context to answer this question."' in follow_up
