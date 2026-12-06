"""Pre-download the embedding model into FASTEMBED_CACHE_PATH (Docker build step)."""

from rag_common.embedding import Embedder

if __name__ == "__main__":
    embedder = Embedder()
    vector = embedder.embed_query("warm up")
    print(f"cached {embedder.model_name} ({len(vector)} dims)")
