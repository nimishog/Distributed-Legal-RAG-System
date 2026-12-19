import asyncio
from typing import Optional, Union

from .config import get_settings
from .services.answer_cache import AnswerCache
import logging

from .services.client_rate_limit import ClientRateLimiter
from .services.usage_limits import UsageLimiter
from .services.db_client import LambdaRouterClient, RouterClient, build_search_backend
from .services.llm_client import PROMPT_VERSION, LLMClient

SearchBackend = Union[RouterClient, LambdaRouterClient]

_router_client: Optional[SearchBackend] = None
_llm_client: Optional[LLMClient] = None
_semaphore: Optional[asyncio.Semaphore] = None
_answer_cache: Optional[AnswerCache] = None
_usage_limiter: Optional[UsageLimiter] = None
_client_limiter: Optional[ClientRateLimiter] = None

logger = logging.getLogger(__name__)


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


def get_usage_limiter() -> UsageLimiter:
    """Per-user limits and the LLM spend budget (services/usage_limits.py).
    Off in mock mode: no LLM calls, nothing to spend."""
    global _usage_limiter
    if _usage_limiter is None:
        s = get_settings()
        _usage_limiter = UsageLimiter(
            enabled=s.usage_limits.lower() != "off" and s.llm_mode != "mock",
            table_name=s.usage_table or s.answer_cache_table,
            region=s.aws_region,
            # Fixed: limits and spend must not reset when the corpus changes.
            namespace="llm",
            user_per_hour=s.user_questions_per_hour,
            user_per_day=s.user_questions_per_day,
            budget_day_usd=s.llm_budget_daily_usd,
            budget_month_usd=s.llm_budget_monthly_usd,
            estimate_usd=s.llm_cost_estimate_usd,
            price_in_per_mtok=s.llm_price_input_per_mtok,
            price_out_per_mtok=s.llm_price_output_per_mtok,
            salt=resolve_usage_salt(s),
        )
    return _usage_limiter


def resolve_usage_salt(settings, ssm_client=None) -> str:
    """The salt for hashing client IPs: from SSM when configured (the
    deployed stack), else USAGE_SALT. If SSM cannot be read, the configured
    salt is used and an error logged: limits keep working either way."""
    name = settings.usage_salt_ssm_param
    if not name:
        return settings.usage_salt
    try:
        if ssm_client is None:
            import boto3

            ssm_client = boto3.client("ssm", region_name=settings.aws_region)
        value = ssm_client.get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
        if value:
            return value
        logger.error("Usage salt parameter %s is empty; using the configured salt", name)
    except Exception as e:
        logger.error(f"Could not read the usage salt from SSM ({name}); using the configured salt: {e}")
    return settings.usage_salt


def get_client_limiter() -> ClientRateLimiter:
    """Per-client requests per minute across /api (services/client_rate_limit.py)."""
    global _client_limiter
    if _client_limiter is None:
        _client_limiter = ClientRateLimiter(get_settings().client_requests_per_minute)
    return _client_limiter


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
