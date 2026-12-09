import time
import random
import logging
import asyncio
from typing import Callable, Any, Tuple, Type, Optional
from functools import wraps
from dataclasses import dataclass, field
from enum import Enum
from threading import Lock

from prometheus_client import Counter, Histogram, Gauge

logger = logging.getLogger(__name__)


RETRY_ATTEMPTS = Counter(
    'retry_attempts_total',
    'Total number of retry attempts',
    ['component', 'operation', 'result']
)

RETRY_DELAY = Histogram(
    'retry_delay_seconds',
    'Delay between retry attempts',
    ['component', 'operation']
)

CIRCUIT_BREAKER_STATE = Gauge(
    'circuit_breaker_state',
    'Circuit breaker state (0=closed, 1=open, 2=half-open)',
    ['component', 'operation'],
    # Each uvicorn worker has its own breaker; in multiprocess mode report
    # the worst state across workers. Ignored when multiprocess mode is off.
    multiprocess_mode='max',
)

CIRCUIT_BREAKER_FAILURES = Counter(
    'circuit_breaker_failures_total',
    'Total failures counted by circuit breaker',
    ['component', 'operation']
)


class CircuitState(Enum):
    CLOSED = 0
    OPEN = 1
    HALF_OPEN = 2


@dataclass
class CircuitBreaker:
    """Thread-safe circuit breaker usable from sync and async code paths."""

    failure_threshold: int = 5
    success_threshold: int = 2
    timeout: float = 30.0
    # Trial calls allowed at once while HALF_OPEN. The rest are rejected, so
    # a recovering dependency gets one probe instead of the full backlog.
    half_open_max_probes: int = 1
    _state: CircuitState = field(default=CircuitState.CLOSED, init=False)
    _failure_count: int = field(default=0, init=False)
    _success_count: int = field(default=0, init=False)
    _last_failure_time: float = field(default=0, init=False)
    _probes_in_flight: int = field(default=0, init=False)
    _lock: Lock = field(default_factory=Lock, init=False)

    def _refresh_locked(self) -> None:
        if self._state == CircuitState.OPEN and time.time() - self._last_failure_time >= self.timeout:
            self._state = CircuitState.HALF_OPEN
            self._success_count = 0
            self._probes_in_flight = 0
            logger.info("Circuit breaker transitioning to HALF_OPEN")

    def get_state(self) -> CircuitState:
        with self._lock:
            self._refresh_locked()
            return self._state

    def before_call(self) -> Optional[bool]:
        """Admit a call. None = rejected; True = admitted as a half-open probe
        (the caller must call end_probe() when it finishes); False = admitted
        normally (circuit closed)."""
        with self._lock:
            self._refresh_locked()
            if self._state == CircuitState.OPEN:
                return None
            if self._state == CircuitState.HALF_OPEN:
                if self._probes_in_flight >= self.half_open_max_probes:
                    return None
                self._probes_in_flight += 1
                return True
            return False

    def end_probe(self) -> None:
        with self._lock:
            if self._probes_in_flight > 0:
                self._probes_in_flight -= 1

    def record_success(self):
        with self._lock:
            if self._state == CircuitState.HALF_OPEN:
                self._success_count += 1
                if self._success_count >= self.success_threshold:
                    self._state = CircuitState.CLOSED
                    self._failure_count = 0
                    logger.info(f"Circuit breaker CLOSED after {self._success_count} successes")
            elif self._state == CircuitState.CLOSED:
                self._failure_count = 0

    def record_failure(self):
        with self._lock:
            self._failure_count += 1
            self._last_failure_time = time.time()
            if self._state == CircuitState.HALF_OPEN:
                self._state = CircuitState.OPEN
                logger.warning("Circuit breaker OPENED after half-open failure")
            elif self._state == CircuitState.CLOSED and self._failure_count >= self.failure_threshold:
                self._state = CircuitState.OPEN
                logger.warning(f"Circuit breaker OPENED after {self._failure_count} failures")

    def is_available(self) -> bool:
        return self.get_state() != CircuitState.OPEN


class CircuitBreakerOpenError(Exception):
    def __init__(self, component: str, operation: str):
        self.component = component
        self.operation = operation
        super().__init__(f"Circuit breaker OPEN for {component}.{operation}")


def calculate_backoff(
    attempt: int,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    exponential_base: float = 2.0,
    jitter: bool = True,
) -> float:
    delay = min(base_delay * (exponential_base ** attempt), max_delay)
    if jitter:
        delay *= (0.5 + random.random())
    return delay


def _observe_state(component: str, operation: str, breaker: Optional[CircuitBreaker]):
    if breaker is None:
        return
    CIRCUIT_BREAKER_STATE.labels(component=component, operation=operation).set(
        breaker.get_state().value
    )


def retry_with_backoff(
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    exponential_base: float = 2.0,
    jitter: bool = True,
    retryable_exceptions: Tuple[Type[Exception], ...] = (
        ConnectionError,
        TimeoutError,
        OSError,
        IOError,
    ),
    circuit_breaker: Optional[CircuitBreaker] = None,
    component: str = "unknown",
    operation: str = "unknown",
):
    """Synchronous retry decorator with a thread-safe circuit breaker."""
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs) -> Any:
            last_exception = None

            for attempt in range(max_retries + 1):
                probe = circuit_breaker.before_call() if circuit_breaker else False
                if probe is None:
                    _observe_state(component, operation, circuit_breaker)
                    raise CircuitBreakerOpenError(component, operation)

                try:
                    result = func(*args, **kwargs)
                    if circuit_breaker:
                        circuit_breaker.record_success()
                        _observe_state(component, operation, circuit_breaker)
                    if attempt > 0:
                        RETRY_ATTEMPTS.labels(
                            component=component, operation=operation, result="success"
                        ).inc()
                    return result

                except retryable_exceptions as e:
                    last_exception = e
                    if circuit_breaker:
                        circuit_breaker.record_failure()
                        CIRCUIT_BREAKER_FAILURES.labels(
                            component=component, operation=operation
                        ).inc()
                        _observe_state(component, operation, circuit_breaker)

                    if attempt < max_retries:
                        delay = calculate_backoff(
                            attempt, base_delay, max_delay, exponential_base, jitter
                        )
                        logger.warning(
                            f"Retry {attempt + 1}/{max_retries} for {component}.{operation} "
                            f"after {delay:.2f}s: {e}"
                        )
                        RETRY_ATTEMPTS.labels(
                            component=component, operation=operation, result="retry"
                        ).inc()
                        RETRY_DELAY.labels(
                            component=component, operation=operation
                        ).observe(delay)
                        time.sleep(delay)
                    else:
                        logger.error(
                            f"All retries exhausted for {component}.{operation}: {e}"
                        )
                        RETRY_ATTEMPTS.labels(
                            component=component, operation=operation, result="failed"
                        ).inc()
                finally:
                    if probe:
                        circuit_breaker.end_probe()

            raise last_exception

        return wrapper
    return decorator


def async_retry_with_backoff(
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    exponential_base: float = 2.0,
    jitter: bool = True,
    retryable_exceptions: Tuple[Type[Exception], ...] = (
        ConnectionError,
        TimeoutError,
        OSError,
        IOError,
    ),
    circuit_breaker: Optional[CircuitBreaker] = None,
    component: str = "unknown",
    operation: str = "unknown",
):
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs) -> Any:
            last_exception = None

            for attempt in range(max_retries + 1):
                probe = circuit_breaker.before_call() if circuit_breaker else False
                if probe is None:
                    _observe_state(component, operation, circuit_breaker)
                    raise CircuitBreakerOpenError(component, operation)

                try:
                    result = await func(*args, **kwargs)
                    if circuit_breaker:
                        circuit_breaker.record_success()
                        _observe_state(component, operation, circuit_breaker)
                    if attempt > 0:
                        RETRY_ATTEMPTS.labels(
                            component=component, operation=operation, result="success"
                        ).inc()
                    return result

                except retryable_exceptions as e:
                    last_exception = e
                    if circuit_breaker:
                        circuit_breaker.record_failure()
                        CIRCUIT_BREAKER_FAILURES.labels(
                            component=component, operation=operation
                        ).inc()
                        _observe_state(component, operation, circuit_breaker)

                    if attempt < max_retries:
                        delay = calculate_backoff(
                            attempt, base_delay, max_delay, exponential_base, jitter
                        )
                        logger.warning(
                            f"Retry {attempt + 1}/{max_retries} for {component}.{operation} "
                            f"after {delay:.2f}s: {e}"
                        )
                        RETRY_ATTEMPTS.labels(
                            component=component, operation=operation, result="retry"
                        ).inc()
                        RETRY_DELAY.labels(
                            component=component, operation=operation
                        ).observe(delay)
                        await asyncio.sleep(delay)
                    else:
                        logger.error(
                            f"All retries exhausted for {component}.{operation}: {e}"
                        )
                        RETRY_ATTEMPTS.labels(
                            component=component, operation=operation, result="failed"
                        ).inc()
                        raise last_exception
                finally:
                    if probe:
                        circuit_breaker.end_probe()

        return wrapper
    return decorator


def get_circuit_breaker(component: str, operation: str) -> CircuitBreaker:
    key = f"{component}.{operation}"
    if not hasattr(get_circuit_breaker, '_breakers'):
        get_circuit_breaker._breakers = {}
    if key not in get_circuit_breaker._breakers:
        get_circuit_breaker._breakers[key] = CircuitBreaker()
    return get_circuit_breaker._breakers[key]
