"""Bluesky OAuth client metadata + JWKS documents (served publicly)."""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from fastapi import HTTPException

from app.config import settings
from app.services.bluesky.core import (
    OAUTH_SCOPE,
    _client_id_and_redirect,
    _client_secret_jwk,
    is_loopback_client,
)


def client_metadata_document() -> dict:
    """Public OAuth client metadata JSON (client_id is this document's URL)."""
    if is_loopback_client():
        # The loopback client has no metadata document; callers should not hit this.
        raise HTTPException(status_code=404, detail="No metadata in localhost mode")
    client_id, redirect_uri = _client_id_and_redirect()
    base = settings.bluesky_client_id.rsplit("/", 1)[0]
    site = urlsplit(client_id)
    return {
        "client_id": client_id,
        "application_type": "web",
        "client_name": "Postory",
        # AT Protocol refuses a client_uri on another host than the client_id.
        "client_uri": f"{site.scheme}://{site.netloc}",
        "dpop_bound_access_tokens": True,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": OAUTH_SCOPE,
        "redirect_uris": [redirect_uri],
        "token_endpoint_auth_method": "private_key_jwt",
        "token_endpoint_auth_signing_alg": "ES256",
        "jwks_uri": f"{base}/jwks.json",
    }


def jwks_document() -> dict:
    if is_loopback_client():
        raise HTTPException(status_code=404, detail="No metadata in localhost mode")
    jwk = _client_secret_jwk()
    pub = json.loads(jwk.as_json(is_private=False))
    # Must be a real raise, not `assert`: `python -O` strips asserts and this
    # document is published to the world.
    if "d" in pub:
        raise RuntimeError("refusing to publish JWKS: private key component present")
    return {"keys": [pub]}
