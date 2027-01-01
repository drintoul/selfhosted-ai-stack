import ipaddress
from urllib.parse import urlsplit

import re

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Required runtime configuration.

    Every setting is intentionally required. Missing or malformed environment
    values fail startup instead of silently selecting a fallback.
    """

    model_config = SettingsConfigDict(extra="ignore")

    harness_host: str
    harness_container_port: int
    harness_log_level: str
    harness_correlation_id_header: str
    policy_max_steps: int
    policy_wall_clock_timeout_ms: int
    policy_crawl_cap: int
    inference_base_url: str
    inference_router_model: str
    inference_synthesizer_model: str
    inference_embeddings_model: str
    inference_embedding_num_threads: int
    inference_connect_timeout_ms: int
    inference_read_timeout_ms: int
    inference_write_timeout_ms: int
    inference_pool_timeout_ms: int
    inference_max_retries: int
    inference_retry_backoff_ms: int
    inference_keep_alive: str
    searxng_base_url: str
    searxng_connect_timeout_ms: int
    searxng_read_timeout_ms: int
    searxng_write_timeout_ms: int
    searxng_pool_timeout_ms: int
    searxng_max_retries: int
    searxng_retry_backoff_ms: int
    firecrawl_base_url: str
    firecrawl_token: str
    firecrawl_connect_timeout_ms: int
    firecrawl_read_timeout_ms: int
    firecrawl_write_timeout_ms: int
    firecrawl_pool_timeout_ms: int
    firecrawl_max_retries: int
    firecrawl_retry_backoff_ms: int
    firecrawl_crawl_poll_interval_ms: int
    playwright_base_url: str
    playwright_connect_timeout_ms: int
    playwright_read_timeout_ms: int
    playwright_write_timeout_ms: int
    playwright_pool_timeout_ms: int
    playwright_max_retries: int
    playwright_retry_backoff_ms: int
    postgres_host: str
    postgres_port: int
    postgres_db: str
    postgres_user: str
    postgres_password: str
    postgres_sslmode: str
    postgres_connect_timeout_ms: int
    postgres_pool_min_size: int
    postgres_pool_max_size: int
    postgres_pool_timeout_ms: int
    postgres_application_name: str
    qdrant_base_url: str
    qdrant_api_key: str
    qdrant_collection: str
    rag_rerank_enabled: bool = True
    rag_rerank_model: str = "Xenova/ms-marco-MiniLM-L-6-v2"
    rag_rerank_candidate_multiplier: int = 4
    qdrant_distance: str
    qdrant_connect_timeout_ms: int
    qdrant_read_timeout_ms: int
    qdrant_write_timeout_ms: int
    qdrant_pool_timeout_ms: int
    qdrant_max_retries: int
    qdrant_retry_backoff_ms: int
    rag_max_source_chars: int
    rag_chunk_chars: int
    rag_chunk_overlap_chars: int
    rag_max_chunks: int
    rag_scrape_timeout_ms: int
    rag_browser_timeout_ms: int
    rag_browser_wait_after_load_ms: int
    smoke_rag_limit: int
    smoke_rag_score_threshold: float
    smoke_max_loops: int
    langfuse_base_url: str
    langfuse_public_key: str
    langfuse_secret_key: str
    langfuse_emit_timeout_ms: int
    runs_max_concurrent: int
    runs_default_max_steps: int
    runs_default_wall_clock_ms: int
    runs_max_steps_cap: int
    runs_wall_clock_cap_ms: int

    @field_validator("harness_host")
    @classmethod
    def host_must_be_ip_literal(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError("HARNESS_HOST must be an IP literal") from exc
        return value

    @field_validator("harness_container_port")
    @classmethod
    def port_must_be_valid(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("HARNESS_CONTAINER_PORT must be between 1 and 65535")
        return value

    @field_validator("harness_log_level")
    @classmethod
    def log_level_must_be_known(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if value not in allowed:
            raise ValueError(f"HARNESS_LOG_LEVEL must be one of {sorted(allowed)}")
        return value

    @field_validator("harness_correlation_id_header")
    @classmethod
    def header_must_be_token(cls, value: str) -> str:
        separators = '()<>@,;:\\"/[]?={} \t'
        if not value or any(char in separators or ord(char) < 33 or ord(char) > 126 for char in value):
            raise ValueError("HARNESS_CORRELATION_ID_HEADER must be a valid HTTP header name")
        return value

    @field_validator("policy_max_steps", "policy_wall_clock_timeout_ms", "policy_crawl_cap")
    @classmethod
    def budget_values_must_be_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("policy budget values must be positive")
        return value

    @field_validator("inference_base_url")
    @classmethod
    def inference_base_url_must_be_absolute(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            parts.port
        except ValueError as exc:
            raise ValueError("INFERENCE_BASE_URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("INFERENCE_BASE_URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("INFERENCE_BASE_URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("INFERENCE_BASE_URL must not contain a query string or fragment")
        return value

    @field_validator("inference_router_model", "inference_synthesizer_model", "inference_embeddings_model")
    @classmethod
    def inference_models_must_be_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("inference model names must be non-empty")
        return value

    @field_validator("inference_embedding_num_threads")
    @classmethod
    def inference_embedding_threads_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 128:
            raise ValueError("INFERENCE_EMBEDDING_NUM_THREADS must be between 1 and 128")
        return value

    @field_validator(
        "inference_connect_timeout_ms",
        "inference_read_timeout_ms",
        "inference_write_timeout_ms",
        "inference_pool_timeout_ms",
    )
    @classmethod
    def inference_timeouts_must_be_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("inference timeout values must be positive")
        return value

    @field_validator("inference_max_retries")
    @classmethod
    def inference_retries_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("INFERENCE_MAX_RETRIES must be between 0 and 5")
        return value

    @field_validator("inference_retry_backoff_ms")
    @classmethod
    def inference_backoff_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 10000:
            raise ValueError("INFERENCE_RETRY_BACKOFF_MS must be between 0 and 10000")
        return value

    @field_validator("searxng_base_url")
    @classmethod
    def searxng_base_url_must_be_absolute(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            parts.port
        except ValueError as exc:
            raise ValueError("SEARXNG_BASE_URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("SEARXNG_BASE_URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("SEARXNG_BASE_URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("SEARXNG_BASE_URL must not contain a query string or fragment")
        return value

    @field_validator(
        "searxng_connect_timeout_ms",
        "searxng_read_timeout_ms",
        "searxng_write_timeout_ms",
        "searxng_pool_timeout_ms",
    )
    @classmethod
    def searxng_timeouts_must_be_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("searxng timeout values must be positive")
        return value

    @field_validator("searxng_max_retries")
    @classmethod
    def searxng_retries_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("SEARXNG_MAX_RETRIES must be between 0 and 5")
        return value

    @field_validator("searxng_retry_backoff_ms")
    @classmethod
    def searxng_backoff_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 10000:
            raise ValueError("SEARXNG_RETRY_BACKOFF_MS must be between 0 and 10000")
        return value

    @field_validator("firecrawl_base_url", "playwright_base_url", "qdrant_base_url")
    @classmethod
    def tool_base_urls_must_be_absolute(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            parts.port
        except ValueError as exc:
            raise ValueError("tool base URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("tool base URLs must be absolute http or https URLs")
        if parts.username is not None or parts.password is not None:
            raise ValueError("tool base URLs must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("tool base URLs must not contain a query string or fragment")
        return value

    @field_validator("firecrawl_token")
    @classmethod
    def firecrawl_token_must_be_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("FIRECRAWL_TOKEN must be non-empty")
        return value

    @field_validator(
        "firecrawl_connect_timeout_ms", "firecrawl_read_timeout_ms", "firecrawl_write_timeout_ms", "firecrawl_pool_timeout_ms",
        "firecrawl_crawl_poll_interval_ms", "playwright_connect_timeout_ms", "playwright_read_timeout_ms",
        "playwright_write_timeout_ms", "playwright_pool_timeout_ms", "qdrant_connect_timeout_ms", "qdrant_read_timeout_ms",
        "qdrant_write_timeout_ms", "qdrant_pool_timeout_ms",
    )
    @classmethod
    def tool_timeouts_must_be_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("tool timeout values must be positive")
        return value

    @field_validator("firecrawl_max_retries", "playwright_max_retries", "qdrant_max_retries")
    @classmethod
    def tool_retries_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("tool retry counts must be between 0 and 5")
        return value

    @field_validator("firecrawl_retry_backoff_ms", "playwright_retry_backoff_ms", "qdrant_retry_backoff_ms")
    @classmethod
    def tool_backoff_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 10000:
            raise ValueError("tool retry backoff values must be between 0 and 10000")
        return value

    @field_validator("postgres_host")
    @classmethod
    def postgres_host_must_be_safe(cls, value: str) -> str:
        if not value or len(value) > 253 or any(char.isspace() for char in value) or "/" in value:
            raise ValueError("POSTGRES_HOST must be a non-empty host name or IP literal without whitespace")
        return value

    @field_validator("postgres_port")
    @classmethod
    def postgres_port_must_be_valid(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("POSTGRES_PORT must be between 1 and 65535")
        return value

    @field_validator("postgres_db", "postgres_user", "postgres_password", "postgres_application_name")
    @classmethod
    def postgres_required_values_must_be_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("PostgreSQL database, user, password, and application-name values must be non-empty")
        return value

    @field_validator("postgres_sslmode")
    @classmethod
    def postgres_sslmode_must_be_known(cls, value: str) -> str:
        allowed = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
        if value not in allowed:
            raise ValueError(f"POSTGRES_SSLMODE must be one of {sorted(allowed)}")
        return value

    @field_validator("postgres_connect_timeout_ms", "postgres_pool_min_size", "postgres_pool_max_size", "postgres_pool_timeout_ms")
    @classmethod
    def postgres_numeric_values_must_be_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("PostgreSQL timeout and pool values must be positive")
        return value

    @field_validator("qdrant_api_key")
    @classmethod
    def qdrant_api_key_must_be_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("QDRANT_API_KEY must be non-empty")
        return value

    @field_validator("qdrant_collection")
    @classmethod
    def qdrant_collection_must_be_safe(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,127}", value):
            raise ValueError("QDRANT_COLLECTION must be 1-128 characters and use letters, numbers, underscores, or hyphens")
        return value

    @field_validator("qdrant_distance")
    @classmethod
    def qdrant_distance_must_be_known(cls, value: str) -> str:
        allowed = {"Cosine", "Euclid", "Dot", "Manhattan"}
        if value not in allowed:
            raise ValueError(f"QDRANT_DISTANCE must be one of {sorted(allowed)}")
        return value


    @field_validator("rag_max_source_chars")
    @classmethod
    def rag_max_source_chars_must_be_bounded(cls, value: int) -> int:
        if not 1024 <= value <= 200000:
            raise ValueError("RAG_MAX_SOURCE_CHARS must be between 1024 and 200000")
        return value

    @field_validator("rag_chunk_chars")
    @classmethod
    def rag_chunk_chars_must_be_bounded(cls, value: int) -> int:
        if not 200 <= value <= 16384:
            raise ValueError("RAG_CHUNK_CHARS must be between 200 and 16384")
        return value

    @field_validator("rag_chunk_overlap_chars")
    @classmethod
    def rag_chunk_overlap_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 4096:
            raise ValueError("RAG_CHUNK_OVERLAP_CHARS must be between 0 and 4096")
        return value

    @field_validator("rag_max_chunks")
    @classmethod
    def rag_max_chunks_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 128:
            raise ValueError("RAG_MAX_CHUNKS must be between 1 and 128")
        return value

    @field_validator("rag_scrape_timeout_ms", "rag_browser_timeout_ms")
    @classmethod
    def rag_timeouts_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 120000:
            raise ValueError("RAG extraction timeouts must be between 1 and 120000 milliseconds")
        return value

    @field_validator("rag_browser_wait_after_load_ms")
    @classmethod
    def rag_browser_wait_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 30000:
            raise ValueError("RAG_BROWSER_WAIT_AFTER_LOAD_MS must be between 0 and 30000")
        return value

    @field_validator("inference_keep_alive")
    @classmethod
    def inference_keep_alive_must_be_valid(cls, value: str) -> str:
        if not value or len(value) > 16 or not re.fullmatch(r"-1|0|[0-9]+(?:ns|us|ms|s|m|h)?", value):
            raise ValueError("INFERENCE_KEEP_ALIVE must be an Ollama duration such as '5m', '24h', '0', or '-1'")
        return value

    @field_validator("smoke_rag_limit")
    @classmethod
    def smoke_rag_limit_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 8:
            raise ValueError("SMOKE_RAG_LIMIT must be between 1 and 8")
        return value

    @field_validator("smoke_rag_score_threshold")
    @classmethod
    def smoke_rag_score_threshold_must_be_bounded(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError("SMOKE_RAG_SCORE_THRESHOLD must be between 0 and 1")
        return value

    @model_validator(mode="after")
    @classmethod
    def langfuse_config_all_or_none(cls, values):
        parts = [bool(values.langfuse_base_url), bool(values.langfuse_public_key), bool(values.langfuse_secret_key)]
        if any(parts) and not all(parts):
            raise ValueError("LANGFUSE_BASE_URL, LANGFUSE_PUBLIC_KEY, and LANGFUSE_SECRET_KEY must either all be set or all be empty (empty disables observability)")
        return values

    @field_validator("smoke_max_loops")
    @classmethod
    def smoke_max_loops_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 4:
            raise ValueError("SMOKE_MAX_LOOPS must be between 0 and 4")
        return value

    @field_validator("runs_max_concurrent")
    @classmethod
    def runs_max_concurrent_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 16:
            raise ValueError("RUNS_MAX_CONCURRENT must be between 1 and 16")
        return value

    @field_validator("runs_default_max_steps", "runs_max_steps_cap")
    @classmethod
    def runs_step_values_must_be_bounded(cls, value: int) -> int:
        if not 4 <= value <= 64:
            raise ValueError("runs step values must be between 4 and 64")
        return value

    @field_validator("runs_default_wall_clock_ms", "runs_wall_clock_cap_ms")
    @classmethod
    def runs_wall_clock_values_must_be_bounded(cls, value: int) -> int:
        if not 10000 <= value <= 3600000:
            raise ValueError("runs wall-clock values must be between 10000 and 3600000 ms")
        return value

    @model_validator(mode="after")
    def postgres_pool_bounds_are_consistent(self):
        if self.postgres_pool_min_size > self.postgres_pool_max_size:
            raise ValueError("POSTGRES_POOL_MIN_SIZE must not exceed POSTGRES_POOL_MAX_SIZE")
        if self.rag_chunk_overlap_chars >= self.rag_chunk_chars:
            raise ValueError("RAG_CHUNK_OVERLAP_CHARS must be smaller than RAG_CHUNK_CHARS")
        if self.runs_default_max_steps > self.runs_max_steps_cap:
            raise ValueError("RUNS_DEFAULT_MAX_STEPS must not exceed RUNS_MAX_STEPS_CAP")
        if self.runs_default_wall_clock_ms > self.runs_wall_clock_cap_ms:
            raise ValueError("RUNS_DEFAULT_WALL_CLOCK_MS must not exceed RUNS_WALL_CLOCK_CAP_MS")
        return self


def load_settings() -> Settings:
    return Settings()
