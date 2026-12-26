"""Can each account an Auto-publish schedule arms still publish? Asked when the user
presses Schedule, not at send time.

Before this, every schedule path (``PUT /scheduled-posts/plans/{post_id}``,
``POST /scheduled-posts/``, ``PATCH /scheduled-posts/{id}``) checked content,
media and money only, so a dead token was found when the post was due.

Two halves:

* :func:`require_publishable` — the stored state, no network: the refusal
  publish-now and ``/publish-tasks`` already make (``require_x_oauth2``, then
  ``delivery_rearm.reconnect_required``). Each path calls it inside its own
  transaction, so a plan stays all-or-nothing.
* :func:`verify_schedule_tokens` — a network the owner may not use (403
  ``network_not_available``) or a paused one (409 ``network_paused``) for a new
  automatic delivery, before any credential is read, the stored state, then
  the FREE live half, run before the path takes any lock:

  - X: refresh-if-due through the OAuth token endpoint only. Every X API v2 read is
    billed (pay-per-use), so no read is made here: a revoked but unexpired X token
    is still found at publish, by design.
  - Threads: refresh-if-due, then ``GET /v1.0/me?fields=id`` (Graph reads are
    free). Meta code 102/190 marks the token expired and refuses; a connection
    proven live in the last 10 minutes is not probed again.
  - Bluesky: refresh-if-due. Its access token lives ~60 min and rotates at 40 min
    of runway, so most saves redeem the refresh grant — the thing that dies.
  - LinkedIn: no refresh grant, so the stored expiry decides — a token past
    ``token_expires_at`` is marked expired and refuses (no network call).
  - Instagram: a row connected by Instagram Login holds the only Meta token
    that expires (60 days): refresh-if-due through ``ig_refresh_token``; Meta
    code 102/190 marks it revoked and refuses. A row through a Facebook Page
    (and every Facebook Page row) holds a Page token with no expiry: stored
    state only.
  - YouTube, Google Business Profile, TikTok, Pinterest: refresh-if-due; a dead
    grant refuses, the coded 503 ``token_check_unavailable`` does not.
  - Anything else: stored state only.

  An outage, a timeout or any other non-auth answer never refuses: the publish
  path meets it as it always has. Only a terminal auth answer does.

Lock rule (see db_locks.py): the read transaction is ended
before the probes, and no schedule lock is taken until this returns. The X and
Bluesky refreshes keep their own row lock across the token call — that is how a
single-use refresh token is serialized, in a worker thread, as on every path.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Iterable, Optional, Sequence
from uuid import UUID

import httpx
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.services import delivery_rearm
from app.services.coded_http_error import CodedHTTPException

#: The code every refresh helper's "token endpoint unavailable" 503 carries.
TOKEN_CHECK_UNAVAILABLE = "token_check_unavailable"

logger = logging.getLogger(__name__)

#: A schedule save waits at most this long on a provider's liveness answer.
LIVE_PROBE_TIMEOUT_SECONDS = 5.0
#: A connection proven live this recently is not probed again.
LIVE_PROOF_TTL_SECONDS = 600
_LIVE_KEY = "schedule_token_live:{}"

_LIVE = "live"
_DEAD = "dead"
_UNKNOWN = "unknown"


def arms_auto(
    entry_mode: Optional[str], row_mode: Optional[str], scheduled_at
) -> bool:
    """Whether an update entry leaves a row armed as an Auto-publish delivery.

    The rows whose credentials a save needs — the composer's own client-side gate
    reads the same set (``writeConnectionIds``): a new time or a flip to auto on a
    row that ends in auto mode. A reminder is never delivered, so it needs none.
    """
    return (entry_mode or row_mode) == "auto" and (
        entry_mode == "auto" or scheduled_at is not None
    )


def require_publishable(connections: Iterable[Optional[SocialConnection]]) -> None:
    """New automatic deliveries require an open network and valid credentials."""
    from app.services.networks.registry import require_publishing_enabled

    for connection in connections:
        if connection is not None:
            require_publishing_enabled(connection.platform)
            require_credentials([connection])


def require_credentials(connections: Iterable[Optional[SocialConnection]]) -> None:
    """Existing deliveries keep their network admission when only their time changes."""
    from app.services.x_connector_auth import require_x_oauth2

    for connection in connections:
        if connection is None:
            continue
        # 409 x_reauth_required: the FE opens the X migration modal on it.
        require_x_oauth2(connection)
        if delivery_rearm.connection_needs_reconnect(connection):
            raise delivery_rearm.reconnect_required(connection)


def owned_connections(
    db: Session, user_id, connection_ids: Iterable[UUID]
) -> list[SocialConnection]:
    """The user's connections among ``connection_ids``; unknown ids are the caller's 404."""
    ids = list(dict.fromkeys(connection_ids))
    if not ids:
        return []
    return (
        db.query(SocialConnection)
        .filter(SocialConnection.id.in_(ids), SocialConnection.user_id == user_id)
        .all()
    )


def plan_auto_connections(
    db: Session, user, post_id: UUID, body
) -> tuple[list[SocialConnection], set[UUID]]:
    """The accounts a ``PUT /plans/{post_id}`` body arms for Auto-publish, and those
    of them whose automatic delivery only moves (``verify_schedule_tokens``'
    ``retimed_ids``): an auto row neither revived nor flipped to auto — the rows
    ``apply_delivery_plan`` does not count as claiming a new delivery.

    Unlocked pre-read: it only chooses what to verify. ``apply_delivery_plan``
    decides the same set again under its locks and re-runs the stored-state gate.
    """
    from app.models.post import Post
    from app.models.scheduled_post import ScheduledPost
    from app.services.scheduled_delivery_plan import REVIVED_STATUSES

    # Someone else's (or no) post answers 404 from the plan itself, before any
    # account is judged — the order the plan has always refused in.
    if db.query(Post.id).filter(Post.id == post_id, Post.user_id == user.id).scalar() is None:
        return [], set()
    connection_ids = [
        entry.social_connection_id for entry in body.create if entry.mode == "auto"
    ]
    new_ids = set(connection_ids)
    retimed_ids: set[UUID] = set()
    update_ids = [entry.scheduled_post_id for entry in body.update]
    if update_ids:
        rows = {
            row_id: (connection_id, mode, row_status)
            for row_id, connection_id, mode, row_status in db.query(
                ScheduledPost.id, ScheduledPost.social_connection_id, ScheduledPost.mode,
                ScheduledPost.status,
            ).filter(
                ScheduledPost.id.in_(update_ids),
                ScheduledPost.user_id == user.id,
                ScheduledPost.post_id == post_id,
            )
        }
        for entry in body.update:
            row = rows.get(entry.scheduled_post_id)
            if row is None or row[0] is None:
                continue
            if arms_auto(entry.mode, row[1], entry.scheduled_at):
                connection_ids.append(row[0])
                revived = entry.scheduled_at is not None and row[2] in REVIVED_STATUSES
                if revived or (entry.mode == "auto" and row[1] != "auto"):
                    new_ids.add(row[0])
                else:
                    retimed_ids.add(row[0])
    return owned_connections(db, user.id, connection_ids), retimed_ids - new_ids


def verify_schedule_tokens(
    db: Session, connections: Sequence[SocialConnection], *, retimed_ids: Iterable[UUID] = (),
) -> None:
    """Refuse a schedule whose account cannot publish, as far as free calls can tell.

    Sync, for the threadpool route handlers; call it before taking any lock.
    An account that gains a NEW automatic delivery on a network in preview its owner
    may not use (a reviewer since demoted) or on a paused one is refused
    403 ``network_not_available`` / 409 ``network_paused`` first, before any credential
    check, refresh or probe; ``retimed_ids`` are accounts whose automatic delivery already
    exists and only moves — it keeps its admission (``require_credentials``).
    Raises the reconnect error of the first dead account.
    """
    from app.models.user import User
    from app.services.networks.registry import require_network_available, require_publishing_enabled

    unique = list({connection.id: connection for connection in connections}.values())
    if not unique:
        return
    retimed = set(retimed_ids)
    for connection in unique:
        if connection.id not in retimed:
            require_network_available(db.get(User, connection.user_id), connection.platform)
            require_publishing_enabled(connection.platform)
    require_credentials(unique)
    from app.services.cloud_accounts import on_cloud
    from app.services.loop_safe_locks import run_coroutine_blocking

    # An account Postory Cloud holds has no token here: the cloud refreshes and proves it, and its state
    # (``token_status``) comes with the account, which ``require_credentials`` read above.
    held_here = [connection for connection in unique if not on_cloud(connection)]
    if held_here:
        run_coroutine_blocking(_verify_live, db, held_here)


async def _verify_live(db: Session, connections: list[SocialConnection]) -> None:
    # Refreshes run one by one: they share the request's session, and they are
    # rare (a no-op until a token nears expiry).
    for connection in connections:
        if await _refresh_if_due(db, connection) is False:
            # The refresh helper has already recorded the dead state.
            raise delivery_rearm.reconnect_required(connection)

    by_id = {connection.id: connection for connection in connections}
    to_probe = [
        (connection.id, connection.access_token)
        for connection in connections
        if connection.platform == "threads" and not _recently_proven(connection.id)
    ]
    if not to_probe:
        return
    # No transaction stays open across a network call (backend.md).
    db.commit()
    verdicts = await asyncio.gather(
        *(_probe_threads(connection_id, token) for connection_id, token in to_probe)
    )
    dead: list[SocialConnection] = []
    for (connection_id, _), verdict in zip(to_probe, verdicts):
        if verdict == _LIVE:
            _remember_live(connection_id)
        elif verdict == _DEAD:
            dead.append(by_id[connection_id])
    for connection in dead:
        _mark_threads_expired(db, connection)
    if dead:
        raise delivery_rearm.reconnect_required(dead[0])


async def _refresh_if_due(db: Session, connection: SocialConnection) -> Optional[bool]:
    """``False`` = the provider refused the grant; ``None`` = unknown, let it schedule."""
    from app.services.bluesky.token_refresh import (
        BlueskyTokenRefreshTransient,
        ensure_bluesky_token_fresh,
    )
    from app.services.token_refresh import (
        XTokenRefreshTransient,
        ensure_instagram_token_fresh,
        ensure_linkedin_token_fresh,
        ensure_threads_token_fresh,
        ensure_x_token_fresh,
    )

    try:
        if connection.platform == "x":
            return await ensure_x_token_fresh(connection, db)
        if connection.platform == "threads":
            return await ensure_threads_token_fresh(
                connection, db, finish_prepare=db.commit
            )
        if connection.platform == "bluesky":
            return await ensure_bluesky_token_fresh(connection, db)
        if connection.platform == "linkedin":
            return await ensure_linkedin_token_fresh(connection, db)
        if connection.platform == "tiktok":
            from app.services.token_refresh_tiktok import ensure_tiktok_token_fresh

            return await ensure_tiktok_token_fresh(connection, db)
        if connection.platform == "google_business":
            from app.services.token_refresh_google_business import ensure_google_business_token_fresh

            return await ensure_google_business_token_fresh(connection, db)
        if connection.platform == "youtube":
            from app.services.token_refresh_youtube import ensure_youtube_token_fresh

            return await ensure_youtube_token_fresh(connection, db)
        if connection.platform == "pinterest":
            from app.services.token_refresh_pinterest import ensure_pinterest_token_fresh

            return await ensure_pinterest_token_fresh(connection, db)
        if connection.platform == "snapchat":
            from app.services.token_refresh_snapchat import ensure_snapchat_token_fresh

            return await ensure_snapchat_token_fresh(connection, db)
        if connection.platform == "instagram":
            return await ensure_instagram_token_fresh(
                connection, db, finish_prepare=db.commit
            )
    except (XTokenRefreshTransient, BlueskyTokenRefreshTransient):
        logger.info(
            "Schedule token check: %s refresh unavailable for %s; scheduling anyway",
            connection.platform,
            connection.id,
        )
    except CodedHTTPException as exc:
        # Google (YouTube, Business Profile), TikTok, Pinterest and Snapchat say "the token
        # endpoint did not answer" as a coded 503: unknown, never a refusal. Read
        # by its code, never its message; any other code still raises.
        if exc.code != TOKEN_CHECK_UNAVAILABLE:
            raise
        logger.info(
            "Schedule token check: %s refresh unavailable for %s; scheduling anyway",
            connection.platform,
            connection.id,
        )
    return None


async def _probe_threads(connection_id: UUID, access_token: Optional[str]) -> str:
    """One free Graph read that proves the Threads token is live. Never raises."""
    from app.services.profile_refresh import THREADS_ME_URL
    from app.services.token_refresh_long_lived import (
        THREADS_TERMINAL_OAUTH_CODES,
        _oauth_error_code,
    )

    try:
        async with httpx.AsyncClient(timeout=LIVE_PROBE_TIMEOUT_SECONDS) as client:
            resp = await client.get(
                THREADS_ME_URL, params={"fields": "id", "access_token": access_token}
            )
    except Exception as exc:  # an outage or timeout never refuses a schedule
        logger.info(
            "Schedule token check: Threads probe unavailable for %s (%s); scheduling anyway",
            connection_id,
            type(exc).__name__,
        )
        return _UNKNOWN
    if resp.status_code == 200:
        return _LIVE
    # Decided by Meta's code, never its message.
    if _oauth_error_code(resp) in THREADS_TERMINAL_OAUTH_CODES:
        return _DEAD
    logger.info(
        "Schedule token check: Threads probe answered %d for %s; scheduling anyway",
        resp.status_code,
        connection_id,
    )
    return _UNKNOWN


def _mark_threads_expired(db: Session, connection: SocialConnection) -> None:
    """Record Meta's refusal the way the Threads publish path does, so every surface agrees."""
    db.refresh(connection)
    if connection.token_status == "expired":
        return
    connection.token_status = "expired"
    db.commit()
    logger.warning(
        "Threads grant rejected at schedule time — marked connection %s expired",
        connection.id,
    )


def _recently_proven(connection_id: UUID) -> bool:
    try:
        from app.services.task_redis import get_redis

        return bool(get_redis().exists(_LIVE_KEY.format(connection_id)))
    except Exception:
        # A cache read failure falls through to the probe.
        logger.warning("Schedule token check: Redis unavailable; probing", exc_info=True)
        return False


def _remember_live(connection_id: UUID) -> None:
    try:
        from app.services.task_redis import get_redis

        get_redis().set(_LIVE_KEY.format(connection_id), "1", ex=LIVE_PROOF_TTL_SECONDS)
    except Exception:
        logger.warning("Schedule token check: could not cache a live proof", exc_info=True)
