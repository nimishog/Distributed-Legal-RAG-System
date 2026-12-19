"""Per-user limits and the global LLM spend budget (services/usage_limits.py)."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from src.services.usage_limits import (
    LimitExceeded,
    UsageLimiter,
    client_id,
    cost_usd,
    record_usage,
    start_meter,
)

NOON = 1797681600  # 2026-12-19T12:00:00Z


def limiter(**kw):
    defaults = dict(enabled=True, user_per_hour=3, user_per_day=5, budget_day_usd=0.05,
                    budget_month_usd=1.0, estimate_usd=0.01, clock=lambda: NOON)
    defaults.update(kw)
    return UsageLimiter(**defaults)


@pytest.mark.asyncio
async def test_per_user_hourly_limit_then_retry_after_the_hour():
    lim = limiter(budget_day_usd=1.0)
    for _ in range(3):
        await lim.settle(await lim.reserve("u1"), [])
    with pytest.raises(LimitExceeded) as e:
        await lim.reserve("u1")
    assert e.value.kind == "user_hour"
    assert e.value.retry_after == 3600  # the clock is exactly on the hour
    await lim.reserve("u2")  # other users are unaffected


@pytest.mark.asyncio
async def test_daily_budget_is_a_hard_cap_across_users():
    lim = limiter(user_per_hour=100, user_per_day=100)  # $0.05/day, $0.01 reserved each
    for i in range(5):
        await lim.reserve(f"user{i}")
    with pytest.raises(LimitExceeded) as e:
        await lim.reserve("someone-else")
    assert e.value.kind == "budget_day"


@pytest.mark.asyncio
async def test_settling_replaces_the_estimate_with_the_real_cost():
    lim = limiter(user_per_hour=100, user_per_day=100, budget_day_usd=0.05)
    for i in range(5):
        r = await lim.reserve(f"u{i}")
        # 1,000 input + 100 output tokens at $1.50 / $7.50 per 1M = $0.00225
        assert await lim.settle(r, [(1000, 100)]) == pytest.approx(0.00225)
    await lim.reserve("u5")  # real spend so far is ~$0.011, well under $0.05


@pytest.mark.asyncio
async def test_monthly_budget_is_checked_too():
    lim = limiter(user_per_hour=100, user_per_day=100, budget_day_usd=5.0, budget_month_usd=0.02)
    await lim.reserve("a")
    await lim.reserve("b")
    with pytest.raises(LimitExceeded) as e:
        await lim.reserve("c")
    assert e.value.kind == "budget_month"
    assert e.value.retry_after == 12 * 86400 + 12 * 3600  # until 2027-01-01


@pytest.mark.asyncio
async def test_concurrent_requests_cannot_overshoot_the_budget():
    lim = limiter(user_per_hour=1000, user_per_day=1000, budget_day_usd=0.10)

    async def one(i):
        try:
            await lim.reserve(f"u{i}")
            return True
        except LimitExceeded:
            return False

    results = await asyncio.gather(*(one(i) for i in range(50)))
    assert sum(results) == 10  # $0.10 / $0.01


@pytest.mark.asyncio
async def test_disabled_limiter_allows_everything():
    lim = UsageLimiter(enabled=False)
    for _ in range(100):
        assert await lim.reserve("u") is None


def test_usage_counts_thinking_tokens_as_output():
    usage = start_meter()
    record_usage(SimpleNamespace(prompt_tokens=100, completion_tokens=10, total_tokens=610))
    record_usage(None)
    assert usage == [(100, 510)]  # 500 thinking tokens are billed as output
    assert cost_usd(usage, 1.5, 7.5) == pytest.approx((100 * 1.5 + 510 * 7.5) / 1e6)


def test_client_id_uses_the_aws_source_ip_not_x_forwarded_for():
    ctx = json.dumps({"http": {"sourceIp": "203.0.113.7"}})
    a = client_id({"x-amzn-request-context": ctx, "x-forwarded-for": "1.1.1.1"}, "10.0.0.1", "s")
    b = client_id({"x-amzn-request-context": ctx, "x-forwarded-for": "9.9.9.9"}, "10.0.0.1", "s")
    assert a == b  # a forged X-Forwarded-For does not change the identity
    assert client_id({}, "10.0.0.1", "s") != a  # local: the socket address
    assert "203.0.113.7" not in a  # only a salted hash is stored


class FakeDynamo:
    """Just enough of update_item (ADD with a <= condition) for the limiter."""

    def __init__(self):
        self.items = {}

    def update_item(self, **kw):
        from botocore.exceptions import ClientError

        pk = kw["Key"]["pk"]["S"]
        field = kw["ExpressionAttributeNames"]["#f"]
        values = kw["ExpressionAttributeValues"]
        current = self.items.get((pk, field))
        if "ConditionExpression" in kw and current is not None and current > int(values[":max"]["N"]):
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "UpdateItem")
        self.items[(pk, field)] = (current or 0) + int(values[":a"]["N"])


@pytest.mark.asyncio
async def test_dynamodb_path_uses_conditional_adds():
    fake = FakeDynamo()
    lim = limiter(table_name="t", dynamodb_client=fake, user_per_hour=2, budget_day_usd=1.0)
    await lim.settle(await lim.reserve("u"), [(1000, 100)])
    await lim.reserve("u")
    with pytest.raises(LimitExceeded):
        await lim.reserve("u")
    day = [v for (pk, f), v in fake.items.items() if "#spend#day#" in pk][0]
    assert day == 2250 + 10000  # settled first question + reservation of the second (micro-USD)


# -- endpoints --------------------------------------------------------------------

@pytest.fixture
def usage_limiter():
    return limiter(user_per_hour=1, user_per_day=1, budget_day_usd=1.0)


@pytest.mark.asyncio
async def test_ask_returns_429_with_retry_after_and_cache_hits_are_free(async_client):
    first = await async_client.post("/api/ask", json={"question": "What is theft?"})
    assert first.status_code == 200
    again = await async_client.post("/api/ask", json={"question": "What is theft?"})
    assert again.status_code == 200 and again.json()["cached"] is True  # not counted

    limited = await async_client.post("/api/ask", json={"question": "What is robbery?"})
    assert limited.status_code == 429
    assert "limit for this free demo" in limited.json()["detail"]
    assert int(limited.headers["Retry-After"]) > 0


@pytest.mark.asyncio
async def test_stream_reports_the_limit_as_an_error_event(async_client):
    await async_client.post("/api/ask", json={"question": "What is theft?"})
    r = await async_client.post("/api/ask/stream", json={"question": "What is fraud?"})
    body = r.text
    assert "event: error" in body and '"status":429' in body and '"retry_after":' in body


@pytest.mark.asyncio
async def test_status_reports_remaining_without_spending():
    lim = limiter(user_per_hour=3, user_per_day=5, budget_day_usd=1.0)
    await lim.reserve("u")
    s1 = await lim.status("u")
    s2 = await lim.status("u")
    assert s1 == s2  # reading does not count
    assert s1["hour"] == {"limit": 3, "used": 1, "resets_in": 3600}
    assert s1["day"]["used"] == 1 and s1["budget_open"] is True
    assert (await lim.status("other"))["hour"]["used"] == 0


@pytest.mark.asyncio
async def test_quota_endpoint(async_client):
    # This module's limiter allows 1 new question an hour.
    before = (await async_client.get("/api/quota")).json()
    assert before["enabled"] is True and before["hour"]["limit"] == 1 and before["hour"]["used"] == 0
    await async_client.post("/api/ask", json={"question": "What is theft?"})
    after = (await async_client.get("/api/quota")).json()
    assert after["hour"]["used"] == 1 and after["budget_open"] is True


@pytest.mark.asyncio
async def test_status_with_dynamodb_reads_counters():
    fake = FakeDynamo()

    def get_item(**kw):
        pk = kw["Key"]["pk"]["S"]
        f = kw["ExpressionAttributeNames"]["#f"]
        v = fake.items.get((pk, f))
        return {"Item": {f: {"N": str(v)}}} if v is not None else {}

    fake.get_item = get_item
    lim = limiter(table_name="t", dynamodb_client=fake, user_per_hour=5, budget_day_usd=1.0)
    await lim.reserve("u")
    await lim.reserve("u")
    assert (await lim.status("u"))["hour"]["used"] == 2


# -- failure handling and windows ----------------------------------------------------

class BrokenDynamo:
    def update_item(self, **kw):
        raise RuntimeError("DynamoDB unavailable")

    def get_item(self, **kw):
        raise RuntimeError("DynamoDB unavailable")


@pytest.mark.asyncio
async def test_limiter_fails_closed_when_counters_are_unavailable(test_app, async_client, mock_llm_client):
    from src.dependencies import get_usage_limiter

    broken = limiter(table_name="t", dynamodb_client=BrokenDynamo())
    test_app.dependency_overrides[get_usage_limiter] = lambda: broken
    r = await async_client.post("/api/ask", json={"question": "What is burglary?"})
    assert r.status_code == 503 and "paused" in r.json()["detail"]
    assert int(r.headers["Retry-After"]) == 30
    mock_llm_client.generate_answer.assert_not_called()  # no LLM spend
    s = await async_client.post("/api/ask/stream", json={"question": "What is arson?"})
    assert "event: error" in s.text and '"status":503' in s.text
    q = await async_client.get("/api/quota")
    assert q.status_code == 200 and q.json() == {"enabled": False}


@pytest.mark.asyncio
async def test_cached_answers_still_work_when_counters_are_down(test_app, async_client):
    from src.dependencies import get_usage_limiter

    first = await async_client.post("/api/ask", json={"question": "What is theft?"})
    assert first.status_code == 200
    test_app.dependency_overrides[get_usage_limiter] = lambda: limiter(table_name="t", dynamodb_client=BrokenDynamo())
    again = await async_client.post("/api/ask", json={"question": "What is theft?"})
    assert again.status_code == 200 and again.json()["cached"] is True


@pytest.mark.asyncio
async def test_a_new_month_and_day_start_with_fresh_budgets():
    now = {"t": 1798761599}  # 2026-12-31T23:59:59Z
    lim = limiter(user_per_hour=100, user_per_day=100, budget_day_usd=0.02, budget_month_usd=0.02,
                  clock=lambda: now["t"])
    await lim.reserve("a")
    await lim.reserve("b")
    with pytest.raises(LimitExceeded):
        await lim.reserve("c")
    now["t"] += 2  # 2027-01-01T00:00:01Z
    await lim.reserve("c")


@pytest.mark.asyncio
async def test_different_ips_have_separate_allowances():
    import json as _json

    lim = limiter(user_per_hour=1, budget_day_usd=1.0)
    ctx = lambda ip: {"x-amzn-request-context": _json.dumps({"http": {"sourceIp": ip}})}
    await lim.reserve(client_id(ctx("203.0.113.1"), "", "s"))
    await lim.reserve(client_id(ctx("203.0.113.2"), "", "s"))
    with pytest.raises(LimitExceeded):
        await lim.reserve(client_id(ctx("203.0.113.1"), "", "s"))



@pytest.mark.asyncio
async def test_a_refused_question_does_not_use_up_the_allowance():
    # The shared budget is full: the reader is refused, but keeps all 3 questions.
    lim = limiter(user_per_hour=3, user_per_day=5, budget_day_usd=0.01)
    await lim.reserve("someone-else")
    for _ in range(4):
        with pytest.raises(LimitExceeded) as e:
            await lim.reserve("reader")
        assert e.value.kind == "budget_day"
    assert (await lim.status("reader"))["hour"]["used"] == 0
    assert (await lim.status("reader"))["day"]["used"] == 0


@pytest.mark.asyncio
async def test_day_refusal_gives_back_the_hour():
    now = {"t": NOON}
    lim = limiter(user_per_hour=3, user_per_day=3, budget_day_usd=1.0, clock=lambda: now["t"])
    for _ in range(3):
        await lim.reserve("u")
    now["t"] += 3600  # a new hour, same day: the day limit refuses
    with pytest.raises(LimitExceeded) as e:
        await lim.reserve("u")
    assert e.value.kind == "user_day" and "today" in e.value.message
    assert (await lim.status("u"))["hour"]["used"] == 0
