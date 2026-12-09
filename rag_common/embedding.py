"""Single embedding implementation for ingestion and query time.

Both the corpus (data_ingestion) and user questions (api_gateway) must be
embedded by the *same* model and runtime, otherwise cosine scores between
them are meaningless. This module is the one place that decides how.

It uses fastembed's ONNX build of snowflake/snowflake-arctic-embed-s (384
dims; chosen over all-MiniLM-L6-v2 by the offline benchmark in
eval/offline_eval.py) instead of PyTorch: ~100 MB RSS instead of several hundred MB, no
CUDA wheels, and a much faster Lambda cold start. Model files are baked into
the container images (see FASTEMBED_CACHE_PATH) so nothing is downloaded at
runtime.

EMBEDDING_DEVICE=cuda runs the same ONNX model on an NVIDIA GPU through
ONNX Runtime's CUDA execution provider (requires the fastembed-gpu /
onnxruntime-gpu packages, as installed by api_gateway/Dockerfile.gpu). The
vectors are the same model's, so a GPU gateway can query a CPU-built corpus.

Asymmetric models embed questions and passages differently: questions get
the model's query instruction (QUERY_PREFIXES), passages are embedded as
document_text() builds them. Use embed_queries()/embed_query() for questions
and embed() for passages.
"""

from __future__ import annotations

import os
import re
from typing import Iterable, List, Optional, Sequence

import numpy as np

DEFAULT_MODEL = "snowflake/snowflake-arctic-embed-s"
EMBEDDING_DIM = 384

_RETRIEVAL_INSTRUCTION = "Represent this sentence for searching relevant passages: "
# Query-side instruction per model (from each model card). Models not listed
# embed questions as plain text.
QUERY_PREFIXES = {
    "snowflake/snowflake-arctic-embed-s": _RETRIEVAL_INSTRUCTION,
    "snowflake/snowflake-arctic-embed-m": _RETRIEVAL_INSTRUCTION,
    "BAAI/bge-small-en-v1.5": _RETRIEVAL_INSTRUCTION,
    "BAAI/bge-base-en-v1.5": _RETRIEVAL_INSTRUCTION,
}

_FOOTNOTE_REF = re.compile(r"\[\^[^\]]*\]")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)


def clean_text(text: str) -> str:
    """Drop markdown heading marks and footnote references ("[^1]")."""
    text = _FOOTNOTE_REF.sub("", text)
    text = _HEADING.sub("", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def document_text(text: str, title: str = "") -> str:
    """The text embedded for one stored chunk: cleaned, with its section title.

    Only the first chunk of a passage contains the passage's heading, so later
    chunks lost it; prefixing every chunk with its title raised recall@1 from
    0.17 to 0.23 on legal-rag-bench (eval/offline_eval.py, units=title). The
    stored and displayed text stays the original chunk.
    """
    body = clean_text(text)
    if not title or body.startswith(title):
        return body
    return f"{title}\n{body}"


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
        self.query_prefix = QUERY_PREFIXES.get(self.model_name, "")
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
        """Embed passages (documents). Returns an (n, 384) float32 array of unit vectors."""
        if not texts:
            return np.zeros((0, EMBEDDING_DIM), dtype=np.float32)
        vectors = np.vstack(list(self._model.embed(list(texts), batch_size=batch_size)))
        if vectors.shape[1] != EMBEDDING_DIM:
            raise ValueError(f"{self.model_name} produced {vectors.shape[1]} dims, expected {EMBEDDING_DIM}")
        return _normalise(vectors)

    def embed_queries(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray:
        """Embed questions, with the model's query instruction."""
        return self.embed([self.query_prefix + t for t in texts], batch_size=batch_size)

    def embed_query(self, text: str) -> List[float]:
        if not text or not text.strip():
            raise ValueError("Cannot embed an empty text")
        return self.embed_queries([text])[0].tolist()


def iter_batches(items: Sequence, size: int) -> Iterable[Sequence]:
    for start in range(0, len(items), size):
        yield items[start:start + size]
