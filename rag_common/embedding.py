"""Single embedding implementation for ingestion and query time.

Both the corpus (data_ingestion) and user questions (api_gateway) must be
embedded by the *same* model and runtime, otherwise cosine scores between
them are meaningless. This module is the one place that decides how.

It uses fastembed's ONNX build of sentence-transformers/all-MiniLM-L6-v2
(384 dims) instead of PyTorch: ~100 MB RSS instead of several hundred MB, no
CUDA wheels, and a much faster Lambda cold start. Model files are baked into
the container images (see FASTEMBED_CACHE_PATH) so nothing is downloaded at
runtime.

EMBEDDING_DEVICE=cuda runs the same ONNX model on an NVIDIA GPU through
ONNX Runtime's CUDA execution provider (requires the fastembed-gpu /
onnxruntime-gpu packages, as installed by api_gateway/Dockerfile.gpu). The
vectors are the same model's, so a GPU gateway can query a CPU-built corpus.
"""

from __future__ import annotations

import os
from typing import Iterable, List, Optional, Sequence

import numpy as np

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384
# MiniLM truncates input beyond 256 word-pieces; chunking keeps texts below it.
MAX_TOKENS = 256


def _normalise(vectors: np.ndarray) -> np.ndarray:
    vectors = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return vectors / norms


CUDA_PROVIDER = "CUDAExecutionProvider"


def resolve_providers(device: str, available: Sequence[str]) -> Optional[List[str]]:
    """ONNX Runtime execution providers for EMBEDDING_DEVICE.

    "cpu" -> None (fastembed default). "cuda" -> CUDA first, CPU fallback for
    ops CUDA does not implement. Raises if CUDA was requested but the runtime
    cannot provide it: a benchmark must never silently run on the CPU.
    """
    device = (device or "cpu").lower()
    if device == "cpu":
        return None
    if device == "cuda":
        if CUDA_PROVIDER not in available:
            raise RuntimeError(
                "EMBEDDING_DEVICE=cuda but ONNX Runtime has no CUDAExecutionProvider "
                f"(available: {list(available)}). Use the GPU image (api_gateway/Dockerfile.gpu) "
                "and run the container with GPU access (NVIDIA Container Toolkit)."
            )
        return [CUDA_PROVIDER, "CPUExecutionProvider"]
    raise ValueError(f"Unknown EMBEDDING_DEVICE={device!r} (expected 'cpu' or 'cuda')")


class Embedder:
    """Thin wrapper around fastembed.TextEmbedding returning unit vectors."""

    def __init__(
        self,
        model_name: Optional[str] = None,
        cache_dir: Optional[str] = None,
        threads: Optional[int] = None,
        device: Optional[str] = None,
    ) -> None:
        from fastembed import TextEmbedding  # imported lazily: heavy
        import onnxruntime

        self.model_name = model_name or os.getenv("EMBEDDING_MODEL", DEFAULT_MODEL)
        cache_dir = cache_dir or os.getenv("FASTEMBED_CACHE_PATH")
        if threads is None and os.getenv("EMBEDDING_THREADS"):
            threads = int(os.environ["EMBEDDING_THREADS"])
        self.device = (device or os.getenv("EMBEDDING_DEVICE", "cpu")).lower()
        providers = resolve_providers(self.device, onnxruntime.get_available_providers())
        self._model = TextEmbedding(
            model_name=self.model_name, cache_dir=cache_dir, threads=threads, providers=providers
        )

    @property
    def dim(self) -> int:
        return EMBEDDING_DIM

    def embed(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray:
        """Embed many texts. Returns an (n, 384) float32 array of unit vectors."""
        if not texts:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        vectors = np.vstack(list(self._model.embed(list(texts), batch_size=batch_size)))
        if vectors.shape[1] != EMBEDDING_DIM:
            raise ValueError(f"{self.model_name} produced {vectors.shape[1]} dims, expected {EMBEDDING_DIM}")
        return _normalise(vectors)

    def embed_query(self, text: str) -> List[float]:
        if not text or not text.strip():
            raise ValueError("Cannot embed an empty text")
        return self.embed([text])[0].tolist()


def iter_batches(items: Sequence, size: int) -> Iterable[Sequence]:
    for start in range(0, len(items), size):
        yield items[start:start + size]
