import re
import os
import json
import uuid
import hashlib
from pathlib import Path
from typing import List, Dict, Any

from rag_common.embedding import document_text
from src.limits import describe, max_chunks

MAX_CHUNKS = max_chunks()  # None = full corpus
# Sizes are in words. Chunks stay well below the embedding model's input limit
# (512 word-pieces for snowflake-arctic-embed-s; legal text tokenises dense),
# so the tail of a chunk is never silently left out of its embedding.
CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "180"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "30"))

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/data"))
INPUT_FILE = DATA_DIR / "raw_documents.json"
OUTPUT_FILE = DATA_DIR / "chunks.json"

LEGAL_SECTION_PATTERN = re.compile(r'(?:Section|§)\s*\d+(?:\.\d+)*', re.IGNORECASE)
PARAGRAPH_SPLIT = re.compile(r'\n\s*\n')

def _split_long_paragraph(para: str) -> List[str]:
    """Split a single paragraph longer than CHUNK_SIZE words into windows."""
    words = para.split()
    if len(words) <= CHUNK_SIZE:
        return [para]
    step = max(1, CHUNK_SIZE - CHUNK_OVERLAP)
    return [" ".join(words[i:i + CHUNK_SIZE]) for i in range(0, len(words) - CHUNK_OVERLAP, step)]


def split_legal_text(text: str) -> List[str]:
    """Split legal text preserving section boundaries."""
    paragraphs = [piece for para in PARAGRAPH_SPLIT.split(text) for piece in _split_long_paragraph(para.strip())]
    chunks = []
    current_chunk = ""
    current_tokens = 0

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue

        tokens = len(para.split())
        if current_tokens + tokens > CHUNK_SIZE and current_chunk:
            chunks.append(current_chunk.strip())
            # Carry over up to CHUNK_OVERLAP words, but never so many that the
            # new chunk would exceed CHUNK_SIZE.
            room = max(0, CHUNK_SIZE - tokens)
            overlap_words = current_chunk.split()[-CHUNK_OVERLAP:] if CHUNK_OVERLAP else []
            overlap_words = overlap_words[-room:] if room else []
            current_chunk = " ".join(overlap_words + [para])
            current_tokens = len(current_chunk.split())
        else:
            current_chunk = (current_chunk + " " + para).strip()
            current_tokens += tokens

    if current_chunk:
        chunks.append(current_chunk.strip())

    return chunks

def make_chunk_id(doc_key: str, chunk_index: int, chunk_text: str) -> str:
    """Stable UUID for one chunk of one passage.

    The passage id and chunk position are part of the key, so identical text
    in two passages gets two ids instead of one row overwriting the other
    (which would make the retrieval eval score a correct hit as a miss).
    """
    digest = hashlib.sha256(chunk_text.encode("utf-8")).hexdigest()
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_key}\x1f{chunk_index}\x1f{digest}"))


def chunk_document(doc: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Chunk a single document preserving metadata."""
    text = doc.get("text", "")
    metadata = doc.get("metadata", {})

    chunks = split_legal_text(text)
    doc_key = str(metadata.get("id") or metadata.get("source") or "")
    results = []

    for i, chunk_text in enumerate(chunks):
        chunk_metadata = metadata.copy()
        chunk_metadata.update({
            "chunk_index": i,
            "total_chunks": len(chunks),
            "char_length": len(chunk_text),
            "token_estimate": len(chunk_text.split())
        })
        chunk_id = make_chunk_id(doc_key, i, chunk_text)
        results.append({
            "id": chunk_id,
            "text": chunk_text,
            # What gets embedded (title + cleaned text); "text" is what is
            # stored and shown. Not sent to the shards.
            "embed_text": document_text(chunk_text, metadata.get("title", "")),
            "metadata": chunk_metadata
        })

    return results

def main():
    print(f"Loading documents from {INPUT_FILE}...")
    with open(INPUT_FILE, encoding="utf-8") as f:
        documents = json.load(f)

    all_chunks = []
    for doc in documents:
        all_chunks.extend(chunk_document(doc))
        if MAX_CHUNKS is not None and len(all_chunks) >= MAX_CHUNKS:
            all_chunks = all_chunks[:MAX_CHUNKS]
            break

    print(f"Created {len(all_chunks)} chunks (limit: {describe(MAX_CHUNKS)})")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(all_chunks, f, indent=2)

    print(f"Saved chunks to {OUTPUT_FILE}")

if __name__ == "__main__":
    main()