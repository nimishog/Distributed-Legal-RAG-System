# Build context: repository root (needs rag_common/).
#   docker build -f api_gateway/Dockerfile -t legal-rag-api .
#
# The same image runs under docker-compose (uvicorn on :8000) and on AWS
# Lambda: the Lambda Web Adapter extension forwards Lambda invocations to
# the uvicorn server, so the FastAPI app needs no Lambda-specific code.
FROM public.ecr.aws/awsguru/aws-lambda-adapter:0.8.4 AS lambda-adapter

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    FASTEMBED_CACHE_PATH=/opt/models \
    HF_HUB_OFFLINE=1

WORKDIR /app

COPY api_gateway/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY rag_common/ ./rag_common/
# Bake the ONNX embedding model into the image: no download at cold start.
# (HF_HUB_OFFLINE is lifted for this one step only.)
RUN HF_HUB_OFFLINE=0 python3 -m rag_common.download_model
# Locally trained models (EMBEDDING_MODEL=local:<name>), fetched from S3 by
# the deploy workflow into local-models/ (only a README when building locally).
COPY local-models/ /opt/local-models/

COPY api_gateway/src/ ./src/

# Lambda Web Adapter (inert outside Lambda).
COPY --from=lambda-adapter /lambda-adapter /opt/extensions/lambda-adapter
ENV AWS_LWA_PORT=8000 \
    AWS_LWA_READINESS_CHECK_PATH=/ready \
    AWS_LWA_ASYNC_INIT=true

EXPOSE 8000

# One worker by default (Lambda runs one request per instance). The local
# stack raises UVICORN_WORKERS; keep workers x ROUTER_POOL_SIZE below the
# router's worker threads.
# With several workers, PROMETHEUS_MULTIPROC_DIR (set by docker-compose) makes
# /metrics aggregate all of them; it is emptied first so values from a
# previous run are not added in.
CMD ["sh", "-c", "if [ -n \"$PROMETHEUS_MULTIPROC_DIR\" ]; then mkdir -p \"$PROMETHEUS_MULTIPROC_DIR\" && find \"$PROMETHEUS_MULTIPROC_DIR\" -mindepth 1 -delete; fi; exec uvicorn src.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-1} --no-access-log"]
