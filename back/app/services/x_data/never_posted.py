"""A never-posted X account's connect: an empty account, never a failed fetch.

X answers an account that has never posted with ``UserUnavailable``
or another empty-handed failure, so a
brand-new X account's first connect used to land ``connect_user_unavailable``
("X isn't showing this account's posts publicly…") or ``connect_fetch_failed``,
on a retry.

The truth comes from X's own ``/2/users`` count, the rule
``x_connector_posts.never_posted_empty_fetch`` already applies to the
bulk refetch: with a FRESH profile saying 0 posts and none archived, the
failed connect is the account's real, empty state. A stale count (it may
predate posts), an unknown one (None), a count above 0, archived posts (an
account that deleted everything), or no profile we could read keep the run's
failure words unchanged.

The same read tells a SUSPENDED account: X answers its
``/2/users`` with a 403 whose problem ``type`` is ``problems/user-suspended``,
and that typed answer — never the message words — lands the run
``account_suspended`` instead of the protected-account words. A profile inside
``PROFILE_FRESH_WINDOW`` is not re-read for it: that stamp is a 200 from X's
``/2/users`` minutes ago, which X never serves a suspended account, and a
suspension landing inside those minutes is not worth a billable read on every
failed fresh connect.

Kept out of ``execute.py`` (near its 500-line cap) and out of
``x_connector.py`` (over it).
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.services.x_connector_posts import never_posted_empty_fetch
from app.edition_text import sold

logger = logging.getLogger(__name__)

#: How old ``profile_refreshed_at`` may be at the run's start and still count as
#: THIS connect's profile. ``connect_x`` and the reconnect branch of
#: ``upsert_x_connection`` read ``/2/users`` (with ``public_metrics``) at the
#: token exchange and then schedule the connect run in the same request, so
#: their stamp is seconds before the run row; ten minutes leaves room for a slow
#: callback without letting a profile read on an earlier visit stand in for
#: today's (a "Try again" days later re-reads it).
PROFILE_FRESH_WINDOW = timedelta(minutes=10)


#: What :func:`connect_truth` found behind a connect run whose every stream failed.
EMPTY = "empty"
SUSPENDED = "suspended"

#: The run's ``error_code`` (its issue is ``connect_account_suspended``) and its
#: ``(run, connection)`` words, the twins of ``execute._UNAVAILABLE``.
ACCOUNT_SUSPENDED = "account_suspended"
SUSPENDED_WORDS = (
    "X has suspended this account — Postory can't read or post for it until X "
    f"lifts the suspension. Nothing was imported{sold(' and nothing was charged')}.",
    "X has suspended this account — Postory can't read or post for it until X "
    "lifts the suspension.",
)


async def connect_truth(db: Session, connection, run, failed) -> Optional[str]:
    """``SUSPENDED`` when X says the account is suspended, ``EMPTY`` when it has
    simply never posted, else None — for a connect run whose every attempted
    stream failed."""
    if "connect" not in (run.kind, run.trigger) or connection.platform != "x" or not failed:
        return None
    from app.services.x_connector_auth import XAccountSuspended

    archived = _has_archived_posts(db, connection.id)
    try:
        # An account with archived posts has posted: the read is only for the
        # suspension check then (no fresh count can make it empty).
        tweet_count = await fresh_tweet_count(db, connection, run)
    except XAccountSuspended:
        logger.info("x_data: X says connection %s is suspended", connection.id)
        return SUSPENDED
    if archived:
        return None
    empty = never_posted_empty_fetch(
        "failed",
        profile_status="fresh" if tweet_count is not None else "failed",
        tweet_count=tweet_count,
        has_stored_posts=False,
    )
    return EMPTY if empty else None


async def fresh_tweet_count(db: Session, connection, run) -> Optional[int]:
    """The account's post count from a ``/2/users`` read of this connect, or None.

    The token exchange's read when it is inside ``PROFILE_FRESH_WINDOW`` of the
    run; otherwise one read with the user's own token, applied to the row as
    every fresh read is (``_apply_x_profile_metrics``). A dead or unreachable
    token, a profile without ``public_metrics``, or a legacy OAuth 1.0a row give
    None — no fresh count. Raises ``XAccountSuspended`` when that read gets X's
    typed ``user-suspended`` 403.
    """
    started = run.started_at or run.created_at
    refreshed = connection.profile_refreshed_at
    if refreshed is not None and started is not None and refreshed >= started - PROFILE_FRESH_WINDOW:
        return connection.tweet_count

    from app.services.token_refresh import XTokenRefreshTransient, ensure_x_token_fresh
    from app.services.x_connector_auth import (
        XTokenRevoked, _apply_x_profile_metrics, _is_oauth2,
    )
    from app.services.x_connector_detail import fetch_x_profile

    if not (_is_oauth2(connection) and connection.access_token and connection.platform_user_id):
        return None
    try:
        if not await ensure_x_token_fresh(connection, db):
            return None
        profile = await fetch_x_profile(
            connection.access_token, connection.platform_user_id, raise_suspended=True,
        )
    except XTokenRevoked:
        # As the analysis does on the same 401: the grant is dead, say so.
        logger.info("x_data: X token revoked for %s on the never-posted check", connection.id)
        connection.token_status = "expired"
        db.commit()
        return None
    except XTokenRefreshTransient:
        return None
    metrics = (profile or {}).get("public_metrics")
    if not metrics:
        return None
    _apply_x_profile_metrics(connection, profile)
    db.commit()
    return metrics.get("tweet_count")


def _has_archived_posts(db: Session, connection_id) -> bool:
    from app.models.x_import import XImportedPost

    return (
        db.query(XImportedPost.id)
        .filter(XImportedPost.social_connection_id == connection_id)
        .first()
        is not None
    )


__all__ = [
    "ACCOUNT_SUSPENDED", "EMPTY", "PROFILE_FRESH_WINDOW", "SUSPENDED", "SUSPENDED_WORDS",
    "connect_truth", "fresh_tweet_count",
]
