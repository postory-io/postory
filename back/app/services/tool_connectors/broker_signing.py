"""The signature on a broker request: HMAC-SHA256 over ``timestamp.call_id.body``.

Shared by the caller (``broker_client``, agent-worker) and the endpoint
(``api/routes/tool_connectors_internal``, back) so the two cannot drift. Pure:
no settings, no database, no secret of its own.
"""

from __future__ import annotations

import hashlib
import hmac
import time

TIMESTAMP_HEADER = "X-Postory-Broker-Timestamp"
CALL_ID_HEADER = "X-Postory-Broker-Call-Id"
SIGNATURE_HEADER = "X-Postory-Broker-Signature"
#: The most a request's timestamp may differ from the endpoint's clock.
MAX_SKEW_S = 60


def sign(secret: str, timestamp: str, call_id: str, body: bytes) -> str:
    message = timestamp.encode("ascii") + b"." + call_id.encode("ascii") + b"." + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def headers(secret: str, call_id: str, body: bytes, *, now: float | None = None) -> dict[str, str]:
    timestamp = str(int(now if now is not None else time.time()))
    return {
        TIMESTAMP_HEADER: timestamp,
        CALL_ID_HEADER: call_id,
        SIGNATURE_HEADER: sign(secret, timestamp, call_id, body),
    }


def verify(secret: str, timestamp: str | None, call_id: str | None, signature: str | None, body: bytes,
           *, now: float | None = None) -> str | None:
    """None when the request is ours and fresh; else why not (``bad_signature`` | ``stale_timestamp``)."""
    if not timestamp or not call_id or not signature:
        return "bad_signature"
    try:
        sent = int(timestamp)
        call_id.encode("ascii")
    except (ValueError, UnicodeEncodeError):
        return "bad_signature"
    expected = sign(secret, timestamp, call_id, body)
    try:
        if not hmac.compare_digest(expected, signature.strip().lower()):
            return "bad_signature"
    except TypeError:  # a non-ASCII signature
        return "bad_signature"
    if abs((now if now is not None else time.time()) - sent) > MAX_SKEW_S:
        return "stale_timestamp"
    return None
