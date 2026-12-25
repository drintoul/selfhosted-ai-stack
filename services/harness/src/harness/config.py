import ipaddress
from urllib.parse import urlsplit

from pydantic import field_validator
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
    inference_connect_timeout_ms: int
    inference_read_timeout_ms: int
    inference_write_timeout_ms: int
    inference_pool_timeout_ms: int
    inference_max_retries: int
    inference_retry_backoff_ms: int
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

    @field_validator("firecrawl_base_url", "playwright_base_url")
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
        "playwright_write_timeout_ms", "playwright_pool_timeout_ms",
    )
    @classmethod
    def tool_timeouts_must_be_positive(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("tool timeout values must be positive")
        return value

    @field_validator("firecrawl_max_retries", "playwright_max_retries")
    @classmethod
    def tool_retries_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("tool retry counts must be between 0 and 5")
        return value

    @field_validator("firecrawl_retry_backoff_ms", "playwright_retry_backoff_ms")
    @classmethod
    def tool_backoff_must_be_bounded(cls, value: int) -> int:
        if not 0 <= value <= 10000:
            raise ValueError("tool retry backoff values must be between 0 and 10000")
        return value


def load_settings() -> Settings:
    return Settings()
