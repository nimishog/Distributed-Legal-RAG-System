"""HyDE query expansion for /api/ask: the search embeds the question plus a
hypothetical answering passage, and never fails because the expansion did."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config import Settings
from src.services.llm_client import HYDE_TEMPLATE, LLMClient, clean_hyde

Q = "Ann took Ben's bike, meaning to keep it. What must the prosecution prove?"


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


def test_hyde_reply_is_cleaned():
    assert clean_hyde('<thought>x</thought>Passage: "Theft requires appropriation."') == "Theft requires appropriation."


def test_prompt_matches_the_offline_experiment():
    # eval/rewrite_queries.py measured this exact prompt; keep them in step.
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "eval" / "rewrite_queries.py"
    if not path.exists():
        pytest.skip("eval/ not available")
    for phrase in ("Write the passage of the Charge Book (60-120 words)", "neutral, explanatory style",
                   "Do not mention the people in the question."):
        assert phrase in HYDE_TEMPLATE and phrase in path.read_text()


@pytest.mark.asyncio
async def test_question_is_searched_with_the_passage_appended():
    client = make_client()
    client.client.chat.completions.create = AsyncMock(return_value=reply("Theft requires appropriation of property."))
    text, how = await client.expand_query(Q)
    assert how == "hyde"
    assert text == f"{Q}\nTheft requires appropriation of property."
    kwargs = client.client.chat.completions.create.call_args.kwargs
    assert kwargs["timeout"] <= 10 and kwargs["temperature"] == 0.0
    assert "thinking_config" in str(kwargs.get("extra_body"))  # Gemma thinking off


@pytest.mark.asyncio
async def test_failure_searches_the_plain_question():
    client = make_client()
    client.client.chat.completions.create = AsyncMock(side_effect=RuntimeError("503 high demand"))
    assert await client.expand_query(Q) == (Q, "fallback")
    client.client.chat.completions.create = AsyncMock(return_value=reply("<thought>only thinking"))
    assert await client.expand_query(Q) == (Q, "fallback")


@pytest.mark.asyncio
async def test_skipped_when_off_in_mock_mode_or_circuit_open():
    from src.utils.retry import CircuitState

    client = make_client(QUERY_EXPANSION="none")
    client.client.chat.completions.create = AsyncMock()
    assert await client.expand_query(Q) == (Q, "off")

    client = make_client()
    client.llm_mode = "mock"
    assert await client.expand_query(Q) == (Q, "off")

    client = make_client()
    client.client.chat.completions.create = AsyncMock()
    with patch("src.services.llm_client._llm_circuit_breaker.get_state", return_value=CircuitState.OPEN):
        assert await client.expand_query(Q) == (Q, "fallback")
    client.client.chat.completions.create.assert_not_called()
