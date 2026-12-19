"""Per-client request limit for the public API.

The answer cache and /api/search cost no LLM tokens, so the LLM budget
(usage_limits.py) does not cover them, but every request still runs (and is
billed as) Lambda time. This caps what a single caller can spend: at most N
requests per sliding minute per client (salted IP hash), counted in process.

In-process is enough here: production reserves a small, fixed number of
gateway instances, so one caller cannot spread across many counters; the
reservation itself bounds a distributed caller.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict, deque
from typing import Deque, Optional

WINDOW_SECONDS = 60.0
# Clients remembered per instance; the least recently seen are forgotten first.
MAX_CLIENTS = 10_000


class ClientRateLimiter:
    def __init__(self, per_minute: int, clock=time.monotonic):
        self.per_minute = per_minute
        self._clock = clock
        self._hits: "OrderedDict[str, Deque[float]]" = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self.per_minute > 0

    def check(self, client: str) -> Optional[int]:
        """Count one request. Returns None if allowed, else the seconds to
        wait before the next one would be."""
        if not self.enabled:
            return None
        now = self._clock()
        hits = self._hits.get(client)
        if hits is None:
            hits = deque()
            self._hits[client] = hits
            if len(self._hits) > MAX_CLIENTS:
                self._hits.popitem(last=False)
        else:
            self._hits.move_to_end(client)
        while hits and now - hits[0] >= WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return max(1, math.ceil(WINDOW_SECONDS - (now - hits[0])))
        hits.append(now)
        return None
