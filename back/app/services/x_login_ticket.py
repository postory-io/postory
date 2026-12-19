"""Short-lived Redis ticket for X signups that still need an email."""

import json
import logging
import secrets

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

_PREFIX = "x:login:ticket:"
SIGNUP_TICKET_TTL_SECONDS = 900
_INVALID_DETAIL = "This sign-up session has expired. Start again with Continue with X."


def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def issue_signup_ticket(data: dict) -> str:
    """Park live X tokens until the user supplies an email address."""
    ticket = secrets.token_urlsafe(32)
    stored = _redis().set(
        f"{_PREFIX}{ticket}",
        json.dumps(
            {
                "access_token": data["access_token"],
                "refresh_token": data["refresh_token"],
                "expires_in": data["expires_in"],
                # The granted scopes reach the connection (granted_scopes).
                "scope": data.get("scope"),
                "profile": data["profile"],
                "next": data.get("next"),
                "visitor_id": data.get("visitor_id"),
                "source": data.get("source"),
                "promo_code": data.get("promo_code"),
                # The attempt survives the email detour.
                "attempt_id": data.get("attempt_id"),
                "flow": data.get("flow"),
                # A read-only sign-in must stay one after the detour, or
                # attach_x_connection would store its token as a connection.
                "scope_variant": data.get("scope_variant"),
            }
        ),
        ex=SIGNUP_TICKET_TTL_SECONDS,
        nx=True,
    )
    if not stored:
        logger.error("X signup ticket collision")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not continue sign-up with X. Please try again.",
        )
    return ticket


def peek_signup_ticket(ticket: str) -> dict:
    """Decode a signup ticket without consuming it.

    Lets validation refusals (address already registered, blocked domain) leave
    the ticket alive, so the user can correct the address in the same form
    instead of restarting the whole X consent. Nothing is created off a peek.
    """
    raw = _redis().get(f"{_PREFIX}{ticket}") if ticket else None
    return _decode(raw)


def consume_signup_ticket(ticket: str) -> dict:
    """Atomically consume and decode one signup ticket."""
    raw = _redis().getdel(f"{_PREFIX}{ticket}") if ticket else None
    return _decode(raw)


def _decode(raw) -> dict:
    if not raw:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_DETAIL)
    if isinstance(raw, bytes):
        raw = raw.decode()
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        logger.error("X signup ticket payload is not JSON")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_DETAIL
        )
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=_INVALID_DETAIL
        )
    return payload
