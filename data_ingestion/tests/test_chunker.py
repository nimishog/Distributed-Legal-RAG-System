import pytest
from src import chunker
from src.chunker import CHUNK_OVERLAP, CHUNK_SIZE, split_legal_text, chunk_document

def test_split_legal_text():
    text = "Section 1. This is the first section.\n\nSection 2. This is the second section with more content.\n\nSection 3. Third section."
    chunks = split_legal_text(text)
    assert len(chunks) >= 1
    assert all(len(c) > 0 for c in chunks)

def test_split_long_text():
    long_text = "\n\n".join(["This is a sentence."] * 300)
    chunks = split_legal_text(long_text)
    assert len(chunks) > 1
    # Overlap is trimmed so no chunk exceeds the embedding model's window.
    assert all(len(c.split()) <= CHUNK_SIZE for c in chunks)

def test_chunk_document():
    doc = {
        "text": "Section 1. Contract law basics.\n\nSection 2. Breach of contract remedies.",
        "metadata": {"source": "test", "topic": "contracts"}
    }
    chunks = chunk_document(doc)
    assert len(chunks) >= 1
    for chunk in chunks:
        assert "text" in chunk
        assert "metadata" in chunk
        assert chunk["metadata"]["source"] == "test"

def test_chunk_document_empty():
    doc = {"text": "", "metadata": {}}
    chunks = chunk_document(doc)
    assert len(chunks) == 0

def test_single_huge_paragraph_is_windowed():
    text = " ".join(f"w{i}" for i in range(CHUNK_SIZE * 3))
    chunks = split_legal_text(text)
    assert len(chunks) >= 3
    assert all(len(c.split()) <= CHUNK_SIZE for c in chunks)
    # Every word survives chunking.
    seen = {w for c in chunks for w in c.split()}
    assert seen == set(text.split())


def test_chunk_ids_are_stable_uuids():
    doc = {"text": "Section 1. Same text.", "metadata": {}}
    a, b = chunk_document(doc), chunk_document(doc)
    assert a[0]["id"] == b[0]["id"]
    assert len(a[0]["id"]) == 36


def test_identical_text_in_different_passages_gets_distinct_ids():
    text = "Section 1. Same text."
    a = chunk_document({"text": text, "metadata": {"id": "passage-1"}})
    b = chunk_document({"text": text, "metadata": {"id": "passage-2"}})
    assert a[0]["id"] != b[0]["id"]
    assert a[0]["metadata"]["id"] == "passage-1"
    assert b[0]["metadata"]["id"] == "passage-2"


def test_embed_text_adds_title_to_every_chunk_but_stored_text_is_unchanged(monkeypatch):
    monkeypatch.setattr(chunker, "CHUNK_SIZE", 8)
    monkeypatch.setattr(chunker, "CHUNK_OVERLAP", 0)
    doc = {
        "text": "# 7.5 Theft\n\nFirst paragraph about theft here.[^1]\n\nSecond paragraph about intent to deprive.",
        "metadata": {"id": "7.5-c1-s1", "title": "7.5 Theft"},
    }
    chunks = chunker.chunk_document(doc)
    assert len(chunks) >= 2
    for c in chunks:
        assert c["embed_text"].startswith("7.5 Theft")
        assert "[^1]" not in c["embed_text"] and not c["embed_text"].startswith("#")
    assert chunks[0]["text"].startswith("# 7.5 Theft")  # stored text keeps the original
    assert not chunks[1]["text"].startswith("7.5 Theft")  # only the embedded text gains the title


def test_embed_text_does_not_repeat_a_title_already_present():
    doc = {"text": "# 1.1 Intro\n\nShort.", "metadata": {"id": "1.1-c1-s1", "title": "1.1 Intro"}}
    (chunk,) = chunker.chunk_document(doc)
    assert chunk["embed_text"] == "1.1 Intro Short."  # chunker joins paragraphs with a space
