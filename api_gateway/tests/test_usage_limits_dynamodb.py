"""The LLM budget against a real DynamoDB table, under real concurrency.

Opt-in (needs AWS credentials): set LIMITS_IT_TABLE to the answer-cache table,
e.g.
  LIMITS_IT_TABLE=$(aws cloudformation describe-stack-resource --stack-name legal-rag-prod \\
      --logical-resource-id AnswerCacheTable --query StackResourceDetail.PhysicalResourceId --output text) \\
  python -m pytest tests/test_usage_limits_dynamodb.py -q

Each run uses its own namespace, so production counters are never touched,
and deletes the items it wrote. No LLM is called.
"""

import asyncio
import os
import uuid

import pytest

from src.services.usage_limits import LimitExceeded, UsageLimiter

TABLE = os.getenv("LIMITS_IT_TABLE", "")
REGION = os.getenv("AWS_REGION", "ap-south-1")
pytestmark = pytest.mark.skipif(not TABLE, reason="set LIMITS_IT_TABLE to run against real DynamoDB")


@pytest.fixture
def namespaced():
    """Limiters sharing a fresh namespace; their items are deleted afterwards."""
    import boto3

    client = boto3.client("dynamodb", region_name=REGION)
    namespace = f"it-{uuid.uuid4().hex[:10]}"
    yield lambda **kw: UsageLimiter(enabled=True, table_name=TABLE, region=REGION, namespace=namespace,
                                    dynamodb_client=client, **kw)
    prefix = f"limit#{namespace}#"
    pages = client.get_paginator("scan").paginate(
        TableName=TABLE, FilterExpression="begins_with(pk, :p)",
        ExpressionAttributeValues={":p": {"S": prefix}}, ProjectionExpression="pk",
    )
    for page in pages:
        for item in page["Items"]:
            client.delete_item(TableName=TABLE, Key={"pk": item["pk"]})


@pytest.mark.asyncio
async def test_budget_cannot_be_overshot_by_concurrent_requests(namespaced):
    # 60 simultaneous questions from 60 users against a $0.10 day: exactly 10
    # $0.01 reservations may succeed, however the writes interleave.
    lim = namespaced(user_per_hour=100, user_per_day=100, budget_day_usd=0.10, budget_month_usd=1.0,
                     estimate_usd=0.01)

    async def one(i):
        try:
            await lim.reserve(f"user-{i}")
            return True
        except LimitExceeded:
            return False

    results = await asyncio.gather(*(one(i) for i in range(60)))
    assert sum(results) == 10


@pytest.mark.asyncio
async def test_per_user_limit_holds_under_concurrency(namespaced):
    lim = namespaced(user_per_hour=6, user_per_day=15, budget_day_usd=5.0, budget_month_usd=5.0)

    async def one():
        try:
            await lim.reserve("same-user")
            return True
        except LimitExceeded:
            return False

    results = await asyncio.gather(*(one() for _ in range(25)))
    assert sum(results) == 6
    assert (await lim.status("same-user"))["hour"]["used"] == 6


@pytest.mark.asyncio
async def test_settling_releases_unused_budget(namespaced):
    # $0.025 a day, $0.01 reserved each: two fit ($0.02), a third would not.
    lim = namespaced(user_per_hour=100, user_per_day=100, budget_day_usd=0.025, budget_month_usd=1.0,
                     estimate_usd=0.01)
    r1 = await lim.reserve("a")
    await lim.reserve("b")
    with pytest.raises(LimitExceeded):
        await lim.reserve("c")
    # The first question really cost $0.00225: settling frees $0.00775, so
    # spend is $0.01225 and a third $0.01 reservation now fits ($0.02225).
    await lim.settle(r1, [(1000, 100)])
    await lim.reserve("c")
    with pytest.raises(LimitExceeded):
        await lim.reserve("d")


@pytest.mark.asyncio
async def test_refusals_roll_back_on_real_dynamodb(namespaced):
    lim = namespaced(user_per_hour=6, user_per_day=15, budget_day_usd=0.01, budget_month_usd=1.0, estimate_usd=0.01)
    await lim.reserve("first")
    for _ in range(3):
        with pytest.raises(LimitExceeded):
            await lim.reserve("second")
    s = await lim.status("second")
    assert s["hour"]["used"] == 0 and s["day"]["used"] == 0
