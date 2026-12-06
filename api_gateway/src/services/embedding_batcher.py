"""Dynamic micro-batching for query embeddings.

Embedding one question at a time wastes a GPU (and, less dramatically, the
CPU): a batch of 32 short questions costs about the same as one. Under load,
concurrent requests in a gateway worker therefore hand their question to this
batcher, which embeds them together:

* the first queued question starts a batch;
* the batch is sent when it reaches ``max_batch`` items or ``max_wait_ms``
  after the first item arrived, whichever comes first;
* while a batch is being embedded (in a worker thread), new questions keep
  queueing, so batches grow naturally as load rises -- no tuning needed
  beyond the two limits.

At low load a question waits at most ``max_wait_ms`` (default 2 ms) extra.
Disabled by default (EMBEDDING_BATCHING=off): on Lambda each instance serves
one request at a time, so there is nothing to batch.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Callable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

EmbedMany = Callable[[List[str]], Sequence[Sequence[float]]]


class EmbeddingBatcher:
    def __init__(self, embed_many: EmbedMany, max_batch: int = 32, max_wait_ms: float = 2.0):
        if max_batch < 1:
            raise ValueError("max_batch must be >= 1")
        self._embed_many = embed_many
        self.max_batch = max_batch
        self.max_wait = max_wait_ms / 1000.0
        self._queue: Optional[asyncio.Queue] = None
        self._worker: Optional[asyncio.Task] = None
        # Observability (also used by tests).
        self.batches = 0
        self.items = 0
        self.largest_batch = 0

    def _ensure_started(self) -> None:
        if self._worker is None or self._worker.done():
            self._queue = asyncio.Queue()
            self._worker = asyncio.get_running_loop().create_task(self._run(), name="embedding-batcher")

    async def embed(self, text: str) -> List[float]:
        self._ensure_started()
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        await self._queue.put((text, future))
        return await future

    async def _collect(self) -> List[Tuple[str, asyncio.Future]]:
        batch = [await self._queue.get()]
        deadline = asyncio.get_running_loop().time() + self.max_wait
        while len(batch) < self.max_batch:
            # Drain whatever is already queued without waiting.
            while len(batch) < self.max_batch and not self._queue.empty():
                batch.append(self._queue.get_nowait())
            if len(batch) >= self.max_batch:
                break
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            try:
                batch.append(await asyncio.wait_for(self._queue.get(), timeout=remaining))
            except asyncio.TimeoutError:
                break
        return batch

    async def _run(self) -> None:
        while True:
            batch = await self._collect()
            # Requests cancelled while queued (client disconnect) are skipped.
            live = [(text, fut) for text, fut in batch if not fut.done()]
            if not live:
                continue
            texts = [text for text, _ in live]
            try:
                vectors = await asyncio.to_thread(self._embed_many, texts)
                if len(vectors) != len(texts):
                    raise RuntimeError(f"embedder returned {len(vectors)} vectors for {len(texts)} texts")
            except Exception as e:  # deliver the failure to every waiter
                logger.error("Embedding batch of %d failed: %s", len(texts), e)
                for _, fut in live:
                    if not fut.done():
                        fut.set_exception(e)
                continue
            self.batches += 1
            self.items += len(texts)
            self.largest_batch = max(self.largest_batch, len(texts))
            for (_, fut), vector in zip(live, vectors):
                if not fut.done():
                    fut.set_result(list(map(float, vector)))

    async def close(self) -> None:
        if self._worker is not None:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass
            self._worker = None
