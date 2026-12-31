import ipaddress
import re
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Required gateway runtime configuration.

    Every setting is intentionally required. Missing or malformed environment
    values fail startup instead of silently selecting a fallback.
    """

    model_config = SettingsConfigDict(extra="ignore")

    gateway_host: str
    gateway_container_port: int
    gateway_log_level: str
    gateway_api_key: str
    gateway_harness_base_url: str
    gateway_harness_correlation_id_header: str
    gateway_allowed_origins: str
    gateway_max_request_bytes: int
    gateway_rate_limit_requests: int
    gateway_rate_limit_window_seconds: int
    gateway_read_rate_limit_requests: int
    gateway_harness_connect_timeout_ms: int
    gateway_harness_read_timeout_ms: int
    gateway_harness_write_timeout_ms: int
    gateway_harness_pool_timeout_ms: int
    gateway_ready_timeout_ms: int

    @field_validator("gateway_host")
    @classmethod
    def host_must_be_ip_literal(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError("GATEWAY_HOST must be an IP literal") from exc
        return value

    @field_validator("gateway_container_port")
    @classmethod
    def port_must_be_valid(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("GATEWAY_CONTAINER_PORT must be between 1 and 65535")
        return value

    @field_validator("gateway_log_level")
    @classmethod
    def log_level_must_be_known(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if value not in allowed:
            raise ValueError(f"GATEWAY_LOG_LEVEL must be one of {sorted(allowed)}")
        return value

    @field_validator("gateway_api_key")
    @classmethod
    def api_key_must_be_strong_shape(cls, value: str) -> str:
        if len(value) < 32 or any(char.isspace() for char in value):
            raise ValueError("GATEWAY_API_KEY must be at least 32 characters and contain no whitespace")
        return value

    @field_validator("gateway_harness_base_url")
    @classmethod
    def harness_base_url_must_be_absolute(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            parts.port
        except ValueError as exc:
            raise ValueError("GATEWAY_HARNESS_BASE_URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("GATEWAY_HARNESS_BASE_URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("GATEWAY_HARNESS_BASE_URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("GATEWAY_HARNESS_BASE_URL must not contain a query string or fragment")
        return value

    @field_validator("gateway_harness_correlation_id_header")
    @classmethod
    def header_must_be_token(cls, value: str) -> str:
        separators = '()<>@,;:\\"/[]?={} \t'
        if not value or any(char in separators or ord(char) < 33 or ord(char) > 126 for char in value):
            raise ValueError("GATEWAY_HARNESS_CORRELATION_ID_HEADER must be a valid HTTP header name")
        return value

    @field_validator("gateway_allowed_origins")
    @classmethod
    def allowed_origins_must_be_exact(cls, value: str) -> str:
        if not value.strip():
            return ""
        for origin in (item.strip() for item in value.split(",")):
            if not origin or "*" in origin:
                raise ValueError("GATEWAY_ALLOWED_ORIGINS must contain exact non-empty origins and no wildcard")
            try:
                parts = urlsplit(origin)
                parts.port
            except ValueError as exc:
                raise ValueError("GATEWAY_ALLOWED_ORIGINS contains invalid origin syntax") from exc
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                raise ValueError("GATEWAY_ALLOWED_ORIGINS entries must be absolute http or https origins")
            if parts.username is not None or parts.password is not None or parts.path or parts.query or parts.fragment:
                raise ValueError("GATEWAY_ALLOWED_ORIGINS entries must not contain credentials, paths, queries, or fragments")
        return value

    @field_validator("gateway_max_request_bytes")
    @classmethod
    def request_size_must_be_bounded(cls, value: int) -> int:
        if not 1024 <= value <= 65536:
            raise ValueError("GATEWAY_MAX_REQUEST_BYTES must be between 1024 and 65536")
        return value

    @field_validator("gateway_rate_limit_requests", "gateway_read_rate_limit_requests")
    @classmethod
    def rate_limit_requests_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 1000:
            raise ValueError("GATEWAY_RATE_LIMIT_REQUESTS must be between 1 and 1000")
        return value

    @field_validator("gateway_rate_limit_window_seconds")
    @classmethod
    def rate_limit_window_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 3600:
            raise ValueError("GATEWAY_RATE_LIMIT_WINDOW_SECONDS must be between 1 and 3600")
        return value

    @field_validator(
        "gateway_harness_connect_timeout_ms",
        "gateway_harness_read_timeout_ms",
        "gateway_harness_write_timeout_ms",
        "gateway_harness_pool_timeout_ms",
        "gateway_ready_timeout_ms",
    )
    @classmethod
    def timeouts_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 300000:
            raise ValueError("gateway timeout values must be between 1 and 300000 milliseconds")
        return value

    def parsed_allowed_origins(self) -> list[str]:
        if not self.gateway_allowed_origins.strip():
            return []
        return [item.strip() for item in self.gateway_allowed_origins.split(",")]


def load_settings() -> Settings:
    return Settings()
