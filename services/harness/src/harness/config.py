import ipaddress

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


def load_settings() -> Settings:
    return Settings()
