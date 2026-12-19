"""Helpers for the AT-Protocol OAuth / DPoP tests (06-unit-b).

New module under ``tests/factories/`` per §0.3 — imported by full path
(``from tests.factories.bluesky_oauth import es256_jwk``), NOT re-exported from
``tests/factories/__init__.py`` (that file is frozen). These are not row builders;
they mint the ES256 keys and the authorization-server metadata the Bluesky OAuth
code consumes, and patch DNS so the SSRF guard resolves test hosts to a public IP.
"""

from __future__ import annotations

import socket
from typing import Any, Iterable

from authlib.jose import JsonWebKey

__all__ = [
    "es256_jwk",
    "es256_jwk_json",
    "valid_authserver_meta",
    "patch_public_dns",
    "PUBLIC_IP",
    "BLOCKED_IP",
]

#: An address the SSRF guard treats as public (example.com's historical A record).
PUBLIC_IP = "93.184.216.34"
#: An RFC1918 address the SSRF guard must reject.
BLOCKED_IP = "10.0.0.1"


def es256_jwk(kid: str = "test-kid") -> JsonWebKey:
    """A fresh private ES256 (P-256) JWK — what the code signs client assertions
    and DPoP proofs with. ``kid`` is set because ``client_assertion_jwt`` reads it."""
    return JsonWebKey.generate_key("EC", "P-256", {"kid": kid}, is_private=True)


def es256_jwk_json(kid: str = "test-kid") -> str:
    """Private JWK as the JSON *string* the session meta stores it as (the code
    does ``JsonWebKey.import_key(json.loads(user['dpop_private_jwk']))``)."""
    return es256_jwk(kid).as_json(is_private=True)


def valid_authserver_meta(
    issuer: str = "https://bsky.social", **overrides: Any
) -> dict:
    """A metadata document that passes every check in ``is_valid_authserver_meta``.

    Each ``U10x`` negative case takes this and violates exactly one field, so the
    test proves that one check fired rather than tripping on an unrelated default.
    """
    meta = {
        "issuer": issuer,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
        "token_endpoint_auth_signing_alg_values_supported": ["ES256"],
        "scopes_supported": ["atproto", "transition:generic"],
        "authorization_response_iss_parameter_supported": True,
        "pushed_authorization_request_endpoint": f"{issuer}/oauth/par",
        "require_pushed_authorization_requests": True,
        "dpop_signing_alg_values_supported": ["ES256"],
        "client_id_metadata_document_supported": True,
        "token_endpoint": f"{issuer}/oauth/token",
    }
    meta.update(overrides)
    return meta


def patch_public_dns(monkeypatch, *, blocked: Iterable[str] = ()) -> None:
    """Make ``socket.getaddrinfo`` deterministic for the SSRF guard.

    ``bluesky/security.py`` resolves every untrusted host and rejects private IPs,
    so a real DNS lookup would be both flaky and, in a sandbox, unreachable. Hosts
    in ``blocked`` resolve to an RFC1918 address (must be rejected); everything else
    resolves to a public address (allowed). monkeypatch restores the real resolver.
    """
    blocked_set = set(blocked)

    def _fake(host, *_a, **_k):
        ip = BLOCKED_IP if host in blocked_set else PUBLIC_IP
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", _fake)
