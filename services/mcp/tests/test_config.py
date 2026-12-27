import pytest
from pydantic import ValidationError

from mcp_server.config import Settings
from tests.helpers import make_settings, settings_kwargs

SETTING_ENV_NAMES = [field.upper() for field in Settings.model_fields]


def clear_settings_environment(monkeypatch):
    for name in SETTING_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)


def test_valid_settings_are_loaded():
    settings = make_settings()
    assert settings.mcp_harness_base_url == "http://agent-harness:8000"
    assert settings.parsed_allowed_hosts()[0] == "mcp:8000"
    assert settings.parsed_allowed_origins() == []


def test_missing_required_values_fail_fast(monkeypatch):
    clear_settings_environment(monkeypatch)
    with pytest.raises(ValidationError) as exc_info:
        Settings()
    missing = {tuple(error["loc"]) for error in exc_info.value.errors() if error["type"] == "missing"}
    assert ("mcp_api_key",) in missing
    assert ("mcp_harness_base_url",) in missing
    assert len(missing) == len(Settings.model_fields)


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ({"mcp_api_key": "short"}, "MCP_API_KEY"),
        ({"mcp_api_key": "a" * 31 + " "}, "MCP_API_KEY"),
        ({"mcp_host": "localhost"}, "MCP_HOST"),
        ({"mcp_container_port": 0}, "MCP_CONTAINER_PORT"),
        ({"mcp_log_level": "trace"}, "MCP_LOG_LEVEL"),
        ({"mcp_harness_base_url": "agent-harness:8000"}, "MCP_HARNESS_BASE_URL"),
        ({"mcp_harness_base_url": "http://user:password@agent-harness:8000"}, "credentials"),
        ({"mcp_harness_base_url": "http://agent-harness:8000?x=1"}, "query string"),
        ({"mcp_harness_base_url": "http://agent-harness:8000#fragment"}, "fragment"),
        ({"mcp_harness_correlation_id_header": "Bad Header"}, "header"),
        ({"mcp_allowed_hosts": "*"}, "MCP_ALLOWED_HOSTS"),
        ({"mcp_allowed_hosts": "http://mcp:8000"}, "MCP_ALLOWED_HOSTS"),
        ({"mcp_allowed_hosts": "mcp:99999"}, "MCP_ALLOWED_HOSTS"),
        ({"mcp_allowed_hosts": "mcp:"}, "MCP_ALLOWED_HOSTS"),
        ({"mcp_allowed_hosts": "bad..host:8000"}, "MCP_ALLOWED_HOSTS"),
        ({"mcp_allowed_hosts": "[:::]:8000"}, "MCP_ALLOWED_HOSTS"),
        ({"mcp_allowed_origins": "*"}, "MCP_ALLOWED_ORIGINS"),
        ({"mcp_allowed_origins": "https://user@example.com"}, "credentials"),
        ({"mcp_allowed_origins": "https://example.com/path"}, "paths"),
        ({"mcp_max_request_bytes": 1023}, "MCP_MAX_REQUEST_BYTES"),
        ({"mcp_rate_limit_requests": 0}, "MCP_RATE_LIMIT_REQUESTS"),
        ({"mcp_rate_limit_window_seconds": 0}, "MCP_RATE_LIMIT_WINDOW_SECONDS"),
        ({"mcp_harness_read_timeout_ms": 0}, "timeout"),
        ({"mcp_session_idle_timeout_seconds": 29}, "MCP_SESSION_IDLE_TIMEOUT_SECONDS"),
        ({"mcp_max_sessions": 0}, "MCP_MAX_SESSIONS"),
    ],
)
def test_invalid_values_are_rejected(override, match):
    with pytest.raises(ValidationError, match=match):
        make_settings(**override)


def test_exact_multiple_hosts_and_origins_are_accepted():
    settings = make_settings(
        mcp_allowed_hosts="mcp:8000,agent-mcp:8000",
        mcp_allowed_origins="https://agent.example.com,http://localhost:3000",
    )
    assert settings.parsed_allowed_hosts() == ["mcp:8000", "agent-mcp:8000"]
    assert settings.parsed_allowed_origins() == ["https://agent.example.com", "http://localhost:3000"]


def test_settings_kwargs_shape_is_complete():
    assert set(settings_kwargs()) == set(Settings.model_fields)
