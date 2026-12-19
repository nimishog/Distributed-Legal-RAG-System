from pydantic_settings import BaseSettings
from pydantic import Field
from functools import lru_cache
from pathlib import Path


def read_secret(secret_name: str) -> str:
    """Read a secret from Docker secrets directory."""
    secret_path = Path(f"/run/secrets/{secret_name}")
    if secret_path.exists():
        return secret_path.read_text().strip()
    return ""


class Settings(BaseSettings):
    # --- Search backend -------------------------------------------------
    # "tcp":    C++ router over the length-prefixed TCP protocol (local stack)
    # "lambda": router Lambda via lambda:Invoke (serverless deployment)
    search_backend: str = Field(default="tcp", alias="SEARCH_BACKEND")

    router_host: str = Field(default="cpp_router", alias="ROUTER_HOST")
    router_port: int = Field(default=8080, alias="ROUTER_PORT")
    # Per uvicorn worker. Keep workers x pool below the router's worker
    # threads: every open connection pins one router thread.
    router_pool_size: int = Field(default=32, alias="ROUTER_POOL_SIZE")
    # Must be below the router's ROUTER_CLIENT_IDLE_TIMEOUT (30 s) so we never
    # reuse a connection the router already closed.
    router_max_idle_seconds: float = Field(default=20.0, alias="ROUTER_MAX_IDLE_SECONDS")
    router_request_timeout: float = Field(default=10.0, alias="ROUTER_REQUEST_TIMEOUT")

    router_function_name: str = Field(default="", alias="ROUTER_FUNCTION_NAME")
    router_invoke_timeout: float = Field(default=5.0, alias="ROUTER_INVOKE_TIMEOUT")
    # Local parity testing only: Lambda Runtime Interface Emulator URL.
    router_lambda_endpoint: str = Field(default="", alias="ROUTER_LAMBDA_ENDPOINT")
    aws_region: str = Field(default="ap-south-1", alias="AWS_REGION")

    # --- LLM --------------------------------------------------------------
    # The OPENAI_* names are kept for compatibility; they configure whichever
    # OpenAI-compatible provider LLM_BASE_URL points at (OpenAI by default).
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    # SSM SecureString holding the provider's key (serverless deployment).
    openai_api_key_ssm_param: str = Field(default="", alias="OPENAI_API_KEY_SSM_PARAM")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    openai_max_tokens: int = Field(default=500, alias="OPENAI_MAX_TOKENS")
    openai_temperature: float = Field(default=0.1, alias="OPENAI_TEMPERATURE")
    openai_timeout: float = Field(default=20.0, alias="OPENAI_TIMEOUT")

    llm_mode: str = Field(default="openai", alias="LLM_MODE")
    # Any OpenAI-compatible chat-completions endpoint. Empty = OpenAI itself.
    # Gemma 4 via the Gemini API:
    #   LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
    #   OPENAI_MODEL=gemma-4-26b-a4b-it (or gemma-4-31b-it)
    #   OPENAI_API_KEY=<Google AI Studio key>
    llm_base_url: str = Field(default="", alias="LLM_BASE_URL")

    # --- Answer cache -----------------------------------------------------
    answer_cache: str = Field(default="on", alias="ANSWER_CACHE")  # on | off
    answer_cache_table: str = Field(default="", alias="ANSWER_CACHE_TABLE")  # empty = in-process only
    answer_cache_ttl_seconds: int = Field(default=7 * 24 * 3600, alias="ANSWER_CACHE_TTL_SECONDS")
    answer_cache_lru_size: int = Field(default=1000, alias="ANSWER_CACHE_LRU_SIZE")

    # --- LLM spend limits (services/usage_limits.py) ------------------------
    # Only questions that reach the LLM count (cache hits and /api/search do
    # not). Counters live in USAGE_TABLE (default: the answer cache table), or
    # in memory without one. Prices default to Gemini 3.8 Flash's standard
    # rates from 2027-01-01 ($1.50 / $7.50 per 1M tokens, thinking billed as
    # output), so the budget holds when the introductory pricing ends.
    usage_limits: str = Field(default="on", alias="USAGE_LIMITS")  # on | off
    usage_table: str = Field(default="", alias="USAGE_TABLE")
    # Salt for hashing client IPs. The default is public (it is in this
    # repository), so deployments keep a random one in SSM Parameter Store
    # (SecureString), read once at startup; it takes precedence when set.
    usage_salt: str = Field(default="legal-rag", alias="USAGE_SALT")
    usage_salt_ssm_param: str = Field(default="", alias="USAGE_SALT_SSM_PARAM")
    # Requests per minute per client (salted IP) across /api, per instance;
    # 0 = off. Caps what one caller can cost; prod sets it, the local stack
    # and the load-test stack leave it off.
    client_requests_per_minute: int = Field(default=0, alias="CLIENT_REQUESTS_PER_MINUTE")
    user_questions_per_hour: int = Field(default=6, alias="USER_QUESTIONS_PER_HOUR")
    user_questions_per_day: int = Field(default=15, alias="USER_QUESTIONS_PER_DAY")
    llm_budget_monthly_usd: float = Field(default=1.00, alias="LLM_BUDGET_MONTHLY_USD")
    llm_budget_daily_usd: float = Field(default=0.10, alias="LLM_BUDGET_DAILY_USD")
    llm_cost_estimate_usd: float = Field(default=0.01, alias="LLM_COST_ESTIMATE_USD")
    llm_price_input_per_mtok: float = Field(default=1.50, alias="LLM_PRICE_INPUT_PER_MTOK")
    llm_price_output_per_mtok: float = Field(default=7.50, alias="LLM_PRICE_OUTPUT_PER_MTOK")
    corpus_version: str = Field(default="local", alias="CORPUS_VERSION")

    # --- Server -------------------------------------------------------------
    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    embedding_model: str = Field(
        default="snowflake/snowflake-arctic-embed-s",
        alias="EMBEDDING_MODEL"
    )
    # cpu | cuda (cuda needs the GPU image, api_gateway/Dockerfile.gpu).
    embedding_device: str = Field(default="cpu", alias="EMBEDDING_DEVICE")
    # /api/ask only: hyde = the LLM writes a hypothetical answering passage
    # that is searched together with the question (+1 short LLM call);
    # none = search the question alone. /api/search never expands.
    query_expansion: str = Field(default="hyde", alias="QUERY_EXPANSION")
    # Micro-batch concurrent query embeddings (see services/embedding_batcher.py).
    embedding_batching: str = Field(default="off", alias="EMBEDDING_BATCHING")  # on | off
    embedding_max_batch: int = Field(default=32, alias="EMBEDDING_MAX_BATCH")
    embedding_max_wait_ms: float = Field(default=2.0, alias="EMBEDDING_MAX_WAIT_MS")

    # Max concurrent /api/ask requests doing embed+search+LLM per worker.
    rate_limit_concurrent: int = Field(default=64, alias="RATE_LIMIT_CONCURRENT")
    # How long a request may wait for a slot before failing fast with 503.
    queue_timeout_seconds: float = Field(default=5.0, alias="QUEUE_TIMEOUT_SECONDS")
    # How long a backend health result is reused by /health.
    health_cache_seconds: float = Field(default=10.0, alias="HEALTH_CACHE_SECONDS")

    # "app": FastAPI CORSMiddleware (local). "none": CORS is handled in front
    # of the app (Lambda Function URL CORS config) -- enabling both would send
    # duplicate Access-Control-* headers, which browsers reject.
    cors_mode: str = Field(default="app", alias="CORS_MODE")
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "https://distributed-legal-rag.vercel.app"],
        alias="CORS_ORIGINS"
    )
    cors_allow_credentials: bool = Field(default=False, alias="CORS_ALLOW_CREDENTIALS")
    cors_origin_regex: str = Field(default="", alias="CORS_ORIGIN_REGEX")

    expose_system_health: bool = Field(default=True, alias="EXPOSE_SYSTEM_HEALTH")

    api_key: str = Field(default="", alias="API_KEY")

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = False
        extra = "ignore"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    # Override with Docker secrets if available
    if not settings.openai_api_key:
        settings.openai_api_key = read_secret("openai_api_key")
    if not settings.api_key:
        settings.api_key = read_secret("api_key")
    return settings
