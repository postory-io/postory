"""Global ownership guard for provider accounts connected to Postory."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.cloud_accounts import ON_CLOUD, on_cloud
from app.services.coded_http_error import CodedHTTPException
from app.services.foreign_access import reaches_others
from app.services.internal_test_users import is_internal_test_user

logger = logging.getLogger(__name__)

SOCIAL_ACCOUNT_CONFLICT_CODE = "social_account_already_connected"
SOCIAL_ACCOUNT_UNIQUE_INDEX = "uq_social_connections_platform_account"


def social_account_ownership_exempt(user: User) -> bool:
    """Internal test users, and a user who reaches other users' accounts (``foreign_access``), never claim
    provider ownership."""
    return bool(reaches_others(user) or is_internal_test_user(user))


def mask_email(email: str | None) -> str | None:
    """``v•••@gmail.com``: enough for the owner to recognise, not to harvest."""
    local, separator, domain = (email or "").strip().partition("@")
    if not local or not separator or not domain:
        return None
    return f"{local[0]}\u2022\u2022\u2022@{domain}"


def sign_in_hint(user: User, *, x_account_id: str | None = None) -> dict:
    """How ``user`` signs in, for someone who just proved control of their
    connected social account through OAuth: ``{method, email_masked}``.

    ``method`` is ``google`` (a Google identity), ``email`` (a password), else
    ``x_same`` when ``x_account_id`` (the X account the caller just proved) is
    the owner's own X login, else ``x`` (signed up with another X account and
    never set a password). Only the connect path passes ``x_account_id``: an X
    sign-in never meets an owner whose X login is that same account.
    """
    if user.google_id:
        method = "google"
    elif user.password_hash or not user.x_user_id:
        method = "email"
    elif x_account_id and user.x_user_id == x_account_id:
        method = "x_same"
    else:
        method = "x"
    return {"method": method, "email_masked": mask_email(user.email)}


def find_social_account_owner(
    db: Session, *, platform: str, platform_user_id: str
) -> User | None:
    """The user whose non-exempt connection holds this provider account."""
    return (
        db.query(User)
        .join(SocialConnection, SocialConnection.user_id == User.id)
        .filter(
            SocialConnection.platform == platform,
            SocialConnection.platform_user_id == platform_user_id,
            SocialConnection.ownership_exempt.is_(False),
        )
        .first()
    )


def social_account_conflict(
    platform: str, owner_hint: dict | None = None
) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        # Keep the structured detail literal at the HTTPException boundary so
        # the frozen server-string scanner can see and register user-facing copy.
        # ``owner_hint`` (sign_in_hint) only when the owner is known: the caller
        # has just proven control of the account through OAuth.
        detail={
            "code": SOCIAL_ACCOUNT_CONFLICT_CODE,
            "platform": platform,
            "message": "This social account is already connected to Postory.",
            "owner_hint": owner_hint,
        },
    )


def claim_social_account(
    db: Session,
    *,
    user_id: UUID,
    platform: str,
    platform_user_id: str | None,
) -> tuple[SocialConnection | None, bool]:
    """Serialize ownership and return this user's reconnect row, if present.

    The advisory transaction lock closes the check/insert race on PostgreSQL.
    The database unique index remains the final backstop for any unguarded path.
    """
    user = db.query(User).filter(User.id == user_id).one()
    ownership_exempt = social_account_ownership_exempt(user)
    if not platform_user_id:
        return None, ownership_exempt

    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text(
                "SELECT pg_advisory_xact_lock("
                "hashtextextended(:ownership_key, 0))"
            ),
            {"ownership_key": f"social-account:{platform}:{platform_user_id}"},
        )

    # Reconnect only this user's row. An exempt connection must never
    # update another owner's tokens merely because the provider id matches.
    own_existing = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.user_id == user_id,
            SocialConnection.platform == platform,
            SocialConnection.platform_user_id == platform_user_id,
        )
        .first()
    )
    if on_cloud(own_existing):
        db.rollback()  # the advisory lock never outlives a refusal
        raise CodedHTTPException(
            409, "This account is already connected through Postory Cloud. Disconnect it there first.",
            code=ON_CLOUD, fields={"platform": platform},
        )
    if own_existing is not None:
        own_existing.ownership_exempt = ownership_exempt
        return own_existing, ownership_exempt

    if ownership_exempt:
        return None, True

    existing_owner = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.platform == platform,
            SocialConnection.platform_user_id == platform_user_id,
            SocialConnection.ownership_exempt.is_(False),
        )
        .first()
    )
    if existing_owner is not None:
        logger.warning(
            "Blocked duplicate social account connection",
            extra={
                "failure_kind": SOCIAL_ACCOUNT_CONFLICT_CODE,
                "platform": platform,
                "attempting_user_id": str(user_id),
                "owner_connection_id": str(existing_owner.id),
            },
        )
        owner = db.get(User, existing_owner.user_id)
        owner_hint = (
            sign_in_hint(
                owner,
                x_account_id=platform_user_id if platform == "x" else None,
            )
            if owner is not None
            else None
        )
        # Callers run on the event loop: an advisory lock carried into get_db
        # teardown can deadlock the worker (see db_locks.py). Release it before the 409.
        db.rollback()
        raise social_account_conflict(platform, owner_hint)
    return None, False


def enforce_new_social_account_limit(
    db: Session, *, user_id: UUID, platform: str, platform_user_id: str | None
) -> None:
    """The plan cap for a NET-NEW account, checked under the ownership claim.

    ``check_social_account_limit`` raises ``LimitExceeded`` / ``SubscriptionRequired``
    while this transaction still holds :func:`claim_social_account`'s advisory
    lock; roll back first so a refused connect never carries it into teardown
    (see db_locks.py). Every caller ends the transaction on that exception anyway.
    """
    from app.services.plan_limits import check_social_account_limit

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        return
    try:
        check_social_account_limit(
            db, user, platform_user_id=platform_user_id, platform=platform
        )
    except Exception:
        db.rollback()
        raise


def sync_social_account_ownership_exemption(db: Session, user: User) -> None:
    """Synchronize existing rows after a change of who is exempt."""
    ownership_exempt = social_account_ownership_exempt(user)
    connections = (
        db.query(SocialConnection)
        .filter(SocialConnection.user_id == user.id)
        .all()
    )
    if not ownership_exempt:
        for connection in connections:
            if not connection.platform_user_id:
                continue
            other_owner = (
                db.query(SocialConnection.id)
                .filter(
                    SocialConnection.user_id != user.id,
                    SocialConnection.platform == connection.platform,
                    SocialConnection.platform_user_id
                    == connection.platform_user_id,
                    SocialConnection.ownership_exempt.is_(False),
                )
                .first()
            )
            if other_owner is not None:
                raise social_account_conflict(connection.platform)

    for connection in connections:
        connection.ownership_exempt = ownership_exempt


def translate_social_account_integrity_error(
    exc: IntegrityError, *, platform: str
) -> None:
    """Translate the global ownership constraint race into the public 409."""
    constraint_name = getattr(getattr(exc, "orig", None), "diag", None)
    constraint_name = getattr(constraint_name, "constraint_name", None)
    if constraint_name == SOCIAL_ACCOUNT_UNIQUE_INDEX:
        raise social_account_conflict(platform) from exc
    raise exc
