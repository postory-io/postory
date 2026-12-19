"""Factories for :class:`app.models.social_connection.SocialConnection`.

Platform is the axis the whole product varies on, so every test that touches
publishing, the analyzer or the import starts from one
of these. ``make_connection`` is the generic builder; the ``make_<platform>_*``
helpers pin the platform-specific bits (``auth_version``, id/handle shape,
``platform_auth_meta``) the way the real connectors write them.

Contract: session first,
everything else keyword-only, defaults for every field, uniqueness from
``uuid4().hex[:8]``, ``flush()`` never ``commit()``, returns the ORM object.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from tests.factories.clock import created_stamp

__all__ = [
    "make_connection",
    "make_x_connection",
    "make_threads_connection",
    "make_bluesky_connection",
    "make_linkedin_connection",
]


def _suffix() -> str:
    """Short unique token. uuid4-based on purpose — a counter breaks under xdist."""
    return uuid.uuid4().hex[:8]


def make_connection(
    db: Session,
    user: User,
    *,
    platform: str = "x",
    platform_user_id: str | None = None,
    platform_username: str | None = None,
    access_token: str | None = "tok",
    refresh_token: str | None = None,
    token_expires_at: datetime | None = None,
    token_status: str | None = "valid",
    auth_version: str | None = None,
    followers_count: int | None = 1000,
    following_count: int | None = 100,
    tweet_count: int | None = 500,
    reply_permission: bool | None = None,
    tz: str | None = "UTC",
    **extra: Any,
) -> SocialConnection:
    """Create a ``SocialConnection`` owned by ``user``.

    ``platform`` is a plain string column (no PG enum): "x", "threads",
    "bluesky", "linkedin" are the values the app branches on.

    ``access_token`` / ``refresh_token`` / ``platform_auth_meta`` are
    ``EncryptedText`` columns — pass plaintext, the type decorator encrypts on
    the way in and decrypts on the way out.

    ``platform_user_id`` defaults to a unique value because normal users are
    globally unique by ``(platform, platform_user_id)``.

    Any further column (``bio``, ``platform_display_name``, ``processing_status``,
    ``platform_auth_meta``, …) can be passed through
    ``**extra``.
    """
    suffix = _suffix()
    extra.setdefault("ownership_exempt", bool(user.is_admin or user.is_test_user))
    extra.setdefault("created_at", created_stamp())
    connection = SocialConnection(
        id=uuid.uuid4(),
        user_id=user.id,
        platform=platform,
        platform_user_id=platform_user_id if platform_user_id is not None else f"{platform}-{suffix}",
        platform_username=platform_username if platform_username is not None else f"user_{suffix}",
        access_token=access_token,
        refresh_token=refresh_token,
        token_expires_at=token_expires_at,
        token_status=token_status,
        auth_version=auth_version,
        followers_count=followers_count,
        following_count=following_count,
        tweet_count=tweet_count,
        reply_permission=reply_permission,
        tz=tz,
        **extra,
    )
    db.add(connection)
    db.flush()
    return connection


def make_x_connection(db: Session, user: User, **kw: Any) -> SocialConnection:
    """X connection on OAuth2 PKCE — the only auth_version X accepts post-migration.

    Anything not "oauth2" is blocked by the forced-reconnect gate
    (``_is_oauth2`` in ``app.services.x_connector``); pass
    ``auth_version="oauth1"`` explicitly to build a legacy row for that test.

    ``granted_scopes`` defaults to everything Connect X asks today; pass ``None``
    for a legacy grant (unknown).
    """
    from app.services.x_connector_auth import X_OAUTH2_SCOPES

    kw.setdefault("platform", "x")
    kw.setdefault("auth_version", "oauth2")
    kw.setdefault("granted_scopes", X_OAUTH2_SCOPES)
    kw.setdefault("refresh_token", "refresh-tok")
    kw.setdefault(
        "token_expires_at", datetime.now(timezone.utc) + timedelta(hours=24)
    )
    return make_connection(db, user, **kw)


def make_threads_connection(db: Session, user: User, **kw: Any) -> SocialConnection:
    """Threads connection with reply scopes granted (``reply_permission=True``).

    Pass ``reply_permission=False`` for the "Meta code 10 / needs reconnect"
    path, or ``None`` for a never-checked connection.
    """
    kw.setdefault("platform", "threads")
    kw.setdefault("auth_version", "oauth2")
    kw.setdefault("reply_permission", True)
    kw.setdefault(
        "token_expires_at", datetime.now(timezone.utc) + timedelta(days=30)
    )
    return make_connection(db, user, **kw)


def make_bluesky_connection(db: Session, user: User, **kw: Any) -> SocialConnection:
    """Bluesky connection: atproto OAuth + the DPoP session meta the PDS calls need.

    ``platform_user_id`` is a DID and ``platform_username`` a handle, matching
    what ``app.services.bluesky.analysis`` persists. ``platform_auth_meta`` is a
    JSON *string* (encrypted column), with the exact keys
    ``app.services.bluesky.core._session_user`` reads.
    """
    suffix = _suffix()
    kw.setdefault("platform", "bluesky")
    kw.setdefault("auth_version", "atproto_oauth")
    kw.setdefault("platform_user_id", f"did:plc:{suffix}{_suffix()}")
    kw.setdefault("platform_username", f"user-{suffix}.bsky.social")
    kw.setdefault("refresh_token", "refresh-tok")
    kw.setdefault(
        "token_expires_at", datetime.now(timezone.utc) + timedelta(hours=1)
    )
    kw.setdefault(
        "platform_auth_meta",
        json.dumps(
            {
                "pds_url": "https://pds.test.postory",
                "authserver_iss": "https://bsky.social",
                "dpop_private_jwk": {
                    "kty": "EC",
                    "crv": "P-256",
                    "d": "test-d",
                    "x": "test-x",
                    "y": "test-y",
                },
                "dpop_authserver_nonce": "",
                "dpop_pds_nonce": "",
            }
        ),
    )
    return make_connection(db, user, **kw)


def make_linkedin_connection(db: Session, user: User, **kw: Any) -> SocialConnection:
    """LinkedIn Personal connection (OAuth2), built directly (no OAuth round trip)."""
    kw.setdefault("platform", "linkedin")
    kw.setdefault("auth_version", "oauth2")
    # Real connects store the bare member id (`linkedin_connector`); the URN is built at the call.
    kw.setdefault("platform_user_id", f"li{_suffix()}")
    return make_connection(db, user, **kw)
