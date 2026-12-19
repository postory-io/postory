"""SSRF-hardened HTTP helpers for untrusted AT Protocol URLs.

Uses httpx (same as the rest of Postory) with short timeouts, https only, DNS-resolution-based private-IP
rejection before every request, and a bounded answer (``url_safety.BoundedClient``).
The AT Protocol resolves PDS / authserver / token endpoints from attacker-
controllable identity documents (a crafted ``did:web`` or a registered
``did:plc``), so hostname string checks alone are not enough — a public-looking
hostname can resolve to an internal address. Every request issued through
``hardened_http`` therefore resolves the host once (``url_safety.DnsPin``), refuses private/loopback/
link-local/reserved/multicast/unspecified/CGNAT targets, and connects to the address it checked.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import httpx

from app.utils.url_safety import BoundedClient, DnsPin, is_non_public_ip, pinned_transport_sync


def _host_resolves_to_blocked_ip(hostname: str) -> bool:
    """True if *hostname* resolves to any non-public address (SSRF guard).

    Fails closed: a hostname that does not resolve is treated as blocked.

    A verdict on a URL only (``is_safe_url``): the request itself resolves and pins the host again
    (``_HardenedSession``), so a name that answers differently the second time is refused there.
    """
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return True

    for info in infos:
        addr = info[4][0].split("%")[0]  # strip IPv6 scope id (e.g. fe80::1%eth0)
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return True
        if is_non_public_ip(ip):
            return True
    return False


def is_safe_url(url: str) -> bool:
    """HTTPS URL safety check before server-side requests (SSRF mitigation).

    Combines cheap string-level checks (https-only, no userinfo/port, >=2 labels,
    non-internal TLD) with a DNS-resolution check that rejects hostnames pointing
    at private/loopback/link-local/reserved/multicast/unspecified addresses.
    """
    parts = urlparse(url)
    if not (
        parts.scheme == "https"
        and parts.hostname is not None
        and parts.hostname == parts.netloc
        and parts.username is None
        and parts.password is None
        and parts.port is None
    ):
        return False

    segments = parts.hostname.split(".")
    if not (
        len(segments) >= 2
        and segments[-1] not in ["local", "arpa", "internal", "localhost"]
    ):
        return False

    if segments[-1].isdigit():
        return False

    if _host_resolves_to_blocked_ip(parts.hostname):
        return False

    return True


class _HardenedSession:
    """Minimal session API matching the cookbook's hardened_http usage."""

    def get(self, url: str, *, timeout: float = 15.0, **kwargs) -> httpx.Response:
        return self._request("GET", url, timeout, **kwargs)

    def post(self, url: str, *, timeout: float = 30.0, **kwargs) -> httpx.Response:
        return self._request("POST", url, timeout, **kwargs)

    @staticmethod
    def _request(method: str, url: str, timeout: float, **kwargs) -> httpx.Response:
        """One request, https only, connected to the very address that passed the check and its answer bounded."""
        if urlparse(url).scheme != "https":
            raise ValueError(f"Refusing a request that is not https: {url}")
        pin = DnsPin()
        pin.assert_safe(url)
        with BoundedClient(
            transport=pinned_transport_sync(pin), timeout=timeout, follow_redirects=False,
            headers={"User-Agent": "PostoryBlueskyConnector/1.0"},
        ) as client:
            return client.request(method, url, **kwargs)


class _HardenedManager:
    def get_session(self):
        return _SessionContext()


class _SessionContext:
    def __enter__(self) -> _HardenedSession:
        return _HardenedSession()

    def __exit__(self, *args) -> None:
        return None


hardened_http = _HardenedManager()
