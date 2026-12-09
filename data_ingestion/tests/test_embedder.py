import json
from unittest.mock import patch

import numpy as np

from src import embedder


class _FakeEmbedder:
    """Stands in for rag_common.embedding.Embedder so tests need no model download."""

    model_name = "fake"
    dim = 384

    def __init__(self, *args, **kwargs):
        pass

    def embed(self, texts, batch_size=32):
        return np.ones((len(texts), 384), dtype=np.float32) / np.sqrt(384)


def _write_chunks(tmp_path, monkeypatch, chunks):
    (tmp_path / "chunks.json").write_text(json.dumps(chunks), encoding="utf-8")
    monkeypatch.setattr(embedder, "DATA_DIR", tmp_path)
    monkeypatch.setattr(embedder, "INPUT_FILE", tmp_path / "chunks.json")
    monkeypatch.setattr(embedder, "OUTPUT_FILE", tmp_path / "embedded_chunks.json")


def test_embedder_pipeline_writes_384_dim_embeddings(tmp_path, monkeypatch):
    _write_chunks(tmp_path, monkeypatch, [
        {"id": "a", "text": "first legal text"},
        {"id": "b", "text": "second legal text"},
    ])
    with patch.object(embedder, "Embedder", _FakeEmbedder):
        embedder.main()

    out = json.loads((tmp_path / "embedded_chunks.json").read_text(encoding="utf-8"))
    assert len(out) == 2
    for chunk in out:
        assert len(chunk["embedding"]) == 384
        assert abs(np.linalg.norm(chunk["embedding"]) - 1.0) < 1e-5


def test_embedder_respects_max_chunks(tmp_path, monkeypatch):
    _write_chunks(tmp_path, monkeypatch, [{"id": str(i), "text": f"text {i}"} for i in range(5)])
    monkeypatch.setattr(embedder, "MAX_CHUNKS", 2)
    with patch.object(embedder, "Embedder", _FakeEmbedder):
        embedder.main()

    out = json.loads((tmp_path / "embedded_chunks.json").read_text(encoding="utf-8"))
    assert len(out) == 2


def test_embedder_batches_cover_every_text(tmp_path, monkeypatch):
    _write_chunks(tmp_path, monkeypatch, [{"id": str(i), "text": f"text {i}"} for i in range(7)])
    monkeypatch.setattr(embedder, "BATCH_SIZE", 3)
    with patch.object(embedder, "Embedder", _FakeEmbedder):
        embedder.main()

    out = json.loads((tmp_path / "embedded_chunks.json").read_text(encoding="utf-8"))
    assert [c["id"] for c in out] == [str(i) for i in range(7)]


def test_embedder_embeds_embed_text_when_present(tmp_path, monkeypatch):
    seen = []

    class _Recording(_FakeEmbedder):
        def embed(self, texts, batch_size=32):
            seen.extend(texts)
            return super().embed(texts, batch_size)

    _write_chunks(tmp_path, monkeypatch, [
        {"id": "a", "text": "stored text", "embed_text": "Title\nstored text"},
        {"id": "b", "text": "older chunk without embed_text"},
    ])
    with patch.object(embedder, "Embedder", _Recording):
        embedder.main()
    assert seen == ["Title\nstored text", "older chunk without embed_text"]
