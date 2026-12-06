"""Search backend tests: TCP pool invariants and the Lambda backend."""

import asyncio
import io
import json
import struct

import pytest

from src.services.db_client import (
    LambdaRouterClient,
    RouterClient,
    RouterError,
    SearchOutcome,
)
from src.utils.retry import get_circuit_breaker


@pytest.fixture(autouse=True)
def _reset_breaker():
    breaker = get_circuit_breaker("router", "search")
    breaker._state = breaker._state.__class__.CLOSED
    breaker._failure_count = 0
    yield


def _frame(obj: dict) -> bytes:
    data = json.dumps(obj).encode()
    return struct.pack(">I", len(data)) + data


async def _read_frame(reader: asyncio.StreamReader) -> dict:
    (length,) = struct.unpack(">I", await reader.readexactly(4))
    return json.loads(await reader.readexactly(length))


def _result(tag: str) -> dict:
    return {"status": "ok", "partial": False,
            "results": [{"id": tag, "text": tag, "score": 0.9, "metadata": {}}]}


class FakeRouter:
    """Echoes a result tagged with the request's top_k; can delay replies."""

    def __init__(self):
        self.delays = []  # per-request delay, consumed in order
        self.connections = 0
        self.server = None
        self.tasks = set()

    async def handle(self, reader, writer):
        self.connections += 1
        self.tasks.add(asyncio.current_task())
        try:
            while True:
                req = await _read_frame(reader)
                delay = self.delays.pop(0) if self.delays else 0
                await asyncio.sleep(delay)
                writer.write(_frame(_result(f"k{req.get('top_k')}")))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self):
        # Finish connection handlers before the test's event loop closes.
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.server.close()
        await self.server.wait_closed()


@pytest.mark.asyncio
async def test_timed_out_connection_is_discarded_not_reused():
    """Regression: a late reply must never be read by the next request."""
    router = FakeRouter()
    port = await router.start()
    client = RouterClient("127.0.0.1", port, pool_size=1, request_timeout=0.2)
    try:
        router.delays = [0.5, 0.5]  # first attempt and its retry both time out
        with pytest.raises(TimeoutError):
            await client.search([0.1] * 4, top_k=1)

        # Next request must get *its own* answer (k2), not the stale k1 reply.
        outcome = await client.search([0.1] * 4, top_k=2)
        assert [r.id for r in outcome.results] == ["k2"]
        # Slot accounting intact: the timed-out connections were discarded and
        # only the clean one went back to the pool.
        assert client.in_use_connections == 0
        assert client.idle_connections == 1
    finally:
        await client.close()
        await router.stop()


@pytest.mark.asyncio
async def test_connections_are_reused_after_clean_round_trips():
    router = FakeRouter()
    port = await router.start()
    client = RouterClient("127.0.0.1", port, pool_size=4)
    try:
        for k in range(1, 6):
            outcome = await client.search([0.1] * 4, top_k=k)
            assert outcome.results[0].id == f"k{k}"
        assert router.connections == 1
    finally:
        await client.close()
        await router.stop()


@pytest.mark.asyncio
async def test_idle_connection_older_than_max_idle_is_replaced():
    router = FakeRouter()
    port = await router.start()
    client = RouterClient("127.0.0.1", port, pool_size=2, max_idle_seconds=0.05)
    try:
        await client.search([0.1] * 4, top_k=1)
        await asyncio.sleep(0.1)
        await client.search([0.1] * 4, top_k=1)
        assert router.connections == 2
    finally:
        await client.close()
        await router.stop()


@pytest.mark.asyncio
async def test_pool_never_exceeds_size_under_concurrency():
    router = FakeRouter()
    port = await router.start()
    client = RouterClient("127.0.0.1", port, pool_size=3)
    try:
        router.delays = [0.05] * 20
        outcomes = await asyncio.gather(*[client.search([0.1] * 4, top_k=k) for k in range(20)])
        assert [o.results[0].id for o in outcomes] == [f"k{k}" for k in range(20)]
        assert router.connections <= 3
        assert client.in_use_connections == 0
        assert client.idle_connections <= 3
    finally:
        await client.close()
        await router.stop()


@pytest.mark.asyncio
async def test_router_error_status_raises_router_error_without_retry():
    calls = 0

    async def handle(reader, writer):
        nonlocal calls
        await _read_frame(reader)
        calls += 1
        writer.write(_frame({"status": "error", "code": "INVALID_ARG", "message": "bad"}))
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    client = RouterClient("127.0.0.1", port, pool_size=1)
    try:
        with pytest.raises(RouterError) as exc:
            await client.search([0.1], top_k=1)
        assert exc.value.code == "INVALID_ARG"
        assert calls == 1
    finally:
        await client.close()
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_unreachable_router_is_connection_error():
    client = RouterClient("127.0.0.1", 1, pool_size=1, connect_timeout=0.2)
    with pytest.raises(ConnectionError):
        await client.search([0.1], top_k=1)
    assert client.in_use_connections == 0
    assert client.idle_connections == 0


class _FakeLambda:
    def __init__(self, response=None, function_error=None, exc=None):
        self.response = response
        self.function_error = function_error
        self.exc = exc
        self.calls = []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        if self.exc:
            raise self.exc
        out = {"StatusCode": 200, "Payload": io.BytesIO(json.dumps(self.response).encode())}
        if self.function_error:
            out["FunctionError"] = self.function_error
        return out


@pytest.mark.asyncio
async def test_lambda_backend_search_success():
    fake = _FakeLambda(response={**_result("a"), "partial": True})
    client = LambdaRouterClient("router-fn", "ap-south-1", lambda_client=fake)
    outcome = await client.search([0.1, 0.2], top_k=3)
    assert isinstance(outcome, SearchOutcome)
    assert outcome.partial is True
    assert outcome.results[0].id == "a"
    payload = json.loads(fake.calls[0]["Payload"])
    assert payload == {"op": "search", "embedding": [0.1, 0.2], "top_k": 3, "filter": {}}
    assert fake.calls[0]["FunctionName"] == "router-fn"


@pytest.mark.asyncio
async def test_lambda_backend_function_error_is_retryable_connection_error():
    fake = _FakeLambda(response={"errorMessage": "boom"}, function_error="Unhandled")
    client = LambdaRouterClient("router-fn", "ap-south-1", lambda_client=fake)
    with pytest.raises(ConnectionError):
        await client.search([0.1], top_k=1)
    assert len(fake.calls) == 2  # one retry


@pytest.mark.asyncio
async def test_lambda_backend_router_error():
    fake = _FakeLambda(response={"status": "error", "code": "UPSTREAM_FAILED", "message": "x"})
    client = LambdaRouterClient("router-fn", "ap-south-1", lambda_client=fake)
    with pytest.raises(RouterError):
        await client.search([0.1], top_k=1)
    assert len(fake.calls) == 1


@pytest.mark.asyncio
async def test_lambda_backend_throttle_maps_to_connection_error():
    from botocore.exceptions import ClientError

    err = ClientError({"Error": {"Code": "TooManyRequestsException", "Message": "Rate exceeded"}}, "Invoke")
    client = LambdaRouterClient("router-fn", "ap-south-1", lambda_client=_FakeLambda(exc=err))
    with pytest.raises(ConnectionError):
        await client.search([0.1], top_k=1)


@pytest.mark.asyncio
async def test_lambda_backend_health():
    fake = _FakeLambda(response={"status": "ok", "healthy": True})
    client = LambdaRouterClient("router-fn", "ap-south-1", lambda_client=fake)
    assert await client.health_check() is True


def test_lambda_backend_requires_function_name():
    with pytest.raises(ValueError):
        LambdaRouterClient("", "ap-south-1")
