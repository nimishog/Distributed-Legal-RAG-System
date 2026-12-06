# Build context: repository root (needs rag_common/).
#   docker build -f data_ingestion/Dockerfile -t legal-rag-ingestion .
FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DEFAULT_TIMEOUT=1000 \
    FASTEMBED_CACHE_PATH=/opt/models

WORKDIR /app

COPY data_ingestion/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY rag_common/ ./rag_common/
# Bake the ONNX embedding model into the image (no download at run time).
RUN python3 -m rag_common.download_model

COPY data_ingestion/src/ ./src/

ENV MAX_INGESTION_CHUNKS=1000 \
    EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2 \
    EMBEDDING_BATCH_SIZE=32 \
    ROUTER_HOST=cpp_router \
    ROUTER_PORT=8080 \
    INGEST_TARGET=router

ENTRYPOINT ["python3", "-m", "src.pipeline"]
