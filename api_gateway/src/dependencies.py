import asyncio
from typing import Optional, Union

from .config import get_settings
from .services.answer_cache import AnswerCache
from .services.db_client import LambdaRouterClient, RouterClient, build_search_backend
from .services.llm_client import PROMPT_VERSION, LLMClient

SearchBackend = Union[RouterClient, LambdaRouterClient]

_router_client: Optional[SearchBackend] = None
_llm_client: Optional[LLMClient] = None
_semaphore: Optional[asyncio.Semaphore] = None
_answer_cache: Optional[AnswerCache] = None


def get_router_client() -> SearchBackend:
    """The configured search backend (TCP router pool or router Lambda)."""
    global _router_client
    if _router_client is None:
        _router_client = build_search_backend()
    return _router_client


def get_llm_client() -> LLMClient:
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient()
    return _llm_client


def get_semaphore() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        settings = get_settings()
        _semaphore = asyncio.Semaphore(settings.rate_limit_concurrent)
    return _semaphore


def get_answer_cache() -> AnswerCache:
    global _answer_cache
    if _answer_cache is None:
        s = get_settings()
        _answer_cache = AnswerCache(
            enabled=s.answer_cache.lower() != "off",
            table_name=s.answer_cache_table,
            ttl_seconds=s.answer_cache_ttl_seconds,
            lru_size=s.answer_cache_lru_size,
            # Anything that changes the answer belongs in the key namespace.
            namespace=f"{s.corpus_version}|{s.embedding_model}|{s.llm_mode}|{s.openai_model}|prompt{PROMPT_VERSION}",
            region=s.aws_region,
        )
    return _answer_cache
