"""Meta's ``signed_request``: verify it and say which of our Meta apps signed it.

Meta posts ``signed_request=<sig>.<payload>`` (both base64url, no padding) to an
app's Deauthorize Callback and Data Deletion Request URLs. ``sig`` is
HMAC-SHA256 of the *encoded* payload with the app secret; the payload is JSON
with ``algorithm`` (must be ``HMAC-SHA256``), ``issued_at`` and ``user_id`` (the
app-scoped id of the person who removed the app).

Postory runs one Meta app per product, each with its own secret, and Meta
calls the same URLs for all of them — so the product is whichever configured
secret verifies the signature.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json

from app.config import settings

ALGORITHM = "HMAC-SHA256"

# Product → the networks whose ``social_connections`` rows its user ids name.
# Facebook Login's user id reaches Pages and the Instagram accounts behind
# them; Instagram Login's reaches only Instagram.
PRODUCT_PLATFORMS: dict[str, tuple[str, ...]] = {
    "threads": ("threads",),
    "instagram": ("instagram",),
    "meta": ("facebook", "instagram"),
}

#: The networks Meta's own connect (``meta_connect``) serves: every network a
#: Meta product reaches but Threads, which has its own connect.
META_CONNECT_NETWORKS: tuple[str, ...] = tuple(
    dict.fromkeys(PRODUCT_PLATFORMS["meta"] + PRODUCT_PLATFORMS["instagram"])
)


class InvalidSignedRequest(ValueError):
    """The request is malformed, unsigned by any of our secrets, or not HMAC-SHA256."""


def configured_secrets() -> dict[str, str]:
    """Each product's app secret, empty ones left out."""
    secrets = {
        "threads": settings.threads_app_secret,
        "instagram": settings.instagram_app_secret,
        "meta": settings.meta_app_secret,
    }
    return {product: secret for product, secret in secrets.items() if secret}


def _b64url_decode(part: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    except (binascii.Error, ValueError) as exc:
        raise InvalidSignedRequest("not base64url") from exc


def parse_signed_request(signed_request: str, secrets: dict[str, str]) -> dict:
    """Verify ``signed_request`` against each secret.

    Returns ``{"product": <the matching secret's key>, "user_id": str,
    "issued_at": int | None, "payload": <the decoded JSON>}``. Raises
    ``InvalidSignedRequest`` when no secret matches, the payload is not JSON,
    its algorithm is not HMAC-SHA256, or it names no user.
    """
    if not signed_request or signed_request.count(".") != 1:
        raise InvalidSignedRequest("malformed")
    encoded_sig, encoded_payload = signed_request.split(".", 1)
    sig = _b64url_decode(encoded_sig)

    product = None
    for name, secret in secrets.items():
        expected = hmac.new(
            secret.encode(), encoded_payload.encode(), hashlib.sha256
        ).digest()
        if hmac.compare_digest(sig, expected):
            product = name
            break
    if product is None:
        raise InvalidSignedRequest("bad signature")

    try:
        payload = json.loads(_b64url_decode(encoded_payload))
    except ValueError as exc:
        raise InvalidSignedRequest("payload is not JSON") from exc
    if not isinstance(payload, dict):
        raise InvalidSignedRequest("payload is not an object")
    if str(payload.get("algorithm", "")).upper() != ALGORITHM:
        raise InvalidSignedRequest("unsupported algorithm")
    user_id = payload.get("user_id")
    if user_id in (None, ""):
        raise InvalidSignedRequest("no user_id")
    issued_at = payload.get("issued_at")
    return {
        "product": product,
        "user_id": str(user_id),
        "issued_at": issued_at if isinstance(issued_at, int) else None,
        "payload": payload,
    }
