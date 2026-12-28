import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

_METADATA_IPV4 = ipaddress.ip_address("169.254.169.254")
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


class EgressPolicyError(ValueError):
    """An egress destination violates deterministic SSRF policy."""


@dataclass(frozen=True)
class EgressDecision:
    url: str
    hostname: str
    requires_dns_resolution: bool


def validate_ip_literal(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    if "%" in value:
        raise EgressPolicyError("scoped IPv6 literals are denied")
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise EgressPolicyError("invalid IP literal") from exc

    if address == _METADATA_IPV4:
        raise EgressPolicyError("cloud metadata address is denied")
    if address.is_loopback:
        raise EgressPolicyError("loopback addresses are denied")
    if address.is_link_local:
        raise EgressPolicyError("link-local addresses are denied")
    if address.is_multicast:
        raise EgressPolicyError("multicast addresses are denied")
    if address.is_unspecified:
        raise EgressPolicyError("unspecified addresses are denied")
    if address.is_reserved:
        raise EgressPolicyError("reserved addresses are denied")
    if not address.is_global:
        raise EgressPolicyError("non-public or private addresses are denied")
    return address


def _validate_hostname(hostname: str) -> str:
    if not hostname or len(hostname) > 253:
        raise EgressPolicyError("hostname length is invalid")
    if hostname.endswith("."):
        raise EgressPolicyError("trailing-dot hostnames are denied")
    try:
        hostname.encode("ascii")
    except UnicodeEncodeError as exc:
        raise EgressPolicyError("internationalized hostnames are denied") from exc
    labels = hostname.lower().split(".")
    if len(labels) < 2:
        raise EgressPolicyError("single-label hostnames are denied")
    if any(not _HOST_LABEL.fullmatch(label) for label in labels):
        raise EgressPolicyError("hostname syntax is invalid")
    final_label = labels[-1]
    if final_label.isdigit() or final_label.lower().startswith("0x"):
        raise EgressPolicyError("non-canonical numeric IP hostnames are denied")
    return ".".join(labels)


def validate_egress_url(url: str) -> EgressDecision:
    """Validate URL syntax, credentials, host format, and IP literals without DNS.

    Hostname-bearing URLs require a subsequent call to
    resolve_and_validate_egress_url before use so every resolved address can be
    checked immediately before extraction.
    """

    if len(url) > 2048:
        raise EgressPolicyError("URL length exceeds 2048 characters")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise EgressPolicyError("URL syntax is invalid") from exc
    if parts.scheme not in {"http", "https"}:
        raise EgressPolicyError("only http and https URLs are allowed")
    if parts.username is not None or parts.password is not None:
        raise EgressPolicyError("URLs with embedded credentials are denied")
    if not parts.hostname:
        raise EgressPolicyError("URL must include a hostname")

    hostname = parts.hostname
    try:
        validate_ip_literal(hostname)
    except EgressPolicyError as ip_error:
        if ip_error.args[0] != "invalid IP literal":
            raise
        normalized = _validate_hostname(hostname)
        return EgressDecision(url=url, hostname=normalized, requires_dns_resolution=True)
    return EgressDecision(url=url, hostname=hostname, requires_dns_resolution=False)


async def resolve_and_validate_egress_url(url: str) -> EgressDecision:
    """Validate a URL and reject hostnames resolving to any non-public address.

    This validates every returned A/AAAA record immediately before adapter use.
    It does not yet pin the eventual connection to a validated address; that
    requires resolver/connection integration in downstream HTTP clients.
    """

    decision = validate_egress_url(url)
    if not decision.requires_dns_resolution:
        return decision
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, decision.hostname, None, 0, socket.SOCK_STREAM)
    except OSError as exc:
        raise EgressPolicyError("hostname DNS resolution failed") from exc
    addresses = {info[4][0] for info in infos if info and len(info) > 4 and info[4]}
    if not addresses:
        raise EgressPolicyError("hostname DNS resolution returned no addresses")
    for address in addresses:
        validate_ip_literal(address)
    return decision
