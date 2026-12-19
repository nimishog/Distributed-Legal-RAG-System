import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from src.main import app
from src.dependencies import get_answer_cache, get_router_client, get_llm_client, get_semaphore, get_usage_limiter
from src.services.answer_cache import AnswerCache
from src.services.usage_limits import UsageLimiter
from src.services.db_client import RouterClient, SearchOutcome, SearchResult
from src.services.llm_client import LLMClient, LLMResponse
from src.config import Settings
from src.schemas.models import Citation


@pytest.fixture(autouse=True)
def _mock_embedding_model(monkeypatch):
    """Keep the app lifespan from downloading the embedding model.

    LLMClient.initialize() now eagerly loads the model (so /health reports
    ready). In tests we substitute a dummy so startup is fast and offline.
    """
    monkeypatch.setattr(
        LLMClient, "_load_embedding_model", lambda self: MagicMock()
    )


@pytest.fixture
def mock_router_client():
    client = AsyncMock(spec=RouterClient)
    client.health_check = AsyncMock(return_value=True)
    client.search = AsyncMock(
        return_value=SearchOutcome(results=[
            SearchResult(
                id="test-id-1",
                text="Test legal document text about contract law",
                score=0.95,
                metadata={"source": "legalbench", "page": 1, "section": "contracts"},
            ),
            SearchResult(
                id="test-id-2",
                text="Another legal document about tort law",
                score=0.87,
                metadata={"source": "legalbench", "page": 2, "section": "torts"},
            ),
        ])
    )
    client.close = AsyncMock()
    return client


@pytest.fixture
def mock_llm_client():
    client = AsyncMock(spec=LLMClient)
    client._embedding_model = MagicMock()
    client.embed_query = MagicMock(return_value=[0.1] * 384)
    client.embed_query_async = AsyncMock(return_value=[0.1] * 384)
    client.embedding_device = "cpu"
    client.batching_enabled = False
    client.generate_answer = AsyncMock(
        return_value=LLMResponse(
            answer="Based on the context, the statute of limitations for breach of contract in California is 4 years [1].",
            citations=[
                Citation(
                    index=1,
                    source_id="test-id-1",
                    text="Test legal document text about contract law",
                    score=0.95,
                    metadata={"source": "legalbench", "page": 1, "section": "contracts"},
                )
            ],
            prompt_tokens=150,
            completion_tokens=50,
            latency_ms=1200.0,
        )
    )
    client.close = AsyncMock()

    async def condense_question(history, question):
        # Like the real client: no history = the question itself.
        if not history:
            return question, "none"
        return f"Standalone: {question}", "rewritten"

    client.condense_question = AsyncMock(side_effect=condense_question)
    # Query expansion off in endpoint tests (tested in test_query_expansion.py).
    client.expand_query = AsyncMock(side_effect=lambda query: (query, "off"))
    return client


@pytest.fixture
def answer_cache():
    # In-process only (no DynamoDB) and fresh per test.
    return AnswerCache(enabled=True, table_name="", namespace="test")


@pytest.fixture
def usage_limiter():
    # Off by default: limits are tested in test_usage_limits.py.
    return UsageLimiter(enabled=False)


@pytest.fixture
def test_app(mock_router_client, mock_llm_client, answer_cache, usage_limiter):
    async def override_router_client():
        return mock_router_client

    async def override_llm_client():
        return mock_llm_client

    def override_semaphore():
        return asyncio.Semaphore(2)

    app.dependency_overrides[get_router_client] = override_router_client
    app.dependency_overrides[get_llm_client] = override_llm_client
    app.dependency_overrides[get_semaphore] = override_semaphore
    app.dependency_overrides[get_answer_cache] = lambda: answer_cache
    app.dependency_overrides[get_usage_limiter] = lambda: usage_limiter

    yield app

    app.dependency_overrides.clear()


@pytest.fixture
def client(test_app):
    return TestClient(test_app)


@pytest.fixture
async def async_client(test_app):
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac