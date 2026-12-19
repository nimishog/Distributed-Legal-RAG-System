"""Per-user rate limits and a global LLM spend budget for /api/ask.

The public demo must not spend more than a fixed amount on the LLM. Lambda
runs many gateway instances, so the counters live in DynamoDB (the answer
cache table, under their own key prefixes); without a table, e.g. in local
development, they live in process memory.

Per question, before any LLM call:
1. Per-user limits: new (uncached) questions per hour and per day, keyed by a
   salted hash of the client's IP. Raw IPs are never stored.
2. Global budget: an estimated cost is *reserved* against today's and this
   month's spend with conditional writes, so concurrent requests cannot
   overshoot the cap. After the answer, the reservation is settled with the
   real token cost (prompt tokens and output tokens, thinking included).

Cached answers and /api/search never reach this module: they cost no LLM
tokens. Spend is tracked in micro-dollars (integers).
"""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MICRO = 1_000_000


class LimitExceeded(Exception):
    """kind: user_hour | user_day | budget_day | budget_month."""

    def __init__(self, kind: str, message: str, retry_after: int):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retry_after = max(1, int(retry_after))


# -- token metering ------------------------------------------------------------

# Every LLM call made while answering one question records its usage here
# (condense, HyDE, answer, retries). Set per request by the ask endpoints.
_meter: ContextVar[Optional[List[Tuple[int, int]]]] = ContextVar("llm_usage_meter", default=None)


def start_meter() -> List[Tuple[int, int]]:
    usage: List[Tuple[int, int]] = []
    _meter.set(usage)
    return usage


def record_usage(usage) -> None:
    """Record one response's usage: (prompt tokens, output tokens). Output is
    total - prompt, so thinking tokens (billed as output) are included even
    when a provider leaves them out of completion_tokens."""
    meter = _meter.get()
    if meter is None or usage is None:
        return
    prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
    total = int(getattr(usage, "total_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", 0) or 0)
    meter.append((prompt, max(completion, total - prompt)))


def cost_usd(usage: List[Tuple[int, int]], price_in_per_mtok: float, price_out_per_mtok: float) -> float:
    prompt = sum(p for p, _ in usage)
    output = sum(o for _, o in usage)
    return (prompt * price_in_per_mtok + output * price_out_per_mtok) / 1_000_000


# -- client identity --------------------------------------------------------------

def client_id(headers, fallback_host: str, salt: str) -> str:
    """A salted hash of the caller's IP.

    On Lambda the Web Adapter passes the Function URL's request context in
    x-amzn-request-context, whose http.sourceIp is set by AWS and cannot be
    forged by the caller. Elsewhere (local stack) the socket address is used.
    X-Forwarded-For is deliberately not trusted: any client can set it.
    """
    ip = ""
    ctx = headers.get("x-amzn-request-context")
    if ctx:
        try:
            import json

            ip = json.loads(ctx).get("http", {}).get("sourceIp", "") or ""
        except (ValueError, AttributeError):
            ip = ""
    ip = ip or fallback_host or "unknown"
    return hashlib.sha256(f"{salt}|{ip}".encode()).hexdigest()[:24]


# -- windows ---------------------------------------------------------------------

def _windows(now: float) -> Dict[str, Tuple[str, int]]:
    """Window id and seconds until it ends, per window kind (UTC)."""
    t = datetime.fromtimestamp(now, tz=timezone.utc)
    hour_end = (int(now) // 3600 + 1) * 3600
    day_end = (int(now) // 86400 + 1) * 86400
    days_in_month = calendar.monthrange(t.year, t.month)[1]
    month_end = int(datetime(t.year, t.month, days_in_month, tzinfo=timezone.utc).timestamp()) + 86400
    return {
        "hour": (t.strftime("%Y%m%d%H"), hour_end - int(now)),
        "day": (t.strftime("%Y%m%d"), day_end - int(now)),
        "month": (t.strftime("%Y%m"), month_end - int(now)),
    }


@dataclass
class Reservation:
    reserved_micro: int
    day_key: str
    month_key: str
    usage: List[Tuple[int, int]] = field(default_factory=list)
    settled: bool = False


class UsageLimiter:
    def __init__(
        self,
        enabled: bool,
        table_name: str = "",
        region: str = "ap-south-1",
        namespace: str = "",
        user_per_hour: int = 6,
        user_per_day: int = 15,
        budget_day_usd: float = 0.10,
        budget_month_usd: float = 1.00,
        estimate_usd: float = 0.01,
        price_in_per_mtok: float = 1.50,
        price_out_per_mtok: float = 7.50,
        salt: str = "",
        dynamodb_client=None,
        clock=time.time,
    ):
        self.enabled = enabled
        self.table_name = table_name
        self.region = region
        self.namespace = namespace
        self.user_per_hour = user_per_hour
        self.user_per_day = user_per_day
        self.budget_day_micro = int(round(budget_day_usd * MICRO))
        self.budget_month_micro = int(round(budget_month_usd * MICRO))
        self.estimate_micro = int(round(estimate_usd * MICRO))
        self.price_in = price_in_per_mtok
        self.price_out = price_out_per_mtok
        self.salt = salt
        self._client = dynamodb_client
        self._clock = clock
        self._memory: Dict[str, int] = {}
        self._lock = asyncio.Lock()

    # -- storage -------------------------------------------------------------------

    def _dynamo(self):
        if self._client is None:
            import boto3

            self._client = boto3.client("dynamodb", region_name=self.region)
        return self._client

    def _pk(self, *parts: str) -> str:
        return "limit#" + "#".join((self.namespace, *parts))

    async def _add(self, pk: str, field_name: str, amount: int, ceiling: Optional[int], ttl: int) -> bool:
        """Atomically add `amount` unless the result would exceed `ceiling`.
        Returns False (and changes nothing) when it would."""
        if not self.table_name:
            async with self._lock:
                current = self._memory.get(f"{pk}|{field_name}", 0)
                if ceiling is not None and amount > 0 and current + amount > ceiling:
                    return False
                self._memory[f"{pk}|{field_name}"] = current + amount
                return True

        def call() -> bool:
            from botocore.exceptions import ClientError

            kwargs = dict(
                TableName=self.table_name,
                Key={"pk": {"S": pk}},
                UpdateExpression="ADD #f :a SET expires_at = if_not_exists(expires_at, :ttl)",
                ExpressionAttributeNames={"#f": field_name},
                ExpressionAttributeValues={":a": {"N": str(amount)}, ":ttl": {"N": str(ttl)}},
            )
            if ceiling is not None and amount > 0:
                kwargs["ConditionExpression"] = "attribute_not_exists(#f) OR #f <= :max"
                kwargs["ExpressionAttributeValues"][":max"] = {"N": str(ceiling - amount)}
            try:
                self._dynamo().update_item(**kwargs)
                return True
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                    return False
                raise

        return await asyncio.to_thread(call)

    # -- public API ----------------------------------------------------------------

    async def reserve(self, user: str) -> Optional[Reservation]:
        """Check the per-user limits and reserve the estimated cost.
        Raises LimitExceeded; returns None when limits are disabled."""
        if not self.enabled:
            return None
        now = self._clock()
        w = _windows(now)
        expiry = int(now) + 40 * 86400  # counters outlive their window, then expire (TTL)

        # Every counter taken here is given back if a later check refuses, so
        # a refused question never uses up the reader's allowance.
        taken = []  # (pk, field, amount)

        async def refuse(exc: LimitExceeded):
            for pk, field_name, amount in reversed(taken):
                await self._add(pk, field_name, -amount, None, expiry)
            raise exc

        period = {"hour": "this hour", "day": "today"}
        for kind, limit in (("hour", self.user_per_hour), ("day", self.user_per_day)):
            if limit <= 0:
                continue
            window, left = w[kind]
            pk = self._pk("user", user, kind, window)
            if not await self._add(pk, "n", 1, limit, expiry):
                await refuse(LimitExceeded(
                    f"user_{kind}",
                    f"You have asked {limit} new questions {period[kind]}, the limit for this free demo. "
                    "Questions others have already asked still answer instantly.",
                    left,
                ))
            taken.append((pk, "n", 1))

        day, day_left = w["day"]
        month, month_left = w["month"]
        est = self.estimate_micro
        day_pk = self._pk("spend", "day", day)
        if not await self._add(day_pk, "micro", est, self.budget_day_micro, expiry):
            await refuse(LimitExceeded(
                "budget_day",
                "The demo's AI budget for today is used up. Questions already asked still answer; "
                "new questions open again tomorrow (UTC).",
                day_left,
            ))
        taken.append((day_pk, "micro", est))
        if not await self._add(self._pk("spend", "month", month), "micro", est, self.budget_month_micro, expiry):
            await refuse(LimitExceeded(
                "budget_month",
                "The demo's AI budget for this month is used up. Questions already asked still answer; "
                "new questions open again next month.",
                month_left,
            ))
        return Reservation(reserved_micro=est, day_key=day, month_key=month)

    async def _get(self, pk: str, field_name: str) -> int:
        if not self.table_name:
            async with self._lock:
                return self._memory.get(f"{pk}|{field_name}", 0)

        def call() -> int:
            item = self._dynamo().get_item(
                TableName=self.table_name, Key={"pk": {"S": pk}}, ProjectionExpression="#f",
                ExpressionAttributeNames={"#f": field_name},
            ).get("Item") or {}
            return int(item.get(field_name, {}).get("N", "0"))

        return await asyncio.to_thread(call)

    async def status(self, user: str) -> dict:
        """This user's new-question allowance, without spending any of it.
        Lets the UI show "4 of 6 left this hour" before the limit is hit."""
        if not self.enabled:
            return {"enabled": False}
        w = _windows(self._clock())
        out = {"enabled": True}
        for kind, limit in (("hour", self.user_per_hour), ("day", self.user_per_day)):
            window, left = w[kind]
            used = await self._get(self._pk("user", user, kind, window), "n")
            out[kind] = {"limit": limit, "used": min(used, limit), "resets_in": left}
        day, day_left = w["day"]
        spent = await self._get(self._pk("spend", "day", day), "micro")
        # Whether today's shared budget can take another question.
        out["budget_open"] = spent + self.estimate_micro <= self.budget_day_micro
        out["budget_resets_in"] = day_left
        return out

    async def settle(self, reservation: Optional[Reservation], usage: List[Tuple[int, int]]) -> float:
        """Replace the reservation with the real cost. Returns that cost in USD."""
        if reservation is None or reservation.settled:
            return 0.0
        reservation.settled = True
        actual = cost_usd(usage, self.price_in, self.price_out)
        delta = int(round(actual * MICRO)) - reservation.reserved_micro
        if delta:
            expiry = int(self._clock()) + 40 * 86400
            try:
                await self._add(self._pk("spend", "day", reservation.day_key), "micro", delta, None, expiry)
                await self._add(self._pk("spend", "month", reservation.month_key), "micro", delta, None, expiry)
            except Exception as e:  # never fail an answer over accounting
                logger.warning(f"Could not settle LLM spend ({delta} micro-USD): {e}")
        return actual
