"""Standard Webhooks signing (https://www.standardwebhooks.com).

Every delivery carries three headers:

* ``webhook-id`` — the event id (the same on every retry, so a receiver can
  drop a repeat);
* ``webhook-timestamp`` — Unix seconds of this attempt;
* ``webhook-signature`` — ``v1,<base64 HMAC-SHA256>`` of
  ``"{webhook-id}.{webhook-timestamp}.{body}"``, keyed by the secret's bytes.

The secret is ``whsec_`` + base64 of 24 random bytes; the key is the decoded
bytes after the prefix, which is what every Standard Webhooks library expects.
A receiver should refuse a timestamp more than 5 minutes from its clock
(:data:`TOLERANCE_S`, documented on ``/docs/api``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

SECRET_PREFIX = "whsec_"
SECRET_BYTES = 24
#: The replay window a receiver should enforce (documented, not enforced here).
TOLERANCE_S = 5 * 60


def new_secret() -> str:
    return SECRET_PREFIX + base64.b64encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii")


def _key(secret: str) -> bytes:
    raw = secret[len(SECRET_PREFIX):] if secret.startswith(SECRET_PREFIX) else secret
    return base64.b64decode(raw)


def sign(secret: str, msg_id: str, timestamp: int, body: bytes) -> str:
    """``v1,<signature>`` for one attempt."""
    content = f"{msg_id}.{timestamp}.".encode("utf-8") + body
    digest = hmac.new(_key(secret), content, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


def headers(secret: str, msg_id: str, timestamp: int, body: bytes) -> dict[str, str]:
    return {
        "webhook-id": msg_id,
        "webhook-timestamp": str(timestamp),
        "webhook-signature": sign(secret, msg_id, timestamp, body),
    }


def verify(secret: str, msg_id: str, timestamp: int, body: bytes, signature_header: str) -> bool:
    """A receiver's check (also the docs' reference): any ``v1`` signature in the
    space-separated header matches. Time window not checked here."""
    expected = sign(secret, msg_id, timestamp, body)
    return any(hmac.compare_digest(expected, part) for part in signature_header.split())
