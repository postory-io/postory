"""Public OAuth client-metadata + JWKS documents (``app.services.bluesky.metadata``).

``jwks_document`` publishes our signing key to the world — it MUST never emit the
private ``d`` component. The document also declares ``private_key_jwt`` /
``dpop_bound_access_tokens``; getting those wrong silently downgrades the client's
security posture at the authorization server.
"""

from __future__ import annotations

import ast
import inspect
import json
import textwrap

import pytest
from fastapi import HTTPException

from app.services.bluesky import metadata


class _LeakyJWK:
    """A key whose *public* export wrongly still carries the private 'd'."""

    def as_json(self, is_private: bool = False) -> str:
        return json.dumps({"kty": "EC", "crv": "P-256", "x": "X", "y": "Y", "d": "PRIVATE"})


# ── jwks_document private-key leak guard ───────────────────────────────────────


def test_jwks_document_refuses_to_publish_a_private_component(monkeypatch):
    """If the public export ever contains 'd', publishing it would leak the signing
    key — the function must raise instead of returning the document."""
    monkeypatch.setattr(metadata, "_client_secret_jwk", lambda: _LeakyJWK())
    # Confidential client: the loopback client 404s before the guard is reached.
    monkeypatch.setattr(
        metadata.settings,
        "bluesky_client_id",
        "https://postory.io/api/oauth/bluesky/client-metadata.json",
    )
    with pytest.raises(RuntimeError):
        metadata.jwks_document()


def test_jwks_leak_guard_is_not_a_bare_assert():
    """The guard must survive ``python -O``, so it is an ``if ...: raise``, never an
    ``assert`` (which optimization strips)."""
    src = textwrap.dedent(inspect.getsource(metadata.jwks_document))
    asserts = [n for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Assert)]
    assert asserts == []


# ── client_metadata_document ───────────────────────────────────────────────────


def test_client_metadata_404_when_client_id_unset(monkeypatch):
    # No public client_id ⇒ localhost dev mode ⇒ there is no metadata document.
    monkeypatch.setattr(metadata.settings, "bluesky_client_id", None)
    with pytest.raises(HTTPException) as exc:
        metadata.client_metadata_document()
    assert exc.value.status_code == 404


def test_client_metadata_shape_when_configured(monkeypatch):
    monkeypatch.setattr(
        metadata.settings,
        "bluesky_client_id",
        "https://postory.io/api/oauth/bluesky/client-metadata.json",
    )
    doc = metadata.client_metadata_document()

    assert doc["jwks_uri"] == "https://postory.io/api/oauth/bluesky/jwks.json"
    assert doc["token_endpoint_auth_method"] == "private_key_jwt"
    assert doc["dpop_bound_access_tokens"] is True
