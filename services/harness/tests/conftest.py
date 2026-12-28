import socket

import pytest


@pytest.fixture(autouse=True)
def deterministic_public_dns(monkeypatch):
    """Keep DNS-validation tests hermetic in the network-disabled test container."""

    def fake_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
