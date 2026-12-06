"""Answer cache: skip embedding, search and the LLM for repeated questions.

Two tiers:
1. In-process LRU (per Lambda instance / uvicorn worker) -- free, ~0 ms.
2. DynamoDB (on-demand, TTL) -- shared by every instance; scales to zero.

The key covers everything that changes the answer: the normalised question,
top_k, the corpus version, the LLM model and mode. Publishing a new corpus
version therefore invalidates the cache without any explicit purge.

The cache is best effort: any cache error is logged and the request proceeds
as a miss. Partial answers (a shard was unreachable) are never cached.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
from collections import OrderedDict
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_WHITESPACE = re.compile(r"\s+")


def normalise_question(question: str) -> str:
    return _WHITESPACE.sub(" ", question.strip().lower())


class AnswerCache:
    def __init__(
        self,
        enabled: bool = True,
        table_name: str = "",
        ttl_seconds: int = 7 * 24 * 3600,
        lru_size: int = 1000,
        namespace: str = "",
        region: str = "ap-south-1",
        dynamodb_client=None,
    ):
        self.enabled = enabled
        self.table_name = table_name
        self.ttl_seconds = ttl_seconds
        self.lru_size = lru_size
        self.namespace = namespace
        self.region = region
        self._client = dynamodb_client
        self._lru: "OrderedDict[str, tuple[float, Dict[str, Any]]]" = OrderedDict()

    def key(self, question: str, top_k: int) -> str:
        raw = f"{self.namespace}|{top_k}|{normalise_question(question)}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    # -- LRU -------------------------------------------------------------

    def _lru_get(self, key: str) -> Optional[Dict[str, Any]]:
        entry = self._lru.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= time.time():
            del self._lru[key]
            return None
        self._lru.move_to_end(key)
        return value

    def _lru_put(self, key: str, value: Dict[str, Any], expires_at: float) -> None:
        self._lru[key] = (expires_at, value)
        self._lru.move_to_end(key)
        while len(self._lru) > self.lru_size:
            self._lru.popitem(last=False)

    # -- DynamoDB ----------------------------------------------------------

    def _dynamo(self):
        if self._client is None:
            import boto3
            from botocore.config import Config

            self._client = boto3.client(
                "dynamodb",
                region_name=self.region,
                config=Config(connect_timeout=1, read_timeout=1, retries={"total_max_attempts": 1}),
            )
        return self._client

    def _dynamo_get(self, key: str) -> Optional[tuple[float, Dict[str, Any]]]:
        resp = self._dynamo().get_item(
            TableName=self.table_name,
            Key={"pk": {"S": key}},
            ProjectionExpression="payload, expires_at",
        )
        item = resp.get("Item")
        if not item:
            return None
        expires_at = float(item["expires_at"]["N"])
        # DynamoDB deletes expired items lazily; enforce the TTL ourselves.
        if expires_at <= time.time():
            return None
        return expires_at, json.loads(item["payload"]["S"])

    def _dynamo_put(self, key: str, value: Dict[str, Any], expires_at: float) -> None:
        self._dynamo().put_item(
            TableName=self.table_name,
            Item={
                "pk": {"S": key},
                "payload": {"S": json.dumps(value, separators=(",", ":"))},
                "expires_at": {"N": str(int(expires_at))},
            },
        )

    # -- public API ----------------------------------------------------------

    async def get(self, key: str) -> Optional[Dict[str, Any]]:
        if not self.enabled:
            return None
        value = self._lru_get(key)
        if value is not None:
            return value
        if not self.table_name:
            return None
        try:
            found = await asyncio.to_thread(self._dynamo_get, key)
        except Exception as e:
            logger.warning("Answer cache read failed (treating as miss): %s", e)
            return None
        if found is None:
            return None
        expires_at, value = found
        self._lru_put(key, value, expires_at)
        return value

    async def put(self, key: str, value: Dict[str, Any]) -> None:
        if not self.enabled:
            return
        expires_at = time.time() + self.ttl_seconds
        self._lru_put(key, value, expires_at)
        if not self.table_name:
            return
        try:
            await asyncio.to_thread(self._dynamo_put, key, value, expires_at)
        except Exception as e:
            logger.warning("Answer cache write failed (ignored): %s", e)
