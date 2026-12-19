"""``bluesky.security.hardened_http``: https only, connected to the address it checked, its answer bounded."""

from __future__ import annotations

import httpx
import pytest

from app.services.bluesky import security
from tests.factories.bluesky_oauth import patch_public_dns

URL = "https://pds.example/xrpc/x"


def test_only_https_and_only_a_public_host(monkeypatch, mock_http):
    patch_public_dns(monkeypatch, blocked=["inside.example"])
    with security.hardened_http.get_session() as session:
        for url in ("http://pds.example/x", "https://inside.example/x"):
            with pytest.raises(ValueError):
                session.get(url)
    assert mock_http.calls.call_count == 0


def test_the_connection_goes_to_the_address_that_passed(monkeypatch, mock_http):
    """DNS rebinding: one ``DnsPin`` checks the name and serves the connection."""
    patch_public_dns(monkeypatch)
    pins = []
    real = security.pinned_transport_sync
    monkeypatch.setattr(security, "pinned_transport_sync", lambda pin: pins.append(pin) or real(pin))
    mock_http.post(URL).respond(200, json={"ok": True})
    with security.hardened_http.get_session() as session:
        assert session.post(URL, json={}).json() == {"ok": True}
    assert len(pins) == 1 and "pds.example" in pins[0]._addresses


def test_an_endless_answer_is_refused(monkeypatch, mock_http):
    patch_public_dns(monkeypatch)
    mock_http.get(URL).respond(200, content=b"x" * (3 * 1024 * 1024))
    with security.hardened_http.get_session() as session, pytest.raises(httpx.HTTPError):
        session.get(URL)
