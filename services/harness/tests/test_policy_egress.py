import pytest

from harness.policy.egress import EgressPolicyError, validate_egress_url, validate_ip_literal


@pytest.mark.parametrize(
    "value",
    [
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "127.0.0.1",
        "::1",
        "169.254.169.254",
        "169.254.1.1",
        "fe80::1",
        "100.64.0.1",
        "0.0.0.0",
        "224.0.0.1",
        "fd00::1",
    ],
)
def test_denied_ip_literals(value):
    with pytest.raises(EgressPolicyError):
        validate_ip_literal(value)


@pytest.mark.parametrize("value", ["8.8.8.8", "1.1.1.1"])
def test_public_ip_literals_are_allowed(value):
    assert str(validate_ip_literal(value)) == value


def test_public_hostname_requires_dns_resolution():
    decision = validate_egress_url("https://example.com/path?q=1")
    assert decision.hostname == "example.com"
    assert decision.requires_dns_resolution is True


def test_public_ip_url_does_not_require_dns_resolution():
    decision = validate_egress_url("https://8.8.8.8/path")
    assert decision.hostname == "8.8.8.8"
    assert decision.requires_dns_resolution is False


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com",
        "https://user:password@example.com",
        "https://localhost",
        "https://example.com.",
        "https://10.0.0.1",
        "https://[::1]",
        "https://169.254.169.254/latest/meta-data",
        "https://exa_mple.com",
        "https://.example",
        "https://127.1",
        "https://0177.0.0.1",
        "https://0x7f.0.0.1",
        "https://0x7f.0x0.0x0.0x1",
    ],
)
def test_denied_urls(url):
    with pytest.raises(EgressPolicyError):
        validate_egress_url(url)


def test_resolve_and_validate_egress_url_accepts_public_records(monkeypatch):
    import asyncio
    import socket

    from harness.policy.egress import resolve_and_validate_egress_url

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, type=0, proto=0, flags=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    decision = asyncio.run(resolve_and_validate_egress_url("https://example.com"))
    assert decision.hostname == "example.com"


def test_resolve_and_validate_egress_url_rejects_private_records(monkeypatch):
    import asyncio
    import socket

    from harness.policy.egress import resolve_and_validate_egress_url

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, family=0, type=0, proto=0, flags=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 0))],
    )
    with pytest.raises(EgressPolicyError, match="private|non-public"):
        asyncio.run(resolve_and_validate_egress_url("https://example.com"))
