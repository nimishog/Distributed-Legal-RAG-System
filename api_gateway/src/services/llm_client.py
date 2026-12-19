import re
import time
import logging
from typing import AsyncIterator, List, Optional, Tuple, Union
from dataclasses import dataclass

from openai import AsyncOpenAI, APIConnectionError, APITimeoutError, InternalServerError
import asyncio

from ..config import get_settings
from .embedding_batcher import EmbeddingBatcher
from .usage_limits import record_usage
from ..schemas.models import ChatTurn, Citation, SearchResult
from ..utils.retry import CircuitState, async_retry_with_backoff, get_circuit_breaker

logger = logging.getLogger(__name__)


@dataclass
class LLMResponse:
    answer: str
    citations: List[Citation]
    prompt_tokens: int
    completion_tokens: int
    latency_ms: float
    # False: the passages did not answer the question, so the model answered
    # from general knowledge (see GENERAL_MARKER); the UI flags such answers.
    grounded: bool = True
    # True: the model stopped at the output-token limit (OPENAI_MAX_TOKENS),
    # so the answer ends mid-way; the UI says so.
    truncated: bool = False


INSUFFICIENT_CONTEXT = "Insufficient context to answer this question."

# The model starts its reply with this line when the passages do not answer
# the question, and then answers from general knowledge without citations.
# The gateway removes it and returns grounded=false, so the UI can say the
# answer is not from the Charge Book instead of refusing to answer.
GENERAL_MARKER = "[GENERAL]"

# Part of the answer-cache key: bump it whenever the prompt or the context
# format changes, so answers produced by an older prompt are not served.
PROMPT_VERSION = "4"

# The passages are listed in rank order, each with its section title and no
# score: similarity scores are not confidences, and showing them invites the
# model to over- or under-trust a passage for the wrong reason.
#
# Follow-ups may ask for explanations or examples (see CONVERSATION_BLOCK):
# under the strict rules alone, "give an example" was refused, because the
# Charge Book states the law but contains no worked examples. The permission
# is given only in follow-ups: added to these general rules it made the model
# refuse first questions it answered before (benchmark Q4: 3/3 answered ->
# 3/3 refused), so a first question's prompt is unchanged.
RAG_PROMPT_TEMPLATE = """Answer the question using ONLY the numbered passages below. Do not use outside knowledge.

Rules:
- Support every legal statement with the number of the passage it comes from, in square brackets, e.g. [2]. Cite several passages as [1][3]. Only cite numbers that appear below.
- If the question describes a set of facts, identify the relevant offence, defence or jury direction and its elements from the passages, then apply each element to the facts.
- If the passages do not answer the question (it is about another topic, jurisdiction or area of law, or not about law at all), write "{general}" alone on the first line, then answer briefly and helpfully from general knowledge, with no passage citations. Never reply only that the passages lack the information: always give the best answer you can.
- Be concise: short paragraphs or a list.

{conversation}Passages:
{context}

Question: {question}

Answer:"""

# Inserted only for follow-ups, so a first question's prompt is unchanged.
CONVERSATION_BLOCK = """Conversation so far. Use it only to understand what the question refers to. Earlier answers are not sources, and their citation numbers do not apply to the passages below:
{history}

If the question asks you to explain, simplify or give an example of something from the conversation, do so: an example may use invented facts, labelled "Hypothetical example", but every legal rule in it must come from the passages below and be cited.

"""

# How much of the conversation is used: enough for follow-ups, small enough
# to keep prompts (and the free-tier token budget) modest.
MAX_HISTORY_TURNS = 4
HISTORY_ANSWER_CHARS = 1200


def history_text(history: Optional[List[ChatTurn]]) -> str:
    """The recent conversation as plain "User:/Assistant:" lines.

    Citation markers are removed from earlier answers: they pointed at that
    turn's passages, and would be confused with this turn's numbering.
    """
    lines = []
    for turn in (history or [])[-MAX_HISTORY_TURNS:]:
        answer = re.sub(r"[ \t]+", " ", _CITATION_GROUP.sub("", turn.answer)).strip()
        if len(answer) > HISTORY_ANSWER_CHARS:
            answer = answer[:HISTORY_ANSWER_CHARS].rsplit(" ", 1)[0] + " …"
        lines.append(f"User: {turn.question.strip()}\nAssistant: {answer}")
    return "\n\n".join(lines)


def build_prompt(question: str, results: List[SearchResult], history: Optional[List[ChatTurn]] = None) -> str:
    conversation = CONVERSATION_BLOCK.format(history=history_text(history)) if history else ""
    return RAG_PROMPT_TEMPLATE.format(
        conversation=conversation,
        context=build_context(results),
        question=question,
        general=GENERAL_MARKER,
    )


# Follow-ups are rewritten into a standalone question before searching:
# "what about the second element?" retrieves nothing useful on its own.
CONDENSE_TEMPLATE = """Rewrite the follow-up question so it can be understood without the conversation. Keep the user's meaning, and add what it refers to: the offence, defence, jury direction, element or facts being discussed. If it is already self-contained, return it unchanged. Reply with the rewritten question only.

Conversation:
{history}

Follow-up question: {question}

Standalone question:"""

CONDENSE_TIMEOUT_SECONDS = 8.0
CONDENSE_MAX_TOKENS = 120


# Query expansion (HyDE). The benchmark's questions are long fact patterns
# whose embeddings mix the legal issue with names and distractor facts. The
# model writes the Charge Book passage that would answer the question, and the
# search embeds question + passage. On legal-rag-bench this lifted recall@5
# from 0.42 to 0.63 (docs/RETRIEVAL_EXPERIMENTS.md); the same prompt is in
# eval/rewrite_queries.py, so offline results describe what ships.
HYDE_TEMPLATE = """You are an expert on the Victorian (Australia) Criminal Charge Book, a guide for judges on criminal offences, defences, evidence and jury directions.

Question:
\"\"\"{question}\"\"\"

Write the passage of the Charge Book (60-120 words) that would answer this question, in its neutral, explanatory style: state the governing rule, its elements or conditions, and how it applies. Do not mention the people in the question. Reply with only the passage."""
HYDE_TIMEOUT_SECONDS = 8.0
HYDE_MAX_TOKENS = 300


def clean_hyde(text: str) -> str:
    """The hypothetical passage, without reasoning, quotes or a label."""
    text = re.sub(r"^passage\s*:\s*", "", strip_reasoning(text or "").strip(), flags=re.IGNORECASE)
    return text.strip().strip('"“”').strip()


def fallback_search_query(history: List[ChatTurn], question: str) -> str:
    """Used when the rewrite is unavailable: the previous question gives the
    embedding the topic, the follow-up says what is being asked about it."""
    return f"{history[-1].question.strip()}\n{question.strip()}"


def clean_condensed(text: str) -> str:
    """First line of a rewritten question, without labels or quotes."""
    text = strip_reasoning(text or "").strip()
    text = text.splitlines()[0].strip() if text else ""
    text = re.sub(r"^(standalone question|question)\s*:\s*", "", text, flags=re.IGNORECASE)
    return text.strip().strip('"“”').strip()


def build_context(results: List[SearchResult]) -> str:
    """Number the passages [1]..[n] in rank order, each under its section title.

    The title (e.g. "7.5.1 Theft") tells the model which offence or direction a
    passage belongs to; the dataset name ("legal-rag-bench") told it nothing.
    """
    if not results:
        return "(no passages found)"
    parts = []
    for i, result in enumerate(results, 1):
        meta = result.metadata or {}
        label = meta.get("title") or meta.get("section") or ""
        if meta.get("page") not in (None, "", "N/A"):
            label = f"{label} (p. {meta['page']})".strip()
        header = f"[{i}] {label}".rstrip()
        parts.append(f"{header}\n{result.text}")
    return "\n\n".join(parts)


_CITATION_GROUP = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


def cited_indices(answer: str) -> set:
    """Passage numbers cited in an answer: [2], [1][3] and [1, 3] all count."""
    found = set()
    for group in _CITATION_GROUP.findall(answer):
        found.update(int(n) for n in re.split(r"\s*,\s*", group))
    return found


SYSTEM_PROMPT = "You are a legal research assistant."


def build_messages(model: str, prompt: str) -> List[dict]:
    """Chat messages for one RAG answer.

    Gemma models have not accepted a separate system message on the Gemini
    API, so for them the system line is folded into the user turn. The RAG
    prompt already carries the real instructions; nothing is lost.
    """
    if model.lower().startswith("gemma"):
        return [{"role": "user", "content": f"{SYSTEM_PROMPT}\n\n{prompt}"}]
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
    ]


def provider_extra_body(model: str, base_url: str) -> Optional[dict]:
    """Provider-specific request fields, or None.

    Gemma 4 on the Gemini API thinks by default and returns its reasoning in
    the answer text as a <thought> block, which also used up the whole token
    budget before the answer started (tested 2026-12-10). thinking_level
    "minimal" turns that off; thinking_budget and reasoning_effort are
    rejected for Gemma ("not supported for this model"). Gemini models get
    "low" (see below).
    """
    if "generativelanguage.googleapis.com" not in (base_url or ""):
        return None
    name = model.lower()
    if name.startswith("gemma"):
        return {"extra_body": {"google": {"thinking_config": {"thinking_level": "minimal"}}}}
    if name.startswith("gemini"):
        # Gemini 3.x Flash thinks by default (~4 s and ~600 hidden tokens for a
        # one-line answer) and rejects "minimal"; "low" answered in ~1.6 s
        # (tested 2026-12-19 on gemini-3.8-flash).
        return {"extra_body": {"google": {"thinking_config": {"thinking_level": "low"}}}}
    return None


_THOUGHT_BLOCK = re.compile(r"<thought>.*?(</thought>|$)", re.DOTALL | re.IGNORECASE)


_THOUGHT_OPEN = "<thought>"


def split_general_marker(answer: str) -> Tuple[str, bool]:
    """(answer without the marker, whether the marker was there)."""
    text = (answer or "").lstrip()
    if text.upper().startswith(GENERAL_MARKER):
        return text[len(GENERAL_MARKER):].lstrip(" :\n"), True
    return answer, False


def is_grounded(answer: str, marked_general: bool, citations: list) -> bool:
    """An answer counts as grounded only if the model did not mark it general,
    did not refuse, and cites at least one passage: an uncited answer is not
    backed by the Charge Book, whatever it says."""
    if marked_general or answer.strip() == INSUFFICIENT_CONTEXT:
        return False
    return bool(citations)


def visible_answer_text(raw: str) -> str:
    """visible_stream_text without a leading GENERAL_MARKER: while the first
    characters could still be the marker, nothing is shown."""
    text = visible_stream_text(raw)
    head = text.lstrip()
    if head and GENERAL_MARKER.startswith(head.upper()):
        return ""
    stripped, marked = split_general_marker(text)
    return stripped if marked else text


def visible_stream_text(raw: str) -> str:
    """The part of a partially streamed answer that is safe to show.

    Reasoning blocks are removed (an open one hides everything after it until
    it closes), and a trailing fragment that could be the start of a
    "<thought>" tag is held back until the next chunk shows what it is. The
    result only ever grows as more text arrives.
    """
    text = _THOUGHT_BLOCK.sub("", raw).lstrip()
    tail = text[-(len(_THOUGHT_OPEN) - 1):].lower()
    for k in range(len(tail), 0, -1):
        if _THOUGHT_OPEN.startswith(tail[-k:]):
            return text[:-k]
    return text


def strip_reasoning(text: str) -> str:
    """Remove model reasoning (<thought>...</thought>) from an answer.

    A safety net in case a provider returns thinking inline anyway; an
    unterminated block (cut off by the token limit) is removed to the end.
    """
    return _THOUGHT_BLOCK.sub("", text).strip()


_llm_circuit_breaker = get_circuit_breaker("llm", "generate")

_LLM_RETRY = dict(
    # One retry: the request holds a concurrency slot while it waits.
    max_retries=1,
    base_delay=0.5,
    max_delay=2.0,
    exponential_base=2.0,
    jitter=True,
    retryable_exceptions=(
        APIConnectionError,
        APITimeoutError,
        InternalServerError,
        ConnectionError,
        TimeoutError,
    ),
    circuit_breaker=_llm_circuit_breaker,
    component="llm",
    operation="generate",
)

MOCK_ANSWER = "Mock answer based on retrieved legal context [1]."
MOCK_GENERAL_ANSWER = "Mock general answer: no retrieved passage covers this question."

# What stream_answer yields: ("delta", text) while the answer streams, then
# exactly one ("done", LLMResponse).
StreamEvent = Tuple[str, Union[str, "LLMResponse"]]


class LLMClient:
    def __init__(self):
        self.settings = get_settings()
        self.client: Optional[AsyncOpenAI] = None
        self._embedding_model = None
        self.llm_mode = (self.settings.llm_mode or "openai").lower()
        self.llm_ready = False
        self._batcher: Optional[EmbeddingBatcher] = None

    def _resolve_api_key(self) -> str:
        key = self.settings.openai_api_key or ""
        if key or not self.settings.openai_api_key_ssm_param:
            return key
        # Serverless: the key lives in SSM Parameter Store (SecureString) and
        # is fetched once per cold start, never baked into the image or env.
        try:
            import boto3

            ssm = boto3.client("ssm", region_name=self.settings.aws_region)
            resp = ssm.get_parameter(Name=self.settings.openai_api_key_ssm_param, WithDecryption=True)
            return resp["Parameter"]["Value"].strip()
        except Exception as e:
            logger.error(f"Could not read the LLM API key from SSM: {e}")
            return ""

    async def initialize(self):
        self.llm_mode = (self.settings.llm_mode or "openai").lower()

        if self.llm_mode == "mock":
            self.client = None
            self.llm_ready = True
            logger.info("LLM client initialized in MOCK mode")
        else:
            key = self._resolve_api_key()
            placeholder = (not key) or key.startswith("sk-your-") or "your-openai" in key
            if placeholder:
                logger.warning("OPENAI_API_KEY (the LLM provider's key) missing or placeholder; LLM client will not work")
                self.client = None
                self.llm_ready = False
            else:
                self.client = AsyncOpenAI(
                    api_key=key,
                    # None = OpenAI; otherwise any OpenAI-compatible endpoint
                    # (e.g. the Gemini API's, for Gemma 4).
                    base_url=self.settings.llm_base_url or None,
                    timeout=self.settings.openai_timeout,
                    # Retries are handled by async_retry_with_backoff below;
                    # stacking SDK retries on top multiplies worst-case latency.
                    max_retries=0,
                )
                self.llm_ready = True

        # Eagerly load the embedding model so /health reports ready and the
        # first query does not pay the model-load latency. The Docker image
        # preloads the weights into the HF cache, so this is a cache hit.
        self._load_embedding_model()
        logger.info("LLM client initialized")

    def _load_embedding_model(self):
        if self._embedding_model is None:
            # ONNX embedding model shared with the ingestion pipeline, so query and
            # corpus vectors come from the identical model and runtime.
            from rag_common.embedding import Embedder

            logger.info(
                f"Loading embedding model: {self.settings.embedding_model} "
                f"(device={self.settings.embedding_device})"
            )
            self._embedding_model = Embedder(
                model_name=self.settings.embedding_model,
                device=self.settings.embedding_device,
            )
        # Embedding model loaded => health can report ready (independent of LLM mode).
        if self._embedding_model is not None:
            if self.llm_mode == "mock":
                self.llm_ready = True
        return self._embedding_model

    def embed_query(self, text: str) -> List[float]:
        if not text or not text.strip():
            raise ValueError("Cannot embed an empty question")
        return self._load_embedding_model().embed_query(text)

    def _embed_many(self, texts):
        # Questions, so the model's query instruction applies (as in embed_query).
        return self._load_embedding_model().embed_queries(texts)

    @property
    def batching_enabled(self) -> bool:
        return self.settings.embedding_batching.lower() == "on"

    async def embed_query_async(self, text: str):
        """Embed one question; micro-batched with concurrent ones when enabled."""
        if not text or not text.strip():
            raise ValueError("Cannot embed an empty question")
        if not self.batching_enabled:
            return await asyncio.to_thread(self.embed_query, text)
        if self._batcher is None:
            self._batcher = EmbeddingBatcher(
                self._embed_many,
                max_batch=self.settings.embedding_max_batch,
                max_wait_ms=self.settings.embedding_max_wait_ms,
            )
        return await self._batcher.embed(text)

    @property
    def embedding_device(self) -> str:
        model = self._embedding_model
        return getattr(model, "device", self.settings.embedding_device) if model is not None else "not loaded"

    def _extract_citations(self, results: List[SearchResult], answer: str) -> List[Citation]:
        citations = []
        cited = cited_indices(answer)
        for i, result in enumerate(results):
            if i + 1 in cited:
                citations.append(
                    Citation(
                        index=i + 1,
                        source_id=result.id,
                        text=result.text[:500] + ("..." if len(result.text) > 500 else ""),
                        score=result.score,
                        metadata=result.metadata,
                    )
                )
        return citations

    def _mock_response(self, search_results: List[SearchResult]) -> "LLMResponse":
        # Deterministic answer for load testing; no LLM call.
        if search_results:
            answer = MOCK_ANSWER
            citations = self._extract_citations(search_results, answer)
        else:
            answer = MOCK_GENERAL_ANSWER
            citations = []
        return LLMResponse(answer=answer, citations=citations, prompt_tokens=0, completion_tokens=0, latency_ms=0.0,
                           grounded=bool(citations))

    async def expand_query(self, query: str) -> Tuple[str, str]:
        """The search text: query + a hypothetical answering passage (HyDE).

        Returns (text, how), how being "hyde", "off" (QUERY_EXPANSION=none or
        mock mode) or "fallback" (circuit open, timeout, empty reply). A failed
        expansion never fails the question: the plain query is searched.
        """
        if self.settings.query_expansion != "hyde" or self.llm_mode == "mock" or not self.client:
            return query, "off"
        if _llm_circuit_breaker.get_state() == CircuitState.OPEN:
            return query, "fallback"

        model = self.settings.openai_model
        request = dict(
            model=model,
            messages=build_messages(model, HYDE_TEMPLATE.format(question=query.strip())),
            max_tokens=HYDE_MAX_TOKENS,
            temperature=0.0,
            # Short timeout and no retry, as for condense_question.
            timeout=HYDE_TIMEOUT_SECONDS,
        )
        extra_body = provider_extra_body(model, self.settings.llm_base_url)
        if extra_body:
            request["extra_body"] = extra_body
        try:
            response = await self.client.chat.completions.create(**request)
            record_usage(getattr(response, "usage", None))
            passage = clean_hyde(response.choices[0].message.content or "")
        except Exception as e:
            logger.warning(f"Query expansion failed ({model}), searching the plain query: {e}")
            return query, "fallback"
        if not passage:
            return query, "fallback"
        return f"{query.strip()}\n{passage[:2000]}", "hyde"

    async def condense_question(self, history: Optional[List[ChatTurn]], question: str) -> Tuple[str, str]:
        """The question to search with, and how it was obtained.

        No history: the question itself ("none"). Otherwise the model rewrites
        the follow-up as a standalone question ("rewritten"). If that is not
        possible (mock mode, provider overloaded, circuit open, odd reply), the
        previous question plus the follow-up is used ("fallback"): a follow-up
        never fails just because the rewrite did.
        """
        if not history:
            return question, "none"
        fallback = fallback_search_query(history, question)
        if self.llm_mode == "mock" or not self.client:
            return fallback, "fallback"
        if _llm_circuit_breaker.get_state() == CircuitState.OPEN:
            return fallback, "fallback"

        model = self.settings.openai_model
        prompt = CONDENSE_TEMPLATE.format(history=history_text(history), question=question.strip())
        request = dict(
            model=model,
            messages=build_messages(model, prompt),
            max_tokens=CONDENSE_MAX_TOKENS,
            temperature=0.0,
            # Short timeout and no retry: on failure the fallback is used
            # instead, so the answer is not delayed by a slow rewrite.
            timeout=CONDENSE_TIMEOUT_SECONDS,
        )
        extra_body = provider_extra_body(model, self.settings.llm_base_url)
        if extra_body:
            request["extra_body"] = extra_body
        try:
            response = await self.client.chat.completions.create(**request)
            record_usage(getattr(response, "usage", None))
            rewritten = clean_condensed(response.choices[0].message.content or "")
        except Exception as e:
            logger.warning(f"Follow-up rewrite failed ({model}), using fallback query: {e}")
            return fallback, "fallback"
        if not rewritten or len(rewritten) > 1000:
            return fallback, "fallback"
        return rewritten, "rewritten"

    def _request(
        self,
        question: str,
        search_results: List[SearchResult],
        stream: bool = False,
        history: Optional[List[ChatTurn]] = None,
    ) -> dict:
        model = self.settings.openai_model
        request = dict(
            model=model,
            messages=build_messages(model, build_prompt(question, search_results, history)),
            max_tokens=self.settings.openai_max_tokens,
            temperature=self.settings.openai_temperature,
        )
        extra_body = provider_extra_body(model, self.settings.llm_base_url)
        if extra_body:
            request["extra_body"] = extra_body
        if stream:
            request["stream"] = True
            request["stream_options"] = {"include_usage": True}
        return request

    @async_retry_with_backoff(**_LLM_RETRY)
    async def _open_stream(self, request: dict):
        # Only opening the stream is retried: once text has been sent to the
        # client, a retry would repeat it.
        try:
            return await self.client.chat.completions.create(**request)
        except Exception as e:
            logger.error(f"LLM API error ({request['model']}): {e}")
            raise

    async def stream_answer(
        self,
        question: str,
        search_results: List[SearchResult],
        history: Optional[List[ChatTurn]] = None,
    ) -> AsyncIterator[StreamEvent]:
        """Stream an answer: ("delta", text) chunks, then ("done", LLMResponse).

        The deltas concatenate to the final answer (up to surrounding
        whitespace); reasoning text is never streamed.
        """
        if self.llm_mode == "mock":
            response = self._mock_response(search_results)
            # Word by word, so the streaming UI can be exercised without a key.
            words = response.answer.split(" ")
            for i, word in enumerate(words):
                yield ("delta", word if i == 0 else " " + word)
                await asyncio.sleep(0.04)
            yield ("done", response)
            return

        if not self.client:
            raise RuntimeError("LLM client not initialized. Check OPENAI_API_KEY (and LLM_BASE_URL for non-OpenAI providers).")

        request = self._request(question, search_results, stream=True, history=history)
        start_time = time.perf_counter()
        stream = await self._open_stream(request)
        raw, shown, finish_reason = "", "", None
        stream_usage = None
        prompt_tokens = completion_tokens = 0
        try:
            async for chunk in stream:
                if getattr(chunk, "usage", None):
                    prompt_tokens = chunk.usage.prompt_tokens or 0
                    completion_tokens = chunk.usage.completion_tokens or 0
                    stream_usage = chunk.usage
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish_reason = choice.finish_reason or finish_reason
                raw += choice.delta.content or ""
                visible = visible_answer_text(raw)
                if len(visible) > len(shown) and visible.startswith(shown):
                    yield ("delta", visible[len(shown):])
                    shown = visible
        finally:
            # Also when the client disconnects mid-stream: those tokens are billed.
            record_usage(stream_usage)
            close = getattr(stream, "close", None)
            if close is not None:
                try:
                    await close()
                except Exception:  # already closed or broken: nothing to release
                    pass

        answer = strip_reasoning(raw)
        if raw and not answer:
            raise RuntimeError(
                f"{request['model']} returned only reasoning text (finish_reason={finish_reason}); "
                "raise OPENAI_MAX_TOKENS or disable thinking"
            )
        answer, marked = split_general_marker(answer)
        citations = [] if marked else self._extract_citations(search_results, answer)
        yield (
            "done",
            LLMResponse(
                answer=answer,
                citations=citations,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                latency_ms=(time.perf_counter() - start_time) * 1000,
                grounded=is_grounded(answer, marked, citations),
                truncated=finish_reason == "length",
            ),
        )

    @async_retry_with_backoff(**_LLM_RETRY)
    async def generate_answer(
        self,
        question: str,
        search_results: List[SearchResult],
        history: Optional[List[ChatTurn]] = None,
    ) -> LLMResponse:
        if self.llm_mode == "mock":
            return self._mock_response(search_results)

        if not self.client:
            raise RuntimeError("LLM client not initialized. Check OPENAI_API_KEY (and LLM_BASE_URL for non-OpenAI providers).")

        request = self._request(question, search_results, history=history)
        model = request["model"]
        start_time = time.perf_counter()

        try:
            response = await self.client.chat.completions.create(**request)
            record_usage(getattr(response, "usage", None))
        except Exception as e:
            logger.error(f"LLM API error ({model}): {e}")
            raise

        latency_ms = (time.perf_counter() - start_time) * 1000

        raw = response.choices[0].message.content or ""
        answer = strip_reasoning(raw)
        if raw and not answer:
            # Only reasoning came back (it hit the token limit before the
            # answer): report a failure rather than an empty answer.
            raise RuntimeError(
                f"{model} returned only reasoning text (finish_reason="
                f"{response.choices[0].finish_reason}); raise OPENAI_MAX_TOKENS or disable thinking"
            )
        prompt_tokens = response.usage.prompt_tokens if response.usage else 0
        completion_tokens = response.usage.completion_tokens if response.usage else 0

        answer, marked = split_general_marker(answer)
        citations = [] if marked else self._extract_citations(search_results, answer)

        return LLMResponse(
            answer=answer,
            citations=citations,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            grounded=is_grounded(answer, marked, citations),
            truncated=response.choices[0].finish_reason == "length",
        )

    async def close(self):
        if self._batcher is not None:
            await self._batcher.close()
        if self.client:
            await self.client.close()