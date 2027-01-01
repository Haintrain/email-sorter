"""One-click unsubscribing (RFC 8058): the same request that mail apps send when you press their unsubscribe button."""

from __future__ import annotations

import http.client
import ipaddress
import socket
from urllib.parse import urlsplit

from ..contract import Module

MODULE = Module(
    name="one-click",
    kind="unsubscribe",
    title="One-click unsubscribe",
    gets="the unsubscribe link in an email, which tells the sender which subscription is yours",
    goes_to="the website of a sender you unsubscribe from",
)


def _public_address(host: str, port: int) -> str:
    """Resolve once and refuse anything on this PC or the home network."""
    address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0]
    if not ipaddress.ip_address(address).is_global:
        raise ValueError(f"{host} is not a public address")
    return address


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects to the address that was checked, while still verifying the host's certificate."""

    def __init__(self, host: str, port: int, address: str):
        super().__init__(host, port, timeout=30)
        self.address = address

    def connect(self) -> None:
        raw = socket.create_connection((self.address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def request(url: str) -> int:
    """RFC 8058: one POST, no cookies, redirects not followed. Returns the HTTP status."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("not an https link")
    port = parts.port or 443
    conn = _PinnedHTTPSConnection(parts.hostname, port, _public_address(parts.hostname, port))
    try:
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        conn.request(
            "POST",
            path,
            body="List-Unsubscribe=One-Click",
            headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": "email-sorter"},
        )
        return conn.getresponse().status
    finally:
        conn.close()
