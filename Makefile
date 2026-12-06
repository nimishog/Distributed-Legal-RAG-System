# ==========================================
# Distributed Legal RAG - Makefile
# Common commands for development, testing, and deployment
# ==========================================

.PHONY: help build up down logs test test-cpp test-py test-frontend ingest health prometheus grafana deploy-local clean prune \
        shards build-serverless serverless-up serverless-health sam-validate deploy-loadtest load-test-10k eval \
        aws-quota aws-quota-request bench-up bench-down bench-local bench-ingest

# Default target
help:
	@echo "=========================================="
	@echo "Distributed Legal RAG System - Commands"
	@echo "=========================================="
	@echo ""
	@echo "Local Development:"
	@echo "  make build          - Build all Docker images locally"
	@echo "  make up             - Start full local stack (with monitoring)"
	@echo "  make up-db          - Start only database + router stack"
	@echo "  make down           - Stop all containers"
	@echo "  make logs           - Follow logs for all services"
	@echo "  make ps             - Show container status"
	@echo ""
	@echo "Testing:"
	@echo "  make test           - Run all unit tests (C++ + Python + frontend)"
	@echo "  make test-cpp       - Run C++ tests only"
	@echo "  make test-py        - Run Python tests only"
	@echo "  make test-frontend  - Run frontend tests only"
	@echo ""
	@echo "Data Ingestion:"
	@echo "  make ingest         - Run data ingestion pipeline locally"
	@echo ""
	@echo "Monitoring:"
	@echo "  make prometheus     - Open Prometheus UI (localhost:9090)"
	@echo "  make grafana        - Open Grafana UI (localhost:3000, admin/admin)"
	@echo ""
	@echo "Serverless (AWS Lambda, scale to zero):"
	@echo "  make shards            - Build shard snapshots from data_ingestion/data/embedded_chunks.json"
	@echo "  make build-serverless  - Build the C++ router/shard Lambda image"
	@echo "  make serverless-up     - Run the Lambda images locally (parity check, gateway on :8001)"
	@echo "  make sam-validate      - Validate infra/template.yaml (needs AWS SAM CLI)"
	@echo "  make aws-quota         - Show the Lambda concurrency quota and pending increase requests"
	@echo "  make aws-quota-request - Request a Lambda concurrency quota of QUOTA (default 1000)"
	@echo "  make deploy-loadtest   - Deploy the isolated mock-LLM loadtest stack (needs AWS creds)"
	@echo ""
	@echo "Benchmarks:"
	@echo "  make eval              - Retrieval quality (recall@k, MRR) on legal-rag-bench; URL=<gateway> (default local)"
	@echo "  make bench-up          - Start the benchmark stack (CPU-pinned, cache off, mock LLM); GPU=1 for GPU embeddings"
	@echo "  make bench-ingest      - Ingest the full corpus into the running benchmark stack"
	@echo "  make bench-local       - Stepped capacity test with k6 on its own CPUs (BENCH_STEPS, ENDPOINT, ...)"
	@echo "  make bench-down        - Stop the benchmark stack"
	@echo ""
	@echo "Load Testing (run from a dedicated load generator, not the host running the stack):"
	@echo "  make load-test      - k6 smoke test against the local stack"
	@echo "  make load-test-10k  - 2,000 req/s (10k users / 5 s) against URL=<gateway url> [ENDPOINT=search|ask]"
	@echo ""
	@echo "Production Deployment:"
	@echo "  make deploy-local   - Deploy to local Docker (simulate prod)"
	@echo "  make clean          - Remove all containers, volumes, images"
	@echo "  make prune          - Docker system prune (nuclear option)"

# ==========================================
# Variables
# ==========================================

SHELL := /bin/bash
COMPOSE_FILE := docker-compose.local.yml
COMPOSE_PROD := docker-compose.prod.yml
K6_SCRIPT := k6-load-test.js
FRONTEND_DIR := frontend
# Standalone docker-compose v2 binary.
DOCKER_COMPOSE := docker-compose
AWS_REGION ?= ap-south-1
# Reserved gateway concurrency for the loadtest stack (needs quota >= this + 100).
LOADTEST_CONCURRENCY ?= 500

# ==========================================
# Local Development
# ==========================================

build:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) build

up:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) up -d --build
	@echo ""
	@echo "Services starting... Wait ~30s for all to be healthy."
	@echo "  API Gateway:     http://localhost:8000"
	@echo "  Frontend:        http://localhost:5173"
	@echo "  Prometheus:      http://localhost:9090"
	@echo "  Grafana:         http://localhost:3000 (admin/admin)"
	@echo "  Router:          http://localhost:18084/health"

up-db:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) up -d --build \
	  postgres_0 postgres_1 postgres_2 cpp_database_0 cpp_database_1 cpp_database_2 cpp_router

down:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) down --remove-orphans

logs:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) logs -f --tail=100

ps:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) ps

# ==========================================
# Testing
# ==========================================

test: test-cpp test-py test-frontend

test-cpp:
	@echo "Running C++ tests..."
	@cd cpp_database && cmake -S . -B build -DBUILD_TESTS=ON && cmake --build build --parallel && ctest --test-dir build --output-on-failure
	@cd cpp_router && cmake -S . -B build -DBUILD_TESTS=ON && cmake --build build --parallel && ctest --test-dir build --output-on-failure
	@cd cpp_serverless && cmake -S . -B build -DBUILD_TESTS=ON && cmake --build build --parallel && ctest --test-dir build --output-on-failure

test-py:
	@echo "Running Python tests..."
	@cd data_ingestion && python3 -m pytest tests/ -v
	@cd api_gateway && python3 -m pytest tests/ -v
	@python3 -m pytest eval/tests -v
	@python3 -m pytest scripts/tests -v

test-frontend:
	@echo "Running Frontend tests..."
	@cd $(FRONTEND_DIR) && npm test -- --run

# ==========================================
# Data Ingestion
# ==========================================

ingest:
	@echo "Running data ingestion pipeline locally..."
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) --profile ingest run --build --rm ingestion

# ==========================================
# Monitoring
# ==========================================

prometheus:
	@echo "Opening Prometheus at http://localhost:9090"
	@xdg-open http://localhost:9090 2>/dev/null || open http://localhost:9090 2>/dev/null || echo "Please open http://localhost:9090 manually"

grafana:
	@echo "Opening Grafana at http://localhost:3000 (admin/admin)"
	@xdg-open http://localhost:3000 2>/dev/null || open http://localhost:3000 2>/dev/null || echo "Please open http://localhost:3000 manually"

# ==========================================
# Load Testing
# ==========================================

load-test:
	@echo "Running k6 smoke test against the LOCAL stack..."
	@k6 run -e SCENARIO=smoke $(K6_SCRIPT) || echo "k6 not installed or test failed"

load-test-10k:
	@test -n "$(URL)" || { echo "usage: make load-test-10k URL=<loadtest stack GatewayUrl>"; exit 1; }
	k6 run -e SCENARIO=users_10k -e UNIQUE=true -e ENDPOINT=$(or $(ENDPOINT),search) -e BASE_URL=$(URL) $(K6_SCRIPT)

# ==========================================
# Benchmarks
# ==========================================

# Benchmark stack: base + CPU pinning/sizing for a 16-thread host, optionally
# + GPU embeddings (needs the NVIDIA driver and Container Toolkit).
BENCH_COMPOSE := -f $(COMPOSE_FILE) -f docker-compose.bench.yml $(if $(GPU),-f docker-compose.gpu.yml)

bench-up:
	$(DOCKER_COMPOSE) $(BENCH_COMPOSE) up -d --build --remove-orphans
	@echo "Benchmark stack starting$(if $(GPU), (GPU embeddings),). Then: make bench-ingest (once), make bench-local"

# Ingest into the running benchmark stack without recreating its services
# (plain `make ingest` would apply the base compose file's settings).
bench-ingest:
	$(DOCKER_COMPOSE) $(BENCH_COMPOSE) --profile ingest run --build --rm --no-deps ingestion

bench-down:
	$(DOCKER_COMPOSE) $(BENCH_COMPOSE) down --remove-orphans

bench-local:
	./scripts/bench-local.sh

# Retrieval quality on the 100 legal-rag-bench questions (needs the full
# corpus ingested). Results are saved under eval/results/.
eval:
	python3 eval/retrieval_eval.py --base-url $(or $(URL),http://localhost:8000) --label "$(or $(LABEL),$(or $(URL),local))"

# ==========================================
# Serverless
# ==========================================

SHARD_BUILDER := cpp_serverless/build/shard_builder
INGEST_DATA := data_ingestion/data

$(SHARD_BUILDER):
	cmake -S cpp_serverless -B cpp_serverless/build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTS=OFF
	cmake --build cpp_serverless/build --target shard_builder --parallel

shards: $(SHARD_BUILDER)
	@test -f $(INGEST_DATA)/embedded_chunks.json || { echo "Run: INGEST_TARGET=snapshots make ingest"; exit 1; }
	$(SHARD_BUILDER) --input $(INGEST_DATA)/embedded_chunks.json --output-dir $(INGEST_DATA)/shards \
	  --shards 3 --replication 2 --version local

build-serverless:
	docker build -f cpp_serverless/Dockerfile -t legal-rag-cpp-serverless:local .

serverless-up:
	@test -f $(INGEST_DATA)/shards/shard-0.bin || { echo "Run 'make shards' first"; exit 1; }
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) --profile serverless up -d --build \
	  lambda_shard_0 lambda_shard_1 lambda_shard_2 lambda_router api_gateway_serverless
	@echo "Serverless parity gateway: http://localhost:8001 (router emulator on :9001)"

serverless-health:
	@curl -s -XPOST localhost:9001/2015-03-31/functions/function/invocations -d '{"op":"health"}'; echo
	@curl -s localhost:8001/health; echo

sam-validate:
	sam validate --lint -t infra/template.yaml

deploy-loadtest:
	@echo "Deploys via GitHub Actions: mock LLM, cache off, gateway concurrency $(LOADTEST_CONCURRENCY)"
	gh workflow run deploy.yml -f stage=loadtest -f llm_mode=mock -f answer_cache=off -f gateway_reserved_concurrency=$(LOADTEST_CONCURRENCY)

# Lambda "Concurrent executions" quota (Service Quotas code L-B99A9384).
# New accounts can start far below the 1,000 default; the 2,000 req/s test
# needs ~350 concurrent executions, plus 100 that AWS keeps unreserved.
LAMBDA_QUOTA_CODE := L-B99A9384
QUOTA ?= 1000

aws-quota:
	@echo "Account concurrency (limit, unreserved):"
	@aws lambda get-account-settings --region $(AWS_REGION) \
	  --query 'AccountLimit.[ConcurrentExecutions,UnreservedConcurrentExecutions]' --output text
	@echo "Quota increase requests:"
	@aws service-quotas list-requested-service-quota-change-history-by-quota --region $(AWS_REGION) \
	  --service-code lambda --quota-code $(LAMBDA_QUOTA_CODE) \
	  --query 'RequestedQuotas[].[Created,DesiredValue,Status]' --output text

aws-quota-request:
	aws service-quotas request-service-quota-increase --region $(AWS_REGION) \
	  --service-code lambda --quota-code $(LAMBDA_QUOTA_CODE) --desired-value $(QUOTA)

# ==========================================
# Production Simulation (Local)
# ==========================================

deploy-local:
	@echo "Starting production-like stack locally..."
	@$(DOCKER_COMPOSE) -f $(COMPOSE_PROD) up -d --build
	@echo "Production stack running on localhost:80/443 (requires SSL certs)"

# ==========================================
# Maintenance
# ==========================================

clean:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) down -v --rmi all --remove-orphans
	$(DOCKER_COMPOSE) -f $(COMPOSE_PROD) down -v --rmi all --remove-orphans 2>/dev/null || true

prune:
	docker system prune -af --volumes

# ==========================================
# Quick Health Checks
# ==========================================

check_http = @code=$$(curl -s -o /dev/null -w "%{http_code}" $(1) 2>/dev/null); \
	if [ "$$code" = "200" ]; then echo "$(2): UP ($$code)"; else echo "$(2): DOWN ($$code)"; fi

check_tcp = @(exec 3<>/dev/tcp/localhost/$(1)) 2>/dev/null && echo "$(2): UP (TCP)" || echo "$(2): DOWN"

health:
	@echo "Checking service health..."
	@$(call check_http,http://localhost:8000/health,API\ Gateway)
	@$(call check_http,http://localhost:18084/health,Router)
	@$(call check_tcp,8081,DB\ Shard\ 0)
	@$(call check_tcp,8082,DB\ Shard\ 1)
	@$(call check_tcp,8083,DB\ Shard\ 2)

# ==========================================
# Database Utilities
# ==========================================

db-shell:
	docker exec -it legal-rag-postgres-0 psql -U rag_user -d legal_rag

db-logs:
	docker logs legal-rag-postgres-0 -f --tail=100

db-size:
	docker exec -it legal-rag-postgres-0 psql -U rag_user -d legal_rag -c "SELECT * FROM get_table_size('legal_chunks');"

# ==========================================
# Development Helpers
# ==========================================

shell-api:
	docker exec -it legal-rag-api bash

shell-router:
	docker exec -it legal-rag-router bash

shell-db:
	docker exec -it legal-rag-db-0 bash

rebuild-api:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) build api_gateway && $(DOCKER_COMPOSE) -f $(COMPOSE_FILE) up -d --no-deps api_gateway

rebuild-router:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) build cpp_router && $(DOCKER_COMPOSE) -f $(COMPOSE_FILE) up -d --no-deps cpp_router

rebuild-db:
	$(DOCKER_COMPOSE) -f $(COMPOSE_FILE) build cpp_database_0 cpp_database_1 cpp_database_2 && $(DOCKER_COMPOSE) -f $(COMPOSE_FILE) up -d --no-deps cpp_database_0 cpp_database_1 cpp_database_2
