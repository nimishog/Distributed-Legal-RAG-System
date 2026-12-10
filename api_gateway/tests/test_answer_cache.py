import time

import pytest

from src.services.answer_cache import AnswerCache, normalise_question


class FakeDynamo:
    def __init__(self):
        self.items = {}
        self.fail = False

    def get_item(self, TableName, Key, ProjectionExpression):
        if self.fail:
            raise RuntimeError("dynamo down")
        item = self.items.get(Key["pk"]["S"])
        return {"Item": item} if item else {}

    def put_item(self, TableName, Item):
        if self.fail:
            raise RuntimeError("dynamo down")
        self.items[Item["pk"]["S"]] = Item


def test_normalise_question():
    assert normalise_question("  What IS\n a   contract? ") == "what is a contract?"


def test_key_depends_on_namespace_and_top_k():
    a = AnswerCache(namespace="v1")
    b = AnswerCache(namespace="v2")
    assert a.key("q", 5) != b.key("q", 5)
    assert a.key("q", 5) != a.key("q", 3)
    assert a.key("Q ", 5) == a.key("q", 5)


@pytest.mark.asyncio
async def test_lru_round_trip_and_eviction():
    cache = AnswerCache(lru_size=2)
    for i in range(3):
        await cache.put(f"k{i}", {"answer": i})
    assert await cache.get("k0") is None  # evicted
    assert (await cache.get("k2"))["answer"] == 2


@pytest.mark.asyncio
async def test_disabled_cache_is_a_no_op():
    cache = AnswerCache(enabled=False)
    await cache.put("k", {"answer": 1})
    assert await cache.get("k") is None


@pytest.mark.asyncio
async def test_dynamo_tier_shared_between_instances():
    dynamo = FakeDynamo()
    writer = AnswerCache(table_name="t", dynamodb_client=dynamo)
    reader = AnswerCache(table_name="t", dynamodb_client=dynamo)  # e.g. another Lambda instance
    await writer.put("k", {"answer": "shared"})
    assert (await reader.get("k"))["answer"] == "shared"


@pytest.mark.asyncio
async def test_expired_dynamo_items_are_ignored():
    dynamo = FakeDynamo()
    cache = AnswerCache(table_name="t", dynamodb_client=dynamo)
    dynamo.items["k"] = {
        "pk": {"S": "k"},
        "payload": {"S": '{"answer": "old"}'},
        "expires_at": {"N": str(int(time.time()) - 10)},
    }
    assert await cache.get("k") is None


@pytest.mark.asyncio
async def test_dynamo_failures_degrade_to_miss():
    dynamo = FakeDynamo()
    dynamo.fail = True
    cache = AnswerCache(table_name="t", dynamodb_client=dynamo)
    await cache.put("k", {"answer": 1})  # must not raise
    fresh = AnswerCache(table_name="t", dynamodb_client=dynamo)
    assert await fresh.get("k") is None  # must not raise


def test_cache_namespace_includes_the_prompt_version(monkeypatch):
    import src.dependencies as deps
    from src.services.llm_client import PROMPT_VERSION

    monkeypatch.setattr(deps, "_answer_cache", None)
    cache = deps.get_answer_cache()
    assert cache.namespace.endswith(f"|prompt{PROMPT_VERSION}")
    monkeypatch.setattr(deps, "_answer_cache", None)
