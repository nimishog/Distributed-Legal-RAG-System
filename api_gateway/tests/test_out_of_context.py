"""Out-of-context questions are answered from general knowledge and flagged
(grounded=false) instead of being refused."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.config import Settings
from src.services.db_client import SearchResult
from src.services.llm_client import (
    GENERAL_MARKER,
    LLMClient,
    is_grounded,
    split_general_marker,
    visible_answer_text,
)

RESULTS = [SearchResult(id="a", text="Theft is ...", score=0.9, metadata={"title": "7.5.1 Theft"})]


def make_client():
    client = LLMClient()
    client.settings = Settings(**{"OPENAI_API_KEY": "k", "LLM_MODE": "openai", "OPENAI_MODEL": "gpt-4o-mini"})
    client.llm_mode = "openai"
    client.client = MagicMock()
    return client


def reply(text):
    r = MagicMock()
    r.choices = [MagicMock()]
    r.choices[0].message.content = text
    r.choices[0].finish_reason = "stop"
    r.usage = None
    return r


def test_marker_is_split_off():
    assert split_general_marker("[GENERAL]\nParis is the capital of France.") == ("Paris is the capital of France.", True)
    assert split_general_marker("  [general]: Paris.") == ("Paris.", True)
    assert split_general_marker("Theft requires appropriation [1].") == ("Theft requires appropriation [1].", False)


def test_grounded_needs_citations_and_no_marker():
    assert is_grounded("Theft ... [1]", False, ["c"]) is True
    assert is_grounded("Paris.", True, []) is False
    assert is_grounded("Theft is a crime.", False, []) is False  # uncited: not from the passages
    assert is_grounded("Insufficient context to answer this question.", False, []) is False


def test_streamed_text_never_shows_the_marker():
    stream = ["[GEN", "ERAL]", "\nParis", " is the capital."]
    raw, shown = "", []
    for chunk in stream:
        raw += chunk
        shown.append(visible_answer_text(raw))
    assert shown == ["", "", "Paris", "Paris is the capital."]
    # An ordinary answer starting with "[" (a citation) is not held back forever.
    assert visible_answer_text("[1] Theft requires") == "[1] Theft requires"


@pytest.mark.asyncio
async def test_general_answer_is_flagged_and_uncited():
    client = make_client()
    client.client.chat.completions.create = AsyncMock(return_value=reply(f"{GENERAL_MARKER}\nParis is the capital of France [1]."))
    response = await client.generate_answer("What is the capital of France?", RESULTS)
    assert response.grounded is False
    assert response.answer == "Paris is the capital of France [1]."
    assert response.citations == []  # a stray [1] in a general answer is not a citation


@pytest.mark.asyncio
async def test_cited_answer_is_grounded():
    client = make_client()
    client.client.chat.completions.create = AsyncMock(return_value=reply("Theft requires appropriation [1]."))
    response = await client.generate_answer("What is theft?", RESULTS)
    assert response.grounded is True and len(response.citations) == 1


@pytest.mark.asyncio
async def test_endpoint_returns_grounded_flag_and_caches_it(async_client, mock_llm_client):
    from src.services.llm_client import LLMResponse

    mock_llm_client.generate_answer = AsyncMock(return_value=LLMResponse(
        answer="Paris.", citations=[], prompt_tokens=1, completion_tokens=1, latency_ms=1.0, grounded=False))
    body = {"question": "What is the capital of France?"}
    first = (await async_client.post("/api/ask", json=body)).json()
    assert first["grounded"] is False and first["answer"] == "Paris."
    again = (await async_client.post("/api/ask", json=body)).json()
    assert again["cached"] is True and again["grounded"] is False


# -- answers cut off at the output-token limit -------------------------------------

def length_reply(text):
    r = reply(text)
    r.choices[0].finish_reason = "length"
    return r


@pytest.mark.asyncio
async def test_answer_stopped_by_the_token_limit_is_flagged():
    client = make_client()
    client.client.chat.completions.create = AsyncMock(return_value=length_reply("Theft requires [1] and"))
    response = await client.generate_answer("What is theft?", RESULTS)
    assert response.truncated is True
    client.client.chat.completions.create = AsyncMock(return_value=reply("Theft requires appropriation [1]."))
    assert (await client.generate_answer("What is theft?", RESULTS)).truncated is False


@pytest.mark.asyncio
async def test_streamed_answer_stopped_by_the_token_limit_is_flagged():
    client = make_client()

    def chunk(text=None, finish=None):
        c = MagicMock()
        c.usage = None
        c.choices = [MagicMock()]
        c.choices[0].delta.content = text
        c.choices[0].finish_reason = finish
        return c

    class FakeStream:
        def __aiter__(self):
            async def gen():
                for c in (chunk("[GENERAL]\nimport pygame\n"), chunk("# Move", "length")):
                    yield c
            return gen()

        async def close(self):
            pass

    client.client.chat.completions.create = AsyncMock(return_value=FakeStream())
    events = [e async for e in client.stream_answer("Build a snake game", RESULTS)]
    done = events[-1][1]
    assert done.truncated is True and done.grounded is False


@pytest.mark.asyncio
async def test_endpoint_returns_truncated_and_caches_it(async_client, mock_llm_client):
    from src.services.llm_client import LLMResponse

    mock_llm_client.generate_answer = AsyncMock(return_value=LLMResponse(
        answer="import pygame ...", citations=[], prompt_tokens=1, completion_tokens=500,
        latency_ms=1.0, grounded=False, truncated=True))
    body = {"question": "Build a snake game"}
    first = (await async_client.post("/api/ask", json=body)).json()
    assert first["truncated"] is True
    again = (await async_client.post("/api/ask", json=body)).json()
    assert again["cached"] is True and again["truncated"] is True
