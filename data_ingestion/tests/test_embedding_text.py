"""rag_common.embedding text preparation and query instructions (no model download)."""

import numpy as np

from rag_common import embedding


def test_clean_text_removes_heading_marks_and_footnote_refs():
    assert embedding.clean_text("## 2.1 Title\n\nBody.[^12] End") == "2.1 Title\n\nBody. End"


def test_document_text_prefixes_title_once():
    assert embedding.document_text("Body.", "2.1 Title") == "2.1 Title\nBody."
    assert embedding.document_text("# 2.1 Title\n\nBody.", "2.1 Title") == "2.1 Title\n\nBody."
    assert embedding.document_text("Body.", "") == "Body."


class _Recorder(embedding.Embedder):
    """Embedder without a model: records what would be embedded."""

    def __init__(self, model_name):
        self.model_name = model_name
        self.query_prefix = embedding.QUERY_PREFIXES.get(model_name, "")
        self.seen = []

    def embed(self, texts, batch_size=32):
        self.seen.extend(texts)
        return np.ones((len(texts), embedding.EMBEDDING_DIM), dtype=np.float32)


def test_queries_get_the_model_instruction_and_documents_do_not():
    e = _Recorder(embedding.DEFAULT_MODEL)
    e.embed_query("what is theft")
    e.embed_queries(["a", "b"])
    e.embed(["passage"])
    prefix = embedding.QUERY_PREFIXES[embedding.DEFAULT_MODEL]
    assert e.seen == [prefix + "what is theft", prefix + "a", prefix + "b", "passage"]


def test_models_without_an_instruction_embed_questions_as_is():
    e = _Recorder("sentence-transformers/all-MiniLM-L6-v2")
    e.embed_query("what is theft")
    assert e.seen == ["what is theft"]
