"""Short-lived, single-use session handoff for escaping embedded browsers.

Social-app WebViews do not share Postory's localStorage session with Safari or
Chrome.  The handoff ticket bridges that boundary without ever putting the
caller's normal 30-day JWT in a URL.  It is opaque, bound to the current token
version, expires quickly, and is consumed atomically.
"""

from __future__ import annotations

import json
import logging
import secrets
from typing import Literal, get_args
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.user import User
from app.services.coded_http_error import ACCOUNT_SWITCH_REQUIRED, CodedHTTPException
from app.services.social_account_ownership import mask_email
from app.utils.security import create_access_token

logger = logging.getLogger(__name__)

BrowserHandoffSurface = Literal["welcome", "accounts"]
BrowserHandoffPlatform = Literal["x", "threads", "bluesky", "linkedin", "instagram", "facebook", "youtube", "pinterest", "tiktok"]

BROWSER_HANDOFF_TTL_SECONDS = 600
_PREFIX = "auth:browser-handoff:"
def _redis():
    from app.services.task_redis import get_redis

    return get_redis()


def _invalid_ticket() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=(
            "This secure browser link is invalid or expired. Create a new one in Postory."
        ),
    )


def _handoff_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Secure browser links are temporarily unavailable. Please try again.",
    )


def _destination(surface: BrowserHandoffSurface, platform: BrowserHandoffPlatform) -> str:
    base = "/welcome" if surface == "welcome" else "/accounts"
    return f"{base}?connect={platform}"


#: Every destination a ticket may carry: what can be issued can be redeemed.
_DESTINATIONS = frozenset(
    _destination(surface, platform)
    for surface in get_args(BrowserHandoffSurface)
    for platform in get_args(BrowserHandoffPlatform)
)


def issue_browser_handoff(
    user: User,
    *,
    surface: BrowserHandoffSurface,
    platform: BrowserHandoffPlatform,
) -> tuple[str, str]:
    """Mint an opaque ticket bound to ``user`` and return it with its destination."""
    ticket = secrets.token_urlsafe(32)
    destination = _destination(surface, platform)
    payload = json.dumps(
        {
            "user_id": str(user.id),
            "token_version": user.token_version or 0,
            "destination": destination,
        }
    )
    try:
        stored = _redis().set(
            f"{_PREFIX}{ticket}",
            payload,
            ex=BROWSER_HANDOFF_TTL_SECONDS,
            nx=True,
        )
    except Exception as exc:  # noqa: BLE001 - every Redis outage has one safe verdict
        logger.error("Could not store browser handoff ticket", exc_info=True)
        raise _handoff_unavailable() from exc

    if not stored:
        # A 256-bit collision is operationally equivalent to Redis refusing the
        # write.  Never retry with the same value and never log the credential.
        logger.error("Browser handoff ticket was not stored")
        raise _handoff_unavailable()
    return ticket, destination


def _ticket_op(op: Literal["get", "getdel"], ticket: str) -> str | bytes | None:
    try:
        return getattr(_redis(), op)(f"{_PREFIX}{ticket}")
    except Exception as exc:  # noqa: BLE001 - fail closed when single-use cannot be proven
        logger.error("Could not consume browser handoff ticket", exc_info=True)
        raise _handoff_unavailable() from exc


def _read_payload(db: Session, raw: str | bytes | None) -> tuple[User, str]:
    """The still-valid owner and destination of a stored ticket."""
    if not raw:
        raise _invalid_ticket()
    if isinstance(raw, bytes):
        raw = raw.decode()

    try:
        payload = json.loads(raw)
        user_id = UUID(payload["user_id"])
        token_version = payload["token_version"]
        destination = payload["destination"]
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        logger.error("Browser handoff payload is invalid")
        raise _invalid_ticket()

    if (
        not isinstance(token_version, int)
        or isinstance(token_version, bool)
        or destination not in _DESTINATIONS
    ):
        raise _invalid_ticket()

    user = db.query(User).filter(User.id == user_id).first()
    if (
        user is None
        or not user.is_admitted
        or user.status != "active"
        or (user.token_version or 0) != token_version
    ):
        # One uniform response avoids turning a leaked/guessed ticket into an
        # account-status or session-revocation oracle.
        raise _invalid_ticket()
    return user, destination


def consume_browser_handoff(
    db: Session,
    ticket: str,
    *,
    session_user: User | None = None,
    confirm_switch: bool = False,
) -> tuple[str, str]:
    """Consume ``ticket`` once and mint a fresh session for its still-active owner.

    Unless the browser is already signed in as the ticket's owner, the user is
    asked first: without ``confirm_switch`` the ticket is only read, never spent,
    and no session is minted. A signed-out browser is asked too, else a link
    someone else made for their own account would silently sign the victim in
    as that account and start a channel connect there (login CSRF).
    """
    user, destination = _read_payload(db, _ticket_op("get", ticket))
    same_user = session_user is not None and session_user.id == user.id
    if not same_user and not confirm_switch:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT,
            "This secure link signs this browser in to a Postory account. Confirm it first.",
            code=ACCOUNT_SWITCH_REQUIRED,
            fields={"email_masked": mask_email(user.email), "destination": destination},
        )
    # Spent atomically: of two exchanges that read it, one gets the session.
    if not _ticket_op("getdel", ticket):
        raise _invalid_ticket()

    access_token = create_access_token(
        str(user.id),
        is_admin=user.is_admin,
        status=user.status,
        token_version=user.token_version,
    )
    return access_token, destination
