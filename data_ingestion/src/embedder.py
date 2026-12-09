import os
import json
from pathlib import Path

import numpy as np

from rag_common.embedding import Embedder, iter_batches

from src.limits import apply_limit, max_chunks

MAX_CHUNKS = max_chunks()  # None = full corpus
BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/data"))
INPUT_FILE = DATA_DIR / "chunks.json"
OUTPUT_FILE = DATA_DIR / "embedded_chunks.json"


def main():
    embedder = Embedder()
    print(f"Loaded embedding model: {embedder.model_name} ({embedder.dim} dims, ONNX)")

    print(f"Loading chunks from {INPUT_FILE}...")
    with open(INPUT_FILE, encoding="utf-8") as f:
        chunks = json.load(f)

    chunks = list(apply_limit(chunks, MAX_CHUNKS))
    texts = [c.get("embed_text") or c["text"] for c in chunks]

    print(f"Embedding {len(texts)} texts in batches of {BATCH_SIZE}...")
    parts = []
    done = 0
    for n, batch in enumerate(iter_batches(texts, BATCH_SIZE), start=1):
        parts.append(embedder.embed(batch, batch_size=BATCH_SIZE))
        done += len(batch)
        if n % 10 == 0:
            print(f"  Processed {done} / {len(texts)} texts")
    embeddings = np.vstack(parts) if parts else np.zeros((0, embedder.dim), dtype=np.float32)

    for i, chunk in enumerate(chunks):
        chunk["embedding"] = embeddings[i].tolist()

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(chunks, f)

    print(f"Saved {len(chunks)} embedded chunks to {OUTPUT_FILE}")
    print(f"Embedding shape: {embeddings.shape}")


if __name__ == "__main__":
    main()
