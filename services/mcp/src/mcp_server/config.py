import ipaddress
import re
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_HOST_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


def _valid_port(value: str) -> bool:
    return value.isdigit() and 1 <= int(value) <= 65535


def _valid_hostname(value: str) -> bool:
    if not value or len(value) > 253:
        return False
    normalized = value[:-1] if value.endswith(".") else value
    if not normalized:
        return False
    return all(_HOST_LABEL_PATTERN.fullmatch(label) is not None for label in normalized.split("."))


def valid_host_port_entry(entry: str) -> bool:
    """Validate an exact DNS hostname or IP literal with an optional port."""

    if entry.startswith("["):
        closing = entry.find("]")
        if closing <= 1:
            return False
        try:
            ipaddress.ip_address(entry[1:closing])
        except ValueError:
            return False
        remainder = entry[closing + 1 :]
        if not remainder:
            return True
        return remainder.startswith(":") and _valid_port(remainder[1:])

    if entry.count(":") > 1:
        return False
    host = entry
    if ":" in entry:
        host, port = entry.rsplit(":", 1)
        if not _valid_port(port):
            return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return _valid_hostname(host)


class Settings(BaseSettings):
    """Required MCP runtime configuration.

    Every setting is intentionally required. Missing or malformed environment
    values fail startup instead of silently selecting a fallback.
    """

    model_config = SettingsConfigDict(extra="ignore")

    mcp_host: str
    mcp_container_port: int
    mcp_log_level: str
    mcp_api_key: str
    mcp_harness_base_url: str
    mcp_harness_correlation_id_header: str
    mcp_allowed_hosts: str
    mcp_allowed_origins: str
    mcp_max_request_bytes: int
    mcp_rate_limit_requests: int
    mcp_rate_limit_window_seconds: int
    mcp_harness_connect_timeout_ms: int
    mcp_harness_read_timeout_ms: int
    mcp_harness_write_timeout_ms: int
    mcp_harness_pool_timeout_ms: int
    mcp_ready_timeout_ms: int
    mcp_session_idle_timeout_seconds: int
    mcp_max_sessions: int

    @field_validator("mcp_host")
    @classmethod
    def host_must_be_ip_literal(cls, value: str) -> str:
        try:
            ipaddress.ip_address(value)
        except ValueError as exc:
            raise ValueError("MCP_HOST must be an IP literal") from exc
        return value

    @field_validator("mcp_container_port")
    @classmethod
    def port_must_be_valid(cls, value: int) -> int:
        if not 1 <= value <= 65535:
            raise ValueError("MCP_CONTAINER_PORT must be between 1 and 65535")
        return value

    @field_validator("mcp_log_level")
    @classmethod
    def log_level_must_be_known(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        if value not in allowed:
            raise ValueError(f"MCP_LOG_LEVEL must be one of {sorted(allowed)}")
        return value

    @field_validator("mcp_api_key")
    @classmethod
    def api_key_must_be_strong_shape(cls, value: str) -> str:
        if len(value) < 32 or any(char.isspace() for char in value):
            raise ValueError("MCP_API_KEY must be at least 32 characters and contain no whitespace")
        return value

    @field_validator("mcp_harness_base_url")
    @classmethod
    def harness_base_url_must_be_absolute(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            parts.port
        except ValueError as exc:
            raise ValueError("MCP_HARNESS_BASE_URL syntax is invalid") from exc
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise ValueError("MCP_HARNESS_BASE_URL must be an absolute http or https URL")
        if parts.username is not None or parts.password is not None:
            raise ValueError("MCP_HARNESS_BASE_URL must not contain credentials")
        if parts.query or parts.fragment:
            raise ValueError("MCP_HARNESS_BASE_URL must not contain a query string or fragment")
        return value

    @field_validator("mcp_harness_correlation_id_header")
    @classmethod
    def header_must_be_token(cls, value: str) -> str:
        separators = '()<>@,;:\\"/[]?={} \t'
        if not value or any(char in separators or ord(char) < 33 or ord(char) > 126 for char in value):
            raise ValueError("MCP_HARNESS_CORRELATION_ID_HEADER must be a valid HTTP header name")
        return value

    @field_validator("mcp_allowed_hosts")
    @classmethod
    def allowed_hosts_must_be_exact(cls, value: str) -> str:
        entries = [item.strip() for item in value.split(",")]
        if not value.strip() or any(not item for item in entries):
            raise ValueError("MCP_ALLOWED_HOSTS must contain exact comma-separated host or host:port values")
        for entry in entries:
            if "*" in entry or "/" in entry or not valid_host_port_entry(entry):
                raise ValueError("MCP_ALLOWED_HOSTS entries must be exact valid host or host:port values")
        return value

    @field_validator("mcp_allowed_origins")
    @classmethod
    def allowed_origins_must_be_exact(cls, value: str) -> str:
        if not value.strip():
            return ""
        for origin in (item.strip() for item in value.split(",")):
            if not origin or "*" in origin:
                raise ValueError("MCP_ALLOWED_ORIGINS must contain exact non-empty origins and no wildcard")
            try:
                parts = urlsplit(origin)
                parts.port
            except ValueError as exc:
                raise ValueError("MCP_ALLOWED_ORIGINS contains invalid origin syntax") from exc
            if parts.scheme not in {"http", "https"} or not parts.hostname:
                raise ValueError("MCP_ALLOWED_ORIGINS entries must be absolute http or https origins")
            if parts.username is not None or parts.password is not None or parts.path or parts.query or parts.fragment:
                raise ValueError("MCP_ALLOWED_ORIGINS entries must not contain credentials, paths, queries, or fragments")
        return value

    @field_validator("mcp_max_request_bytes")
    @classmethod
    def request_size_must_be_bounded(cls, value: int) -> int:
        if not 1024 <= value <= 262144:
            raise ValueError("MCP_MAX_REQUEST_BYTES must be between 1024 and 262144")
        return value

    @field_validator("mcp_rate_limit_requests")
    @classmethod
    def rate_limit_requests_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 1000:
            raise ValueError("MCP_RATE_LIMIT_REQUESTS must be between 1 and 1000")
        return value

    @field_validator("mcp_rate_limit_window_seconds")
    @classmethod
    def rate_limit_window_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 3600:
            raise ValueError("MCP_RATE_LIMIT_WINDOW_SECONDS must be between 1 and 3600")
        return value

    @field_validator(
        "mcp_harness_connect_timeout_ms",
        "mcp_harness_read_timeout_ms",
        "mcp_harness_write_timeout_ms",
        "mcp_harness_pool_timeout_ms",
        "mcp_ready_timeout_ms",
    )
    @classmethod
    def timeouts_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 300000:
            raise ValueError("MCP timeout values must be between 1 and 300000 milliseconds")
        return value

    @field_validator("mcp_session_idle_timeout_seconds")
    @classmethod
    def session_idle_timeout_must_be_bounded(cls, value: int) -> int:
        if not 30 <= value <= 86400:
            raise ValueError("MCP_SESSION_IDLE_TIMEOUT_SECONDS must be between 30 and 86400")
        return value

    @field_validator("mcp_max_sessions")
    @classmethod
    def max_sessions_must_be_bounded(cls, value: int) -> int:
        if not 1 <= value <= 10000:
            raise ValueError("MCP_MAX_SESSIONS must be between 1 and 10000")
        return value

    def parsed_allowed_hosts(self) -> list[str]:
        return [item.strip() for item in self.mcp_allowed_hosts.split(",")]

    def parsed_allowed_origins(self) -> list[str]:
        if not self.mcp_allowed_origins.strip():
            return []
        return [item.strip() for item in self.mcp_allowed_origins.split(",")]


def load_settings() -> Settings:
    return Settings()
