import pytest
from httpx import AsyncClient


class TestAskEndpoint:
    @pytest.mark.asyncio
    async def test_ask_success(self, async_client):
        response = await async_client.post(
            "/api/ask",
            json={
                "question": "What is the statute of limitations for breach of contract in California?",
                "top_k": 5,
                "include_citations": True,
            },
        )

        assert response.status_code == 200
        data = response.json()

        assert "answer" in data
        assert "citations" in data
        assert "search_latency_ms" in data
        assert "llm_latency_ms" in data
        assert "total_latency_ms" in data
        assert "model" in data

        assert data["model"] == "gpt-4o-mini"
        assert isinstance(data["citations"], list)
        assert data["search_latency_ms"] >= 0
        assert data["llm_latency_ms"] >= 0
        assert data["total_latency_ms"] >= 0

    @pytest.mark.asyncio
    async def test_ask_without_citations(self, async_client):
        response = await async_client.post(
            "/api/ask",
            json={
                "question": "What is the statute of limitations for breach of contract in California?",
                "top_k": 3,
                "include_citations": False,
            },
        )

        assert response.status_code == 200
        data = response.json()
        assert data["citations"] == []

    @pytest.mark.asyncio
    async def test_ask_invalid_question_empty(self, async_client):
        response = await async_client.post(
            "/api/ask",
            json={"question": "", "top_k": 5},
        )

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_ask_invalid_question_too_long(self, async_client):
        long_question = "x" * 2001
        response = await async_client.post(
            "/api/ask",
            json={"question": long_question, "top_k": 5},
        )

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_ask_invalid_question_whitespace(self, async_client):
        response = await async_client.post(
            "/api/ask",
            json={"question": "   ", "top_k": 5},
        )

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_ask_invalid_top_k_zero(self, async_client):
        response = await async_client.post(
            "/api/ask",
            json={"question": "Test question", "top_k": 0},
        )

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_ask_invalid_top_k_too_high(self, async_client):
        response = await async_client.post(
            "/api/ask",
            json={"question": "Test question", "top_k": 21},
        )

        assert response.status_code == 422


class TestHealthEndpoint:
    @pytest.mark.asyncio
    async def test_ready(self, async_client):
        response = await async_client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"ready": True, "embedding_device": "cpu", "embedding_batching": False}

    @pytest.mark.asyncio
    async def test_health_check(self, async_client):
        response = await async_client.get("/health")

        assert response.status_code == 200
        data = response.json()

        assert "status" in data
        assert "healthy" in data
        assert "router_connected" in data
        assert "embedding_model_loaded" in data

    @pytest.mark.asyncio
    async def test_system_health(self, async_client):
        response = await async_client.get("/system-health")

        assert response.status_code == 200
        data = response.json()

        assert "status" in data
        assert "cpu_percent" in data
        assert "memory_percent" in data
        assert "memory_available_mb" in data
        assert "swap_percent" in data
        assert "disk_percent" in data
        assert "uptime_seconds" in data

        assert data["cpu_percent"] >= 0
        assert data["memory_percent"] >= 0


class TestMetricsEndpoint:
    @pytest.mark.asyncio
    async def test_metrics_endpoint(self, async_client):
        response = await async_client.get("/metrics")

        assert response.status_code == 200
        assert "text/plain" in response.headers["content-type"]
        assert "api_gateway_http_requests_total" in response.text


class TestRateLimiting:
    @pytest.mark.asyncio
    async def test_concurrent_requests_queue_within_limit(self, async_client):
        import asyncio

        # Semaphore of 2 in tests: 5 concurrent requests queue briefly and all succeed.
        responses = await asyncio.gather(*[
            async_client.post("/api/ask", json={"question": f"Test question {i}", "top_k": 5})
            for i in range(5)
        ])
        assert all(r.status_code == 200 for r in responses)

    @pytest.mark.asyncio
    async def test_fails_fast_with_503_when_saturated(self, test_app, async_client, monkeypatch):
        import asyncio
        from src.config import get_settings
        from src.dependencies import get_semaphore

        monkeypatch.setattr(get_settings(), "queue_timeout_seconds", 0.05)
        exhausted = asyncio.Semaphore(0)
        test_app.dependency_overrides[get_semaphore] = lambda: exhausted

        response = await async_client.post("/api/ask", json={"question": "Busy?", "top_k": 5})
        assert response.status_code == 503
        assert response.headers.get("retry-after") == "1"


class TestAnswerCache:
    @pytest.mark.asyncio
    async def test_second_identical_question_is_served_from_cache(
        self, async_client, mock_router_client, mock_llm_client
    ):
        body = {"question": "What is  a CONTRACT?", "top_k": 5}
        first = await async_client.post("/api/ask", json=body)
        second = await async_client.post("/api/ask", json={"question": "what is a contract?", "top_k": 5})

        assert first.status_code == second.status_code == 200
        assert first.json()["cached"] is False
        assert second.json()["cached"] is True
        assert second.json()["answer"] == first.json()["answer"]
        assert len(second.json()["citations"]) == len(first.json()["citations"])
        assert mock_router_client.search.await_count == 1
        assert mock_llm_client.generate_answer.await_count == 1

    @pytest.mark.asyncio
    async def test_different_top_k_is_a_different_entry(self, async_client, mock_router_client):
        await async_client.post("/api/ask", json={"question": "Same question", "top_k": 5})
        await async_client.post("/api/ask", json={"question": "Same question", "top_k": 3})
        assert mock_router_client.search.await_count == 2

    @pytest.mark.asyncio
    async def test_partial_results_are_not_cached(self, async_client, mock_router_client):
        from src.services.db_client import SearchOutcome

        mock_router_client.search.return_value = SearchOutcome(results=[], partial=True)
        for _ in range(2):
            r = await async_client.post("/api/ask", json={"question": "Partial?", "top_k": 5})
            assert r.json()["partial"] is True
            assert r.json()["cached"] is False
        assert mock_router_client.search.await_count == 2

    @pytest.mark.asyncio
    async def test_cache_hit_respects_include_citations(self, async_client):
        await async_client.post("/api/ask", json={"question": "Cite me", "top_k": 5})
        r = await async_client.post("/api/ask", json={"question": "Cite me", "top_k": 5, "include_citations": False})
        assert r.json()["cached"] is True
        assert r.json()["citations"] == []


class TestRouterErrorHandling:
    @pytest.mark.asyncio
    async def test_router_connection_error(self, async_client, mock_router_client, mock_llm_client):
        mock_router_client.search.side_effect = ConnectionError("Router unavailable")

        response = await async_client.post(
            "/api/ask",
            json={"question": "Test question", "top_k": 5},
        )

        assert response.status_code == 503
        assert "Search service unavailable" in response.json()["detail"]

    @pytest.mark.asyncio
    async def test_router_application_error_is_502(self, async_client, mock_router_client):
        from src.services.db_client import RouterError

        mock_router_client.search.side_effect = RouterError("UPSTREAM_FAILED", "All upstreams failed")
        response = await async_client.post("/api/ask", json={"question": "Test question", "top_k": 5})
        assert response.status_code == 502

    @pytest.mark.asyncio
    async def test_router_timeout_is_504(self, async_client, mock_router_client):
        mock_router_client.search.side_effect = TimeoutError("slow")
        response = await async_client.post("/api/ask", json={"question": "Test question", "top_k": 5})
        assert response.status_code == 504


class TestLLMErrorHandling:
    @pytest.mark.asyncio
    async def test_llm_error(self, async_client, mock_router_client, mock_llm_client):
        from src.services.llm_client import LLMResponse, Citation

        mock_llm_client.generate_answer.side_effect = RuntimeError("OpenAI API error")

        response = await async_client.post(
            "/api/ask",
            json={"question": "Test question", "top_k": 5},
        )

        assert response.status_code == 503
        assert "LLM service unavailable" in response.json()["detail"]


    @pytest.mark.asyncio
    async def test_runtime_error_outside_llm_is_internal(self, async_client, mock_router_client, mock_llm_client):
        # A RuntimeError from the search path is not an LLM outage.
        mock_router_client.search.side_effect = RuntimeError("unexpected bug")

        response = await async_client.post(
            "/api/ask",
            json={"question": "Test question", "top_k": 5},
        )

        assert response.status_code == 500
        assert "LLM" not in response.json()["detail"]
        mock_llm_client.generate_answer.assert_not_called()

    @pytest.mark.asyncio
    async def test_llm_rate_limit_error(self, async_client, mock_router_client, mock_llm_client):
        from unittest.mock import MagicMock
        from openai import RateLimitError

        mock_llm_client.generate_answer.side_effect = RateLimitError(
            "rate limited",
            response=MagicMock(status_code=429, headers={}),
            body=None,
        )

        response = await async_client.post(
            "/api/ask",
            json={"question": "Test question", "top_k": 5},
        )

        assert response.status_code == 503
        assert "LLM service unavailable" in response.json()["detail"]

class TestSearchEndpoint:
    @pytest.mark.asyncio
    async def test_search_returns_ranked_results_without_llm(self, async_client, mock_router_client, mock_llm_client):
        response = await async_client.post("/api/search", json={"question": "theft elements", "top_k": 5})
        assert response.status_code == 200
        data = response.json()
        assert [r["id"] for r in data["results"]] == ["test-id-1", "test-id-2"]
        assert data["results"][0]["metadata"]["source"] == "legalbench"
        assert data["partial"] is False
        assert data["embed_latency_ms"] >= 0 and data["search_latency_ms"] >= 0
        mock_router_client.search.assert_awaited_once()
        assert mock_router_client.search.await_args.kwargs["top_k"] == 5
        mock_llm_client.generate_answer.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_search_validates_input(self, async_client):
        assert (await async_client.post("/api/search", json={"question": "", "top_k": 5})).status_code == 422
        assert (await async_client.post("/api/search", json={"question": "q", "top_k": 51})).status_code == 422
        assert (await async_client.post("/api/search", json={"question": "   "})).status_code == 400

    @pytest.mark.asyncio
    async def test_search_error_mapping(self, async_client, mock_router_client):
        from src.services.db_client import RouterError

        mock_router_client.search.side_effect = RouterError("UPSTREAM_FAILED", "x")
        assert (await async_client.post("/api/search", json={"question": "q"})).status_code == 502
        mock_router_client.search.side_effect = TimeoutError("slow")
        assert (await async_client.post("/api/search", json={"question": "q"})).status_code == 504
        mock_router_client.search.side_effect = ConnectionError("down")
        assert (await async_client.post("/api/search", json={"question": "q"})).status_code == 503


class TestEmbeddingErrorHandling:
    @pytest.mark.asyncio
    async def test_ask_embedding_failure_is_not_reported_as_llm(self, async_client, mock_router_client, mock_llm_client):
        mock_llm_client.embed_query_async.side_effect = RuntimeError("onnxruntime failure")

        response = await async_client.post("/api/ask", json={"question": "Test question", "top_k": 5})

        assert response.status_code == 503
        assert response.json()["detail"] == "Embedding service unavailable"
        mock_router_client.search.assert_not_awaited()
        mock_llm_client.generate_answer.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_search_embedding_failure_is_503(self, async_client, mock_router_client, mock_llm_client):
        mock_llm_client.embed_query_async.side_effect = RuntimeError("onnxruntime failure")

        response = await async_client.post("/api/search", json={"question": "q"})

        assert response.status_code == 503
        assert response.json()["detail"] == "Embedding service unavailable"
        mock_router_client.search.assert_not_awaited()
