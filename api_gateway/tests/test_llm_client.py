"""LLM provider selection: OpenAI by default, any OpenAI-compatible endpoint
(e.g. Gemma 4 on the Gemini API) when LLM_BASE_URL is set."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.config import Settings
from src.services.db_client import SearchResult
from src.services.llm_client import SYSTEM_PROMPT, LLMClient, build_messages

GEMINI_OPENAI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def make_client(**env) -> LLMClient:
    client = LLMClient()
    client.settings = Settings(**{"OPENAI_API_KEY": "test-key", "LLM_MODE": "openai", **env})
    return client


def fake_completion(text: str):
    response = MagicMock()
    response.choices = [MagicMock()]
    response.choices[0].message.content = text
    response.usage.prompt_tokens = 10
    response.usage.completion_tokens = 5
    return response


RESULTS = [SearchResult(id="a", text="Theft requires dishonest appropriation.", score=0.8, metadata={})]


def test_gemma_gets_a_single_user_message_with_the_system_line():
    messages = build_messages("gemma-4-26b-a4b-it", "PROMPT")
    assert [m["role"] for m in messages] == ["user"]
    assert messages[0]["content"].startswith(SYSTEM_PROMPT)
    assert messages[0]["content"].endswith("PROMPT")


def test_other_models_keep_the_system_message():
    messages = build_messages("gpt-4o-mini", "PROMPT")
    assert messages == [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "PROMPT"},
    ]


@pytest.mark.asyncio
async def test_base_url_is_passed_to_the_sdk_when_set():
    client = make_client(LLM_BASE_URL=GEMINI_OPENAI_URL, OPENAI_MODEL="gemma-4-31b-it")
    with patch("src.services.llm_client.AsyncOpenAI") as sdk:
        await client.initialize()
    assert sdk.call_args.kwargs["base_url"] == GEMINI_OPENAI_URL
    assert sdk.call_args.kwargs["api_key"] == "test-key"
    assert client.llm_ready


@pytest.mark.asyncio
async def test_no_base_url_means_openai():
    client = make_client()
    with patch("src.services.llm_client.AsyncOpenAI") as sdk:
        await client.initialize()
    assert sdk.call_args.kwargs["base_url"] is None


@pytest.mark.asyncio
async def test_gemma_request_uses_the_model_and_folded_prompt():
    client = make_client(LLM_BASE_URL=GEMINI_OPENAI_URL, OPENAI_MODEL="gemma-4-26b-a4b-it")
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=fake_completion("It is theft [1]."))

    response = await client.generate_answer("What is theft?", RESULTS)

    kwargs = client.client.chat.completions.create.call_args.kwargs
    assert kwargs["model"] == "gemma-4-26b-a4b-it"
    assert [m["role"] for m in kwargs["messages"]] == ["user"]
    assert "What is theft?" in kwargs["messages"][0]["content"]
    assert response.answer == "It is theft [1]."
    assert [c.index for c in response.citations] == [1]


def test_gemma_on_gemini_api_requests_minimal_thinking():
    from src.services.llm_client import provider_extra_body

    extra = provider_extra_body("gemma-4-26b-a4b-it", GEMINI_OPENAI_URL)
    assert extra == {"extra_body": {"google": {"thinking_config": {"thinking_level": "minimal"}}}}
    # Not for other models or other endpoints.
    assert provider_extra_body("gpt-4o-mini", "") is None
    assert provider_extra_body("gemma-4-26b-a4b-it", "http://localhost:11434/v1") is None


def test_gemini_on_gemini_api_requests_low_thinking():
    # Gemini 3.x rejects "minimal"; "low" keeps answers fast.
    from src.services.llm_client import provider_extra_body

    extra = provider_extra_body("gemini-3.8-flash", GEMINI_OPENAI_URL)
    assert extra == {"extra_body": {"google": {"thinking_config": {"thinking_level": "low"}}}}
    assert provider_extra_body("gemini-3.8-flash", "") is None


def test_reasoning_blocks_are_removed_from_answers():
    from src.services.llm_client import strip_reasoning

    assert strip_reasoning("<thought>plan the answer</thought>\nTheft is X [1].") == "Theft is X [1]."
    assert strip_reasoning("<thought>cut off by the token limit") == ""
    assert strip_reasoning("Plain answer [1].") == "Plain answer [1]."


@pytest.mark.asyncio
async def test_gemma_request_sends_thinking_config_and_cleans_the_answer():
    client = make_client(LLM_BASE_URL=GEMINI_OPENAI_URL, OPENAI_MODEL="gemma-4-26b-a4b-it")
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(
        return_value=fake_completion("<thought>reasoning</thought>It is theft [1].")
    )

    response = await client.generate_answer("What is theft?", RESULTS)

    kwargs = client.client.chat.completions.create.call_args.kwargs
    assert kwargs["extra_body"]["extra_body"]["google"]["thinking_config"]["thinking_level"] == "minimal"
    assert response.answer == "It is theft [1]."


@pytest.mark.asyncio
async def test_openai_request_has_no_extra_body():
    client = make_client(OPENAI_MODEL="gpt-4o-mini")
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=fake_completion("Answer [1]."))
    await client.generate_answer("q", RESULTS)
    assert "extra_body" not in client.client.chat.completions.create.call_args.kwargs


@pytest.mark.asyncio
async def test_reasoning_only_reply_is_an_error_not_an_empty_answer():
    client = make_client(LLM_BASE_URL=GEMINI_OPENAI_URL, OPENAI_MODEL="gemma-4-26b-a4b-it")
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=fake_completion("<thought>never finished"))
    with pytest.raises(RuntimeError, match="only reasoning"):
        await client.generate_answer("q", RESULTS)


def test_streamed_text_never_shows_reasoning_or_half_tags():
    from src.services.llm_client import visible_stream_text

    assert visible_stream_text("<thought>still thinking") == ""
    assert visible_stream_text("<thought>done</thought>The answer") == "The answer"
    # A trailing fragment that may become "<thought>" is held back...
    assert visible_stream_text("Answer <th") == "Answer "
    # ...and released once it turns out to be something else.
    assert visible_stream_text("Answer <three") == "Answer <three"


def test_citation_parsing_accepts_grouped_numbers():
    from src.services.llm_client import cited_indices

    assert cited_indices("A [1]. B [2][3]. C [4, 5].") == {1, 2, 3, 4, 5}
    assert cited_indices("No citations here.") == set()


def test_context_lists_titles_in_rank_order_without_scores():
    from src.services.llm_client import build_context

    ctx = build_context([
        SearchResult(id="a", text="Body A", score=0.91, metadata={"title": "7.5.1 Theft", "source": "legal-rag-bench"}),
        SearchResult(id="b", text="Body B", score=0.88, metadata={}),
    ])
    assert ctx == "[1] 7.5.1 Theft\nBody A\n\n[2]\nBody B"
    assert "0.91" not in ctx and "legal-rag-bench" not in ctx


@pytest.mark.asyncio
async def test_stream_answer_streams_visible_text_and_finishes(monkeypatch):
    client = make_client(LLM_BASE_URL=GEMINI_OPENAI_URL, OPENAI_MODEL="gemma-4-26b-a4b-it")

    def chunk(text=None, finish=None, usage=None):
        c = MagicMock()
        c.usage = usage
        if text is None and finish is None:
            c.choices = []
        else:
            c.choices = [MagicMock()]
            c.choices[0].delta.content = text
            c.choices[0].finish_reason = finish
        return c

    class FakeStream:
        def __init__(self, chunks):
            self.chunks = chunks
            self.closed = False

        def __aiter__(self):
            async def gen():
                for c in self.chunks:
                    yield c
            return gen()

        async def close(self):
            self.closed = True

    usage = MagicMock(prompt_tokens=12, completion_tokens=7)
    stream = FakeStream([chunk("<thought>hmm"), chunk("</thought>It is "), chunk("theft [1]."), chunk("", "stop"), chunk(usage=usage)])
    client.client = MagicMock()
    client.client.chat.completions.create = AsyncMock(return_value=stream)

    events = [e async for e in client.stream_answer("q", RESULTS)]

    kwargs = client.client.chat.completions.create.call_args.kwargs
    assert kwargs["stream"] is True
    assert kwargs["extra_body"]["extra_body"]["google"]["thinking_config"]["thinking_level"] == "minimal"
    deltas = [v for k, v in events if k == "delta"]
    assert "".join(deltas) == "It is theft [1]."
    done = events[-1][1]
    assert done.answer == "It is theft [1]."
    assert [c.index for c in done.citations] == [1]
    assert (done.prompt_tokens, done.completion_tokens) == (12, 7)
    assert stream.closed
