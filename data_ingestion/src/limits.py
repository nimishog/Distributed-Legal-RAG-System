"""Shared ingestion size limit.

MAX_INGESTION_CHUNKS caps how many documents/chunks flow through the
pipeline. The default, 0, means "no limit": ingest the full corpus
(~4,900 legal-rag-bench passages), so the shards hold every passage the
retrieval benchmark (eval/retrieval_eval.py) can ask about. Set a positive
value only for quick experiments.
"""

import os
from typing import Optional, Sequence, TypeVar

T = TypeVar("T")


def max_chunks() -> Optional[int]:
    value = int(os.getenv("MAX_INGESTION_CHUNKS", "0") or "0")
    return value if value > 0 else None


def apply_limit(items: Sequence[T], limit: Optional[int]) -> Sequence[T]:
    return items if limit is None else items[:limit]


def describe(limit: Optional[int]) -> str:
    return "full corpus (no limit)" if limit is None else str(limit)
