import ipaddress
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    admin_ui_host: str
    admin_ui_container_port: int
    admin_ui_log_level: str
    admin_ui_gateway_base_url: str
    admin_ui_gateway_api_key: str
    admin_ui_gateway_correlation_id_header: str
    admin_ui_max_request_bytes: int
    admin_ui_rate_limit_requests: int
    admin_ui_rate_limit_window_seconds: int
    admin_ui_gateway_connect_timeout_ms: int
    admin_ui_gateway_read_timeout_ms: int
    admin_ui_gateway_write_timeout_ms: int
    admin_ui_gateway_pool_timeout_ms: int
    admin_ui_ready_timeout_ms: int
    admin_ui_langfuse_internal_url: str = ""
    admin_ui_langfuse_external_url: str = ""
    admin_ui_langfuse_project_id: str = ""

    @field_validator("admin_ui_host")
    @classmethod
    def host_must_be_ip_literal(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError("ADMIN_UI_HOST must be an IP literal") from exc
        return value

    @field_validator("admin_ui_container_port")
    @classmethod
    def port_must_be_valid(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("ADMIN_UI_CONTAINER_PORT must be between 1 and 65535")
        return value

    @field_validator("admin_ui_log_level")
    @classmethod
    def log_level_must_be_known(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if value not in allowed:
            raise ValueError(f"ADMIN_UI_LOG_LEVEL must be one of {sorted(allowed)}")
        return value

    @field_validator("admin_ui_gateway_api_key")
    @classmethod
    def key_must_be_strong_shape(cls, value: str) -> str:
        if len(value) < 32 or any(char.isspace() for char in value):
            raise ValueError("ADMIN_UI_GATEWAY_API_KEY must be at least 32 characters and contain no whitespace")
        return value

    @field_validator("admin_ui_gateway_base_url")
    @classmethod
    def gateway_url_must_be_absolute(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            parts.port
        except ValueError as exc:
            raise ValueError("ADMIN_UI_GATEWAY_BASE_URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("ADMIN_UI_GATEWAY_BASE_URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("ADMIN_UI_GATEWAY_BASE_URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("ADMIN_UI_GATEWAY_BASE_URL must not contain a query string or fragment")
        return value

    @field_validator("admin_ui_gateway_correlation_id_header")
    @classmethod
    def header_must_be_token(cls, value: str) -> str:
        separators = '()<>@,;:\\"/[]?={} \t'
        if not value or any(char in separators or ord(char) < 33 or ord(char) > 126 for char in value):
            raise ValueError("ADMIN_UI_GATEWAY_CORRELATION_ID_HEADER must be a valid HTTP header name")
        return value

    @field_validator("admin_ui_max_request_bytes")
    @classmethod
    def request_size_must_be_bounded(cls, value: int) -> int:
        if not 1024 <= value <= 262144:
            raise ValueError("ADMIN_UI_MAX_REQUEST_BYTES must be between 1024 and 262144")
        return value

    @field_validator("admin_ui_rate_limit_requests")
    @classmethod
    def rate_limit_requests_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 1000:
            raise ValueError("ADMIN_UI_RATE_LIMIT_REQUESTS must be between 1 and 1000")
        return value

    @field_validator("admin_ui_rate_limit_window_seconds")
    @classmethod
    def rate_limit_window_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 3600:
            raise ValueError("ADMIN_UI_RATE_LIMIT_WINDOW_SECONDS must be between 1 and 3600")
        return value

    @field_validator(
        "admin_ui_gateway_connect_timeout_ms",
        "admin_ui_gateway_read_timeout_ms",
        "admin_ui_gateway_write_timeout_ms",
        "admin_ui_gateway_pool_timeout_ms",
        "admin_ui_ready_timeout_ms",
    )
    @classmethod
    def timeouts_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 300000:
            raise ValueError("admin UI timeout values must be between 1 and 300000 milliseconds")
        return value


def load_settings() -> Settings:
    return Settings()
