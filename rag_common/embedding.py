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


LOCAL_MODEL_CONFIG = "rag_model.json"
LOCAL_PREFIX = "local:"
DEFAULT_LOCAL_MODELS_DIR = "/opt/local-models"


def resolve_local_model(model_name: str) -> str:
    """"local:<name>" -> <LOCAL_MODELS_DIR>/<name>; anything else unchanged.

    The same EMBEDDING_MODEL value then names one model everywhere: the
    gateway image (models baked into /opt/local-models), the ingestion run
    (models downloaded next to the data) and the answer-cache key.
    """
    if model_name.startswith(LOCAL_PREFIX):
        root = os.getenv("LOCAL_MODELS_DIR", DEFAULT_LOCAL_MODELS_DIR)
        return os.path.join(root, model_name[len(LOCAL_PREFIX):])
    return model_name


def is_local_model(model_name: str) -> bool:
    """A directory holding an exported ONNX model (e.g. a fine-tuned one, see
    eval/finetune.py), directly or as "local:<name>", rather than a fastembed
    model name. A "local:" name whose files are missing is an error, not a
    silent fallback to another model."""
    path = resolve_local_model(model_name)
    if os.path.isfile(os.path.join(path, "model.onnx")):
        return True
    if model_name.startswith(LOCAL_PREFIX):
        raise FileNotFoundError(f"{model_name}: no model.onnx in {path} (set LOCAL_MODELS_DIR?)")
    return False


class LocalOnnxModel:
    """An ONNX sentence encoder from a local directory, with the same
    interface as fastembed.TextEmbedding.embed (fastembed 0.4 cannot load
    custom models).

    The directory holds model.onnx (inputs input_ids / attention_mask
    [/ token_type_ids], output last_hidden_state), tokenizer.json and
    rag_model.json: {"query_prefix": "...", "pooling": "cls" | "mean",
    "max_length": 512}.
    """

    def __init__(self, path: str, threads: Optional[int] = None,
                 providers: Optional[List[str]] = None) -> None:
        import json

        import onnxruntime
        from tokenizers import Tokenizer

        with open(os.path.join(path, LOCAL_MODEL_CONFIG)) as f:
            self.config = json.load(f)
        self.pooling = self.config.get("pooling", "cls")
        self.tokenizer = Tokenizer.from_file(os.path.join(path, "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=int(self.config.get("max_length", 512)))
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("[PAD]") or 0, pad_token="[PAD]")
        options = onnxruntime.SessionOptions()
        if threads:
            options.intra_op_num_threads = threads
        self.session = onnxruntime.InferenceSession(
            os.path.join(path, "model.onnx"), options, providers=providers or ["CPUExecutionProvider"]
        )
        self.input_names = {i.name for i in self.session.get_inputs()}

    def embed(self, texts: Sequence[str], batch_size: int = 32) -> Iterable[np.ndarray]:
        for batch in iter_batches(list(texts), batch_size):
            encoded = self.tokenizer.encode_batch(list(batch))
            ids = np.array([e.ids for e in encoded], dtype=np.int64)
            mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
            feeds = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.input_names:
                feeds["token_type_ids"] = np.zeros_like(ids)
            hidden = self.session.run(None, feeds)[0]  # (batch, tokens, dim)
            if self.pooling == "mean":
                m = mask[..., None].astype(np.float32)
                pooled = (hidden * m).sum(axis=1) / np.maximum(m.sum(axis=1), 1e-9)
            else:
                pooled = hidden[:, 0]
            yield from _normalise(pooled)


class Embedder:
    """Thin wrapper around fastembed.TextEmbedding (or LocalOnnxModel for a
    model directory) returning unit vectors."""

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
        if is_local_model(self.model_name):
            self._model = LocalOnnxModel(resolve_local_model(self.model_name), threads=threads, providers=providers)
            self.query_prefix = self._model.config.get("query_prefix", "")
        else:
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
