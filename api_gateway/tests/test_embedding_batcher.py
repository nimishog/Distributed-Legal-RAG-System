import asyncio
import threading
import time

import pytest

from rag_common.embedding import CUDA_PROVIDER, resolve_providers
from src.services.embedding_batcher import EmbeddingBatcher


class RecordingEmbedder:
    """Fake batch embedder: vector = [len(text)], records batch sizes."""

    def __init__(self, delay: float = 0.0, fail: bool = False):
        self.delay = delay
        self.fail = fail
        self.batches = []
        self.threads = set()

    def __call__(self, texts):
        self.threads.add(threading.get_ident())
        self.batches.append(list(texts))
        if self.delay:
            time.sleep(self.delay)
        if self.fail:
            raise RuntimeError("model exploded")
        return [[float(len(t))] for t in texts]


@pytest.mark.asyncio
async def test_single_request_is_embedded_after_max_wait():
    fake = RecordingEmbedder()
    batcher = EmbeddingBatcher(fake, max_batch=32, max_wait_ms=5)
    try:
        assert await batcher.embed("abc") == [3.0]
        assert fake.batches == [["abc"]]
    finally:
        await batcher.close()


@pytest.mark.asyncio
async def test_concurrent_requests_share_batches_and_get_their_own_vectors():
    fake = RecordingEmbedder(delay=0.02)
    batcher = EmbeddingBatcher(fake, max_batch=8, max_wait_ms=10)
    texts = ["x" * n for n in range(1, 21)]  # 20 distinct lengths
    try:
        vectors = await asyncio.gather(*(batcher.embed(t) for t in texts))
        assert vectors == [[float(len(t))] for t in texts]  # results mapped to the right caller
        assert len(fake.batches) < len(texts)                  # actually batched
        assert max(len(b) for b in fake.batches) <= 8          # max_batch respected
        assert sum(len(b) for b in fake.batches) == 20
        assert batcher.items == 20 and batcher.largest_batch <= 8
        assert threading.get_ident() not in fake.threads       # model runs off the event loop
    finally:
        await batcher.close()


@pytest.mark.asyncio
async def test_max_batch_flushes_without_waiting_for_timeout():
    fake = RecordingEmbedder()
    batcher = EmbeddingBatcher(fake, max_batch=4, max_wait_ms=5000)
    try:
        start = time.perf_counter()
        await asyncio.gather(*(batcher.embed(str(i)) for i in range(4)))
        assert time.perf_counter() - start < 1.0
        assert [len(b) for b in fake.batches] == [4]
    finally:
        await batcher.close()


@pytest.mark.asyncio
async def test_failure_reaches_every_waiter_and_batcher_recovers():
    fake = RecordingEmbedder(fail=True)
    batcher = EmbeddingBatcher(fake, max_batch=8, max_wait_ms=5)
    try:
        results = await asyncio.gather(*(batcher.embed(t) for t in ["a", "b", "c"]), return_exceptions=True)
        assert all(isinstance(r, RuntimeError) for r in results)
        fake.fail = False
        assert await batcher.embed("ok") == [2.0]
    finally:
        await batcher.close()


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_break_the_batch():
    fake = RecordingEmbedder(delay=0.05)
    batcher = EmbeddingBatcher(fake, max_batch=8, max_wait_ms=20)
    try:
        doomed = asyncio.ensure_future(batcher.embed("doomed"))
        survivor = asyncio.ensure_future(batcher.embed("ok!"))
        await asyncio.sleep(0)
        doomed.cancel()
        assert await survivor == [3.0]
    finally:
        await batcher.close()


def test_invalid_max_batch():
    with pytest.raises(ValueError):
        EmbeddingBatcher(lambda t: t, max_batch=0)


def test_resolve_providers():
    assert resolve_providers("cpu", ["CPUExecutionProvider"]) is None
    assert resolve_providers("cuda", [CUDA_PROVIDER, "CPUExecutionProvider"]) == [CUDA_PROVIDER, "CPUExecutionProvider"]
    with pytest.raises(RuntimeError, match="CUDAExecutionProvider"):
        resolve_providers("cuda", ["CPUExecutionProvider"])  # never silently fall back to CPU
    with pytest.raises(ValueError):
        resolve_providers("tpu", ["CPUExecutionProvider"])


@pytest.mark.asyncio
async def test_llm_client_uses_batcher_only_when_enabled(monkeypatch):
    from src.config import get_settings
    from src.services.llm_client import LLMClient

    fake_model = type("E", (), {
        "embed_query": lambda self, t: [1.0],
        "embed_queries": lambda self, texts: [[2.0] for _ in texts],
        "device": "cpu",
    })()
    # The autouse fixture stubs _load_embedding_model; install our fake there.
    monkeypatch.setattr(LLMClient, "_load_embedding_model", lambda self: fake_model)
    client = LLMClient()
    client._embedding_model = fake_model
    monkeypatch.setattr(get_settings(), "embedding_batching", "off")
    assert await client.embed_query_async("q") == [1.0]
    monkeypatch.setattr(get_settings(), "embedding_batching", "on")
    try:
        assert await client.embed_query_async("q") == [2.0]
    finally:
        await client.close()


def test_batched_gateway_path_embeds_questions_with_the_query_instruction(monkeypatch):
    # LLMClient._embed_many feeds the micro-batcher with *questions*, so it
    # must use embed_queries (query instruction), not embed (documents).
    from unittest.mock import MagicMock

    from src.services.llm_client import LLMClient

    model = MagicMock()
    model.embed_queries.return_value = [[0.0] * 384]
    monkeypatch.setattr(LLMClient, "_load_embedding_model", lambda self: model)
    LLMClient()._embed_many(["what is theft"])
    model.embed_queries.assert_called_once_with(["what is theft"])
    model.embed.assert_not_called()
