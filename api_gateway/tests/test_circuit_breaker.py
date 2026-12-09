import asyncio

import pytest

from src.utils.retry import (
    CircuitBreaker,
    CircuitBreakerOpenError,
    CircuitState,
    async_retry_with_backoff,
)


def _open_breaker(**kwargs) -> CircuitBreaker:
    breaker = CircuitBreaker(failure_threshold=1, success_threshold=1, timeout=0.0, **kwargs)
    breaker.record_failure()
    return breaker


def test_half_open_admits_one_probe_at_a_time():
    breaker = _open_breaker()
    assert breaker.before_call() is True  # the probe
    assert breaker.before_call() is None  # everyone else is rejected
    breaker.end_probe()
    assert breaker.before_call() is True


def test_closed_circuit_admits_without_probe():
    breaker = CircuitBreaker()
    assert breaker.before_call() is False
    assert breaker.before_call() is False


@pytest.mark.asyncio
async def test_concurrent_calls_while_half_open_send_one_probe():
    breaker = _open_breaker()
    started = 0
    release = asyncio.Event()

    @async_retry_with_backoff(max_retries=0, circuit_breaker=breaker)
    async def call():
        nonlocal started
        started += 1
        await release.wait()
        return "ok"

    tasks = [asyncio.create_task(call()) for _ in range(5)]
    await asyncio.sleep(0)
    release.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)

    assert started == 1
    assert results.count("ok") == 1
    assert sum(isinstance(r, CircuitBreakerOpenError) for r in results) == 4
    assert breaker.get_state() == CircuitState.CLOSED


@pytest.mark.asyncio
async def test_probe_slot_is_released_on_non_retryable_error():
    breaker = _open_breaker()

    @async_retry_with_backoff(max_retries=0, circuit_breaker=breaker)
    async def call():
        raise ValueError("application error, not a transport failure")

    with pytest.raises(ValueError):
        await call()
    # Still half-open (no success or failure recorded), and the slot is free.
    assert breaker.before_call() is True
