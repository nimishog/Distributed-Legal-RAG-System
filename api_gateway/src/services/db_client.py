"""Search backends: how the gateway reaches the (C++) router.

Two interchangeable implementations of the same protocol
({"op": "search", "embedding": [...], "top_k": k, "filter": {...}}):

* RouterClient       -- persistent TCP connection pool to the C++ router
                        (local docker-compose stack).
* LambdaRouterClient -- synchronous lambda:Invoke of the router Lambda
                        (serverless deployment, scales to zero).

Both return a SearchOutcome and raise:
* RouterError       -- the router answered with an application error
                       (bad request, all shards failed). Not retried.
* ConnectionError   -- transport failure (connect/send/EOF). Retried once.
* TimeoutError      -- no answer in time. Retried once.
"""

import asyncio
import json
import struct
import logging
from typing import List, Optional, Dict, Any
from dataclasses import dataclass

from ..config import get_settings
from ..utils.retry import async_retry_with_backoff, get_circuit_breaker

logger = logging.getLogger(__name__)

MAX_FRAME_SIZE = 16 * 1024 * 1024


@dataclass
class SearchResult:
    id: str
    text: str
    score: float
    metadata: Dict[str, Any]


@dataclass
class SearchOutcome:
    results: List[SearchResult]
    partial: bool = False


class RouterError(Exception):
    """The router returned {"status": "error"}; retrying will not help."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _parse_search_response(response: Dict[str, Any]) -> SearchOutcome:
    if response.get("status") != "ok":
        raise RouterError(str(response.get("code", "UNKNOWN")), str(response.get("message", "")))
    results = [
        SearchResult(
            id=r["id"],
            text=r["text"],
            score=float(r["score"]),
            metadata=r.get("metadata") or {},
        )
        for r in response.get("results", [])
    ]
    return SearchOutcome(results=results, partial=bool(response.get("partial", False)))


def _search_payload(embedding: List[float], top_k: int, filter_metadata: Optional[Dict[str, Any]]) -> dict:
    return {"op": "search", "embedding": embedding, "top_k": top_k, "filter": filter_metadata or {}}


_router_circuit_breaker = get_circuit_breaker("router", "search")

_SEARCH_RETRY = dict(
    # One quick retry: under overload, retries multiply load, so keep it tight.
    max_retries=1,
    base_delay=0.05,
    max_delay=0.5,
    exponential_base=2.0,
    jitter=True,
    retryable_exceptions=(ConnectionError, TimeoutError),
    circuit_breaker=_router_circuit_breaker,
    component="router",
    operation="search",
)


# ---------------------------------------------------------------------------
# TCP backend (local stack)
# ---------------------------------------------------------------------------

class RouterConnection:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader = reader
        self.writer = writer
        self.last_used = asyncio.get_running_loop().time()

    def is_usable(self, max_idle: float) -> bool:
        if self.writer.is_closing() or self.reader.at_eof():
            return False
        return asyncio.get_running_loop().time() - self.last_used < max_idle

    async def send_frame(self, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.writer.write(struct.pack(">I", len(data)) + data)
        await self.writer.drain()

    async def read_frame(self) -> dict:
        try:
            header = await self.reader.readexactly(4)
            (length,) = struct.unpack(">I", header)
            if length > MAX_FRAME_SIZE:
                raise ConnectionError(f"Frame too large: {length}")
            data = await self.reader.readexactly(length)
        except asyncio.IncompleteReadError as e:
            raise ConnectionError("Router closed the connection") from e
        try:
            return json.loads(data.decode("utf-8"))
        except ValueError as e:
            raise ConnectionError(f"Malformed router frame: {e}") from e

    async def close(self) -> None:
        if not self.writer.is_closing():
            self.writer.close()
        try:
            await self.writer.wait_closed()
        except Exception:  # connection already broken
            pass


class RouterClient:
    """Pool of persistent TCP connections to the C++ router.

    Invariant: a connection returns to the pool only after a complete
    request/response round trip. Any timeout, cancellation or error discards
    it, because a late reply would otherwise be read by the *next* request and
    hand it another query's results.
    """

    def __init__(
        self,
        host: str,
        port: int,
        pool_size: int = 32,
        connect_timeout: float = 5.0,
        request_timeout: float = 10.0,
        acquire_timeout: float = 5.0,
        max_idle_seconds: float = 20.0,
    ):
        self.host = host
        self.port = port
        self.pool_size = pool_size
        self.connect_timeout = connect_timeout
        self.request_timeout = request_timeout
        self.acquire_timeout = acquire_timeout
        self.max_idle_seconds = max_idle_seconds
        self._idle: Optional[asyncio.Queue] = None
        self._slots: Optional[asyncio.Semaphore] = None
        self._closed = False

    async def initialize(self) -> None:
        if self._idle is None:
            self._idle = asyncio.Queue()
            self._slots = asyncio.Semaphore(self.pool_size)
            logger.info("Router TCP pool ready (max %d connections, lazy)", self.pool_size)

    @property
    def in_use_connections(self) -> int:
        """Connections currently checked out by in-flight requests."""
        if self._slots is None:
            return 0
        return self.pool_size - self._slots._value  # noqa: SLF001 - asyncio has no public getter

    @property
    def idle_connections(self) -> int:
        """Open connections waiting in the pool for reuse.

        A new connection is only opened when no idle one is available, so
        in_use + idle never exceeds pool_size.
        """
        return 0 if self._idle is None else self._idle.qsize()

    async def _connect(self) -> RouterConnection:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), timeout=self.connect_timeout
            )
        except asyncio.TimeoutError as e:
            raise ConnectionError(f"Timed out connecting to router {self.host}:{self.port}") from e
        except OSError as e:
            raise ConnectionError(f"Cannot connect to router {self.host}:{self.port}: {e}") from e
        return RouterConnection(reader, writer)

    async def _acquire(self) -> RouterConnection:
        if self._closed:
            raise ConnectionError("Router client is closed")
        await self.initialize()
        try:
            await asyncio.wait_for(self._slots.acquire(), timeout=self.acquire_timeout)
        except asyncio.TimeoutError as e:
            raise ConnectionError("Timed out waiting for a router connection") from e
        try:
            # Reuse an idle connection if it is still healthy and fresh.
            while not self._idle.empty():
                conn = self._idle.get_nowait()
                if conn.is_usable(self.max_idle_seconds):
                    return conn
                await conn.close()
            return await self._connect()
        except BaseException:
            self._slots.release()
            raise

    async def _release(self, conn: RouterConnection) -> None:
        conn.last_used = asyncio.get_running_loop().time()
        if self._closed:
            await conn.close()
        else:
            self._idle.put_nowait(conn)
        self._slots.release()

    async def _discard(self, conn: RouterConnection) -> None:
        await conn.close()
        self._slots.release()

    async def _round_trip(self, payload: dict) -> dict:
        conn = await self._acquire()
        clean = False
        try:
            await conn.send_frame(payload)
            response = await asyncio.wait_for(conn.read_frame(), timeout=self.request_timeout)
            clean = True
            return response
        except asyncio.TimeoutError as e:
            raise TimeoutError(f"Router did not answer within {self.request_timeout}s") from e
        except (OSError, ConnectionError) as e:
            raise ConnectionError(f"Router transport error: {e}") from e
        finally:
            # Shielded so cancellation (client disconnect) cannot skip cleanup.
            if clean:
                await asyncio.shield(self._release(conn))
            else:
                await asyncio.shield(self._discard(conn))

    @async_retry_with_backoff(**_SEARCH_RETRY)
    async def search(
        self,
        embedding: List[float],
        top_k: int = 10,
        filter_metadata: Optional[Dict[str, Any]] = None,
    ) -> SearchOutcome:
        response = await self._round_trip(_search_payload(embedding, top_k, filter_metadata))
        return _parse_search_response(response)

    async def health_check(self) -> bool:
        # The router answers a health op and then closes the socket, so use a
        # dedicated connection rather than one from the pool.
        try:
            conn = await self._connect()
        except ConnectionError:
            return False
        try:
            await conn.send_frame({"op": "health"})
            response = await asyncio.wait_for(conn.read_frame(), timeout=3.0)
            return bool(response.get("healthy", False))
        except Exception:
            return False
        finally:
            await conn.close()

    async def close(self) -> None:
        self._closed = True
        if self._idle is not None:
            while not self._idle.empty():
                await self._idle.get_nowait().close()
        logger.info("Router client pool closed")


# ---------------------------------------------------------------------------
# Lambda backend (serverless)
# ---------------------------------------------------------------------------

class LambdaRouterClient:
    """Invokes the router Lambda synchronously (RequestResponse)."""

    def __init__(
        self,
        function_name: str,
        region: str,
        timeout: float = 5.0,
        lambda_client=None,
        endpoint_url: str = "",
    ):
        if not function_name:
            raise ValueError("ROUTER_FUNCTION_NAME is required when SEARCH_BACKEND=lambda")
        self.function_name = function_name
        self.region = region
        self.timeout = timeout
        # Optional: a Lambda Runtime Interface Emulator URL for local parity
        # tests (the emulator's function name is always "function").
        self.endpoint_url = endpoint_url or None
        self._client = lambda_client

    async def initialize(self) -> None:
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "lambda",
                region_name=self.region,
                endpoint_url=self.endpoint_url,
                config=Config(
                    connect_timeout=2,
                    read_timeout=self.timeout,
                    retries={"total_max_attempts": 1},  # retries handled above
                    max_pool_connections=16,
                    tcp_keepalive=True,
                ),
            )
            logger.info("Router Lambda backend ready (%s)", self.function_name)

    def _invoke_sync(self, payload: dict) -> dict:
        from botocore.exceptions import (
            BotoCoreError,
            ClientError,
            ConnectTimeoutError,
            ReadTimeoutError,
        )

        try:
            resp = self._client.invoke(
                FunctionName=self.function_name,
                InvocationType="RequestResponse",
                Payload=json.dumps(payload).encode("utf-8"),
            )
        except (ReadTimeoutError, ConnectTimeoutError) as e:
            raise TimeoutError(f"Router Lambda timed out: {e}") from e
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in ("TooManyRequestsException", "ServiceException", "EC2ThrottledException"):
                raise ConnectionError(f"Router Lambda unavailable: {code}") from e
            raise RouterError("INVOKE_FAILED", str(e)) from e
        except BotoCoreError as e:
            raise ConnectionError(f"Router Lambda transport error: {e}") from e

        body = resp["Payload"].read()
        if resp.get("FunctionError"):
            raise ConnectionError(f"Router Lambda function error: {body[:200]!r}")
        try:
            return json.loads(body)
        except ValueError as e:
            raise ConnectionError(f"Malformed router Lambda response: {e}") from e

    @async_retry_with_backoff(**_SEARCH_RETRY)
    async def search(
        self,
        embedding: List[float],
        top_k: int = 10,
        filter_metadata: Optional[Dict[str, Any]] = None,
    ) -> SearchOutcome:
        await self.initialize()
        response = await asyncio.to_thread(self._invoke_sync, _search_payload(embedding, top_k, filter_metadata))
        return _parse_search_response(response)

    async def health_check(self) -> bool:
        try:
            await self.initialize()
            response = await asyncio.to_thread(self._invoke_sync, {"op": "health"})
            return bool(response.get("healthy", False))
        except Exception as e:
            logger.warning("Router Lambda health check failed: %s", e)
            return False

    async def close(self) -> None:
        return None


def build_search_backend():
    settings = get_settings()
    backend = settings.search_backend.lower()
    if backend == "lambda":
        return LambdaRouterClient(
            function_name=settings.router_function_name,
            region=settings.aws_region,
            timeout=settings.router_invoke_timeout,
            endpoint_url=settings.router_lambda_endpoint,
        )
    if backend == "tcp":
        return RouterClient(
            host=settings.router_host,
            port=settings.router_port,
            pool_size=settings.router_pool_size,
            request_timeout=settings.router_request_timeout,
            max_idle_seconds=settings.router_max_idle_seconds,
        )
    raise ValueError(f"Unknown SEARCH_BACKEND={settings.search_backend!r} (expected 'tcp' or 'lambda')")
