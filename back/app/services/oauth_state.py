"""User-bound, single-use OAuth ``state`` shared by every connector flow.

Every connector's authorize URL carries a ``state`` minted here and stashed in
Redis **against the Postory user who started the flow**. The callback consumes
it exactly once and rejects anything that was not issued to the caller.

Why this exists (/ L33): without the binding, an attacker completes
consent with THEIR OWN social account, leaves the authorization code unconsumed,
and gets a logged-in victim to open the callback URL. The victim's own JWT then
links the attacker's social account into the victim's Postory account — their
scheduled posts publish to the attacker's profile and the connect-time analyzer
trains their writer profile on the attacker's content. Bearer auth does not
mitigate it: the callback is a top-level navigation to postory.io, so the
victim's own first-party JS attaches the Authorization header.

Redis, not an in-process dict: the API runs multiple workers/containers, so a
module-level store is not a CSRF control at all — it only happens to work when
the authorize and the callback land on the same worker.

Single store, four prefixes. Each provider keeps its own key prefix (so an
in-flight rollover only ever touches that provider) and stashes whatever extra
it needs to complete the exchange in the same payload — the X PKCE verifier, the
Bluesky DPoP key — instead of a second key with a second lifetime.
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Any
from uuid import UUID

from fastapi import status

from app.services import oauth_attempts
from app.services.coded_http_error import OAUTH_STATE_INVALID, CodedHTTPException

logger = logging.getLogger(__name__)

#: Authorization codes are short-lived everywhere (X ~30s, Meta ~1h); 10 minutes
#: is the consent-screen budget, not the code's.
OAUTH_STATE_TTL_SECONDS = 600

_INVALID_STATE_DETAIL = "Invalid or expired authorization. Please try connecting again."


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def new_state() -> str:
    """A fresh opaque state value (256 bits of entropy, URL-safe)."""
    return secrets.token_urlsafe(32)


def store_state(
    prefix: str, state: str, user_id: UUID | str, payload: dict[str, Any] | None = None
) -> None:
    """Bind ``state`` to ``user_id`` for ``OAUTH_STATE_TTL_SECONDS``.

    ``nx=True`` so a colliding state can never silently overwrite a live one.
    Used directly when the provider mints the state itself (Bluesky's PAR does);
    otherwise go through :func:`issue_state`.
    """
    body = dict(payload or {})
    body["user_id"] = str(user_id)
    _redis().set(
        f"{prefix}{state}", json.dumps(body), ex=OAUTH_STATE_TTL_SECONDS, nx=True
    )


def issue_state(
    prefix: str, user_id: UUID | str, payload: dict[str, Any] | None = None
) -> str:
    """Mint a state, bind it to ``user_id``, and return it for the authorize URL."""
    state = new_state()
    store_state(prefix, state, user_id, payload)
    return state


def consume_state(
    prefix: str,
    user_id: UUID | str,
    state: str | None,
    *,
    legacy_key: str | None = None,
) -> dict[str, Any]:
    """Single-use consume of ``state`` and verify it belongs to ``user_id``.

    Raises 400 when the state is missing, unknown, already used, or was issued to
    a different user. Returns the stored payload (without ``user_id``).

    ``legacy_key`` is a one-deploy rollover affordance: X used to store a bare
    ``code_verifier`` string under this key rather than a JSON object. A value
    that does not parse as a JSON object is treated as ``{legacy_key: value}``
    with no owner, so connects already in flight at deploy time still complete
    instead of 500ing on ``json.loads``. This is not an attacker bypass — only
    the server can write these keys, and every such key expires within
    ``OAUTH_STATE_TTL_SECONDS`` of the deploy.
    """
    if not state:
        oauth_attempts.note_failure(oauth_attempts.REASON_STATE_MISSING)
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_STATE_DETAIL, code=OAUTH_STATE_INVALID
        )

    raw = _redis().getdel(f"{prefix}{state}")
    if not raw:
        oauth_attempts.note_failure(oauth_attempts.REASON_STATE_MISSING)
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_STATE_DETAIL, code=OAUTH_STATE_INVALID
        )
    if isinstance(raw, bytes):
        raw = raw.decode()

    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        payload = None

    if not isinstance(payload, dict):
        if legacy_key is None:
            logger.error("OAuth state payload for %s is not a JSON object", prefix)
            oauth_attempts.note_failure(oauth_attempts.REASON_STATE_MISSING)
            raise CodedHTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_STATE_DETAIL, code=OAUTH_STATE_INVALID
            )
        logger.warning(
            "OAuth state for %s is in the pre-binding format; completing unbound", prefix
        )
        oauth_attempts.take_from_state({})  # consumed, pre-T-2: no attempt id
        return {legacy_key: raw}

    # Additive; popped so callers see the old payload.
    oauth_attempts.take_from_state(payload)
    owner = payload.pop("user_id", None)
    if owner is None:
        # Pre-binding payload minted by the previous deploy (Bluesky already
        # stored a JSON object, just without the owner). Same rollover window.
        logger.warning(
            "OAuth state for %s has no bound user; completing unbound", prefix
        )
        return payload
    if str(owner) != str(user_id):
        logger.error(
            "OAuth state owner mismatch for %s (state issued to a different user)",
            prefix,
        )
        oauth_attempts.note_failure(oauth_attempts.REASON_STATE_OWNER_MISMATCH)
        raise CodedHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_STATE_DETAIL, code=OAUTH_STATE_INVALID
        )
    return payload
