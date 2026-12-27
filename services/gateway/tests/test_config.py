import pytest
from pydantic import ValidationError

from test_gateway import make_settings


def test_wildcard_cors_origin_is_rejected():
    values = make_settings().model_dump()
    values["gateway_allowed_origins"] = "*"
    with pytest.raises(ValidationError, match="GATEWAY_ALLOWED_ORIGINS"):
        type(make_settings())(**values)


def test_empty_cors_configuration_disables_origins():
    assert make_settings().parsed_allowed_origins() == []


def test_exact_cors_origins_are_accepted():
    values = make_settings().model_dump()
    values["gateway_allowed_origins"] = "https://console.example.com,http://localhost:3000"
    settings = type(make_settings())(**values)
    assert settings.parsed_allowed_origins() == ["https://console.example.com", "http://localhost:3000"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("gateway_api_key", "short"),
        ("gateway_host", "not-an-ip"),
        ("gateway_harness_base_url", "http://user:pass@harness.test"),
        ("gateway_max_request_bytes", 100),
        ("gateway_rate_limit_requests", 0),
        ("gateway_ready_timeout_ms", 0),
    ],
)
def test_invalid_required_settings_fail_fast(field, value):
    values = make_settings().model_dump()
    values[field] = value
    with pytest.raises(ValidationError):
        type(make_settings())(**values)
