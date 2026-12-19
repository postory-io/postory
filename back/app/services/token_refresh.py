"""Token freshness for social connections.

Two flows share a single refresh primitive:

1. **Lazy refresh** (`ensure_*_token_fresh`) — called inline before authenticated
   platform API calls. Threads uses a 7-day pre-expiry window; X and Bluesky
   use short buffers suited to their short-lived access tokens. LinkedIn
   issues no refresh token: its token is good until ``token_expires_at``.

2. **Background sweep** (`refresh_expiring_tokens`) — safety net for inactive
   users whose scheduled posts fire while they're away. Driven nightly by
   Celery Beat (`app/tasks/token_refresh.py`), not by the API process.

Tokens are NEVER cleared from the DB by this module. A terminal refresh failure
only flips `token_status` to `refresh_failed`/`expired` so the UI can prompt
reconnection; transient failures preserve the connection for retry.
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import or_
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.access import connection_maintenance_eligible
from app.services.loop_safe_locks import run_coroutine_blocking, run_off_loop
from app.services.token_refresh_long_lived import (
    LINKEDIN_TOKEN_URL as LINKEDIN_TOKEN_URL,
    THREADS_REFRESH_URL as THREADS_REFRESH_URL,
    THREADS_TERMINAL_OAUTH_CODES as THREADS_TERMINAL_OAUTH_CODES,
    refresh_linkedin_token as refresh_linkedin_token,
    refresh_threads_token as refresh_threads_token,
    refresh_threads_token_detail as refresh_threads_token_detail,
)
from app.services.coded_http_error import CodedHTTPException
from app.services.token_refresh_threads import ensure_threads_token_fresh
from app.services.token_refresh_pinterest import (
    REFRESH_MARGIN as PINTEREST_REFRESH_MARGIN,
    ensure_pinterest_token_fresh,
)
from app.services.token_refresh_instagram import (
    ensure_instagram_token_fresh as ensure_instagram_token_fresh,
)
from app.services.token_refresh_linkedin import (
    ensure_linkedin_token_fresh as ensure_linkedin_token_fresh,
    expire_lapsed_linkedin_tokens as expire_lapsed_linkedin_tokens,
)
from app.services.bluesky.token_refresh import (
    BlueskyTokenRefreshTransient as BlueskyTokenRefreshTransient,
    ensure_bluesky_token_fresh as ensure_bluesky_token_fresh,
    refresh_all_bluesky_tokens as refresh_all_bluesky_tokens,
    refresh_bluesky_token as refresh_bluesky_token,
)

logger = logging.getLogger(__name__)


class XTokenRefreshTransient(Exception):
    """X access-token refresh failed *transiently* (network blip / X 5xx / timeout)
    while the access token had already lapsed.

    This is NOT a dead connection: X never rejected the refresh token (that would be
    a 400/401 → terminal ``expired``), it just couldn't be reached. The refresh token
    is very likely still valid, so the caller must RETRY later rather than force the
    user to reconnect. Kept distinct from the terminal ``expired``/``refresh_failed``
    states so a single blip during the mandatory just-in-time refresh can't
    masquerade as a real expiry.
    """

    def __init__(self, connection_id):
        self.connection_id = connection_id
        super().__init__(f"transient X token refresh failure for connection {connection_id}")


X_TOKEN_URL = "https://api.x.com/2/oauth2/token"

# X access tokens live ~2h and refresh tokens are single-use (each refresh returns
# a new one that must be persisted). A 24h sweep is useless at that cadence, so X
# refreshes LAZILY at every call site (ensure_x_token_fresh) and is deliberately
# NOT added to refresh_expiring_tokens. Refresh proactively when under this much
# runway so a multi-part thread / minutes-long video FINALIZE never crosses expiry
# mid-publish.
X_REFRESH_BUFFER_SECONDS = 900  # 15 minutes

# The token endpoint answers in ~1-2s. A tight timeout bounds how long the row lock in
# ensure_x_token_fresh is held across the call, and shrinks the window in which a
# deploy-time SIGKILL can land mid-rotation and lose the single-use refresh token.
X_REFRESH_TIMEOUT_SECONDS = 10

# Delay before re-confirming a 400 from the token endpoint (see refresh_x_token).
X_REFRESH_RETRY_DELAY_SECONDS = 1.0

# Background sweep cadence. The lazy path covers active users — this is just a
# floor for inactive users whose tokens would otherwise silently lapse.
REFRESH_INTERVAL_HOURS = 24

# How close to expiry we start refreshing. Threads gives a 60-day token, so
# 7 days of slack covers a long weekend + a few retries.
REFRESH_THRESHOLD_DAYS = 7

# If a refresh fails but the token still has more than this many days left,
# we soft-fail: log a warning and keep the existing token usable. Only flip
# to refresh_failed once we're inside this final window.
HARD_FAIL_WINDOW_DAYS = 1

# The profile sweep fires on every process start, and uvicorn --reload restarts
# the process on every file save in dev — dozens of full sweeps (one X API call
# per connection each) within minutes, which trips X rate limits. Debounce via
# a Redis NX key so a sweep runs at most once per window regardless of restarts.
PROFILE_SWEEP_DEBOUNCE_HOURS = 6
_PROFILE_SWEEP_KEY = "profile_refresh:last_sweep"


def _claim_profile_sweep() -> bool:
    """Atomically claim the right to run a profile sweep this window.

    Fails open (returns True) when Redis is unreachable so a Redis outage
    never stops profile refreshes.
    """
    try:
        from app.services.task_redis import get_redis

        claimed = get_redis().set(
            _PROFILE_SWEEP_KEY,
            datetime.now(timezone.utc).isoformat(),
            nx=True,
            ex=PROFILE_SWEEP_DEBOUNCE_HOURS * 3600,
        )
        return bool(claimed)
    except Exception:
        logger.warning("Redis unavailable for profile-sweep debounce — running sweep")
        return True


def _release_profile_sweep() -> None:
    """Give the claim back after a sweep that never actually ran.

    The claim is taken *before* the sweep, so a sweep that dies on a transient
    (mid-deploy schema mismatch) would otherwise hold the window for
    PROFILE_SWEEP_DEBOUNCE_HOURS while the loop sleeps 24h — profiles would go
    a full day unrefreshed over a deploy. Releasing lets the next boot retry.
    """
    try:
        from app.services.task_redis import get_redis

        get_redis().delete(_PROFILE_SWEEP_KEY)
    except Exception:
        logger.warning("Could not release profile-sweep claim — it expires in %dh",
                       PROFILE_SWEEP_DEBOUNCE_HOURS)


async def _x_refresh_request(connection_id, refresh_token: str) -> dict | None:
    """Single attempt against the X token endpoint. See refresh_x_token for the
    return contract; this helper never retries."""
    import base64
    from app.config import settings

    basic = base64.b64encode(
        f"{settings.x_client_id}:{settings.x_client_secret}".encode()
    ).decode()
    try:
        async with httpx.AsyncClient(timeout=X_REFRESH_TIMEOUT_SECONDS) as client:
            resp = await client.post(
                X_TOKEN_URL,
                data={"grant_type": "refresh_token", "refresh_token": refresh_token},
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
        if resp.status_code == 200:
            data = resp.json()
            return {
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token"),
                "expires_in": int(data.get("expires_in") or 7200),
                "scope": data.get("scope"),
            }
        if resp.status_code in (400, 401):
            logger.warning(
                "X token refresh rejected for connection %s: status=%d body=%s",
                connection_id, resp.status_code, resp.text[:200],
            )
            return {"dead": True}
        logger.warning(
            "X token refresh transient failure for connection %s: status=%d",
            connection_id, resp.status_code,
        )
        return None
    except httpx.TransportError as e:
        # A network blip is an outcome the caller handles, not a bug: no traceback.
        logger.info(
            "X token refresh transport failure for connection %s: %s",
            connection_id, type(e).__name__,
        )
        return None
    except Exception:
        logger.exception("X token refresh error for connection %s", connection_id)
        return None


async def refresh_x_token(connection_id, refresh_token: str) -> dict | None:
    """Refresh a single X OAuth 2.0 access token via the confidential-client grant.

    Returns:
      - ``{"access_token", "refresh_token", "expires_in", "scope"}`` on success. X rotates
        the refresh token (single-use), so the caller MUST persist the returned
        ``refresh_token``.
      - ``{"dead": True}`` after two 400/401 rejections. The user must reconnect.
      - ``None`` on a transient failure (network / 5xx) — keep the current token.

    Every 400/401 is confirmed once because X can reject a healthy rotation
    transiently and marking ``expired`` forces a reconnect. X's invalid-token
    body carries only the generic ``invalid_request`` code, so its sentence was
    the only tell — and no code decides by a provider's words: a
    dead token costs one more OAuth call. 400 + transient stays transient:
    never kill on ambiguous evidence.
    """
    result = await _x_refresh_request(connection_id, refresh_token)
    if not (result and result.get("dead")):
        return result
    await asyncio.sleep(X_REFRESH_RETRY_DELAY_SECONDS)
    retry = await _x_refresh_request(connection_id, refresh_token)
    if retry is None:
        logger.warning(
            "X refresh 400 for connection %s not confirmed (retry was transient) — "
            "treating as transient", connection_id,
        )
        return None
    return {"dead": True} if retry.get("dead") else retry


async def ensure_x_token_fresh(conn: SocialConnection, db) -> bool:
    """Refresh an X OAuth 2.0 access token inline if it's near expiry.

    Returns True if the token is usable for an immediate API call, False if the
    connection is dead (caller should surface a reconnect prompt). Safe to call
    before every X API call — a no-op when the token still has runway.

    No-op (returns True) for legacy OAuth 1.0a rows: those never expire and are
    blocked from API usage by the forced-reconnect gate elsewhere, so this must
    not interfere with them.

    Concurrency: X refresh tokens are single-use, so two simultaneous publishes on
    the same connection must not both refresh (the second would clobber the first's
    rotated token). The slow path serializes per-connection with SELECT ... FOR
    UPDATE — the loser blocks until the winner commits the rotated token, then re-reads
    it and takes the fast path. Lock, refresh and commit share one worker thread.
    """
    if getattr(conn, "auth_version", None) != "oauth2":
        return True  # legacy OAuth 1.0a — never expires; gated elsewhere
    if not conn.access_token:
        return False
    if conn.token_status == "refresh_failed":
        return False
    if not conn.refresh_token:
        # No refresh token (shouldn't happen with offline.access) — let the API 401.
        return True

    now = datetime.now(timezone.utc)
    buffer = timedelta(seconds=X_REFRESH_BUFFER_SECONDS)
    # Fast path (no lock): the overwhelming majority of calls.
    if conn.token_expires_at and conn.token_expires_at > now + buffer:
        return True
    # A row lock held across an on-loop await freezes the worker (see db_locks.py).
    return await run_off_loop(_refresh_x_under_row_lock, conn, db, buffer)


def _refresh_x_under_row_lock(
    conn: SocialConnection, db, buffer: timedelta, *, force: bool = False
) -> bool:
    """ensure_x_token_fresh's slow path, in a worker thread; the HTTP call gets a private loop.

    ``force`` skips the still-fresh short-circuit: the refresh itself is the probe of
    whether X still honours the grant (token_refresh_x_siblings).
    """
    # Serialize per-connection so a concurrent publish can't spend the same refresh token.
    db.refresh(conn, with_for_update=True)
    now = datetime.now(timezone.utc)
    if force and (conn.token_status != "valid" or not conn.refresh_token):
        db.commit()  # died or changed while we waited for the lock; nothing to probe
        return False
    if not force and conn.token_expires_at and conn.token_expires_at > now + buffer:
        db.commit()  # a concurrent worker already refreshed; release lock
        return True

    result = run_coroutine_blocking(refresh_x_token, conn.id, conn.refresh_token)
    if result is None:
        # Transient failure (network blip / X 5xx / timeout) — X did NOT reject the
        # refresh token, we just couldn't reach it. If the current access token
        # hasn't expired yet, keep using it and retry the refresh next call.
        if conn.token_expires_at and conn.token_expires_at > now:
            db.commit()
            # INFO: nothing degraded; an outage outliving the token warns below.
            logger.info(
                "X refresh transient-failed for %s; current token still valid, keeping it",
                conn.id,
            )
            return True
        # Access token already lapsed AND X was unreachable. This is NOT a dead
        # connection — the refresh token is very likely still valid — so we must
        # not flip a terminal state (refresh_failed short-circuits all future
        # refresh attempts) or force a reconnect. Release the lock without any
        # state change and signal a retryable condition so the caller retries.
        db.rollback()
        logger.warning(
            "X refresh transient-failed for %s (access token expired) — retryable, "
            "not marking dead",
            conn.id,
        )
        raise XTokenRefreshTransient(conn.id)

    if result.get("dead"):
        conn.token_status = "expired"
        db.commit()
        logger.error(
            "X refresh token revoked/expired for %s — marking expired",
            conn.id,
            extra={
                "failure_kind": "x_refresh_grant_dead",
                "connection_id": str(conn.id),
                "user_id": str(conn.user_id),
                "platform": "x",
            },
        )
        return False

    conn.access_token = result["access_token"]
    if result.get("refresh_token"):
        conn.refresh_token = result["refresh_token"]  # persist the rotated (single-use) token
    if result.get("scope"):
        # Replaced, never merged; a response without ``scope`` keeps the stored one.
        conn.granted_scopes = result["scope"]
    conn.token_expires_at = now + timedelta(seconds=result["expires_in"])
    conn.token_refreshed_at = now
    conn.token_status = "valid"
    db.commit()
    logger.info("Lazy-refreshed X token for connection %s", conn.id)
    return True


def _in_refresh_window(conn: SocialConnection, now: datetime) -> bool:
    """True when the token is still valid but within the 7-day refresh window."""
    if conn.token_expires_at is None:
        return False
    return now < conn.token_expires_at <= now + timedelta(days=REFRESH_THRESHOLD_DAYS)


def _alive_status_filter():
    """SQL filter: skip connections already marked dead.

    NULL token_status is treated as 'valid' (default for legacy rows).
    """
    return or_(
        SocialConnection.token_status.is_(None),
        SocialConnection.token_status == "valid",
    )


async def refresh_expiring_tokens():
    """Background sweep: refresh tokens about to lapse for inactive users.

    Filters out:
      - already-expired tokens (refresh API can't recover them anyway), except
        Pinterest's: its refresh token outlives the access token
      - connections marked refresh_failed/expired (user must reconnect)
    """
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        threshold = now + timedelta(days=REFRESH_THRESHOLD_DAYS)

        threads_conns = (
            db.query(SocialConnection, User)
            .join(User, User.id == SocialConnection.user_id)
            .filter(
                SocialConnection.platform == "threads",
                SocialConnection.access_token.isnot(None),
                SocialConnection.token_expires_at.isnot(None),
                SocialConnection.token_expires_at > now,
                SocialConnection.token_expires_at < threshold,
                _alive_status_filter(),
            )
            .all()
        )

        if threads_conns:
            logger.info("Background sweep: %d Threads tokens to refresh", len(threads_conns))
            for conn, user in threads_conns:
                db.refresh(user)
                if not connection_maintenance_eligible(user):
                    continue
                await ensure_threads_token_fresh(conn, db)

        # Instagram Login rows only: a Page token (through Facebook) has no expiry.
        instagram_conns = (
            db.query(SocialConnection, User)
            .join(User, User.id == SocialConnection.user_id)
            .filter(
                SocialConnection.platform == "instagram",
                SocialConnection.access_token.isnot(None),
                SocialConnection.token_expires_at.isnot(None),
                SocialConnection.token_expires_at > now,
                SocialConnection.token_expires_at < threshold,
                _alive_status_filter(),
            )
            .all()
        )
        if instagram_conns:
            logger.info("Background sweep: %d Instagram tokens to refresh", len(instagram_conns))
            for conn, user in instagram_conns:
                db.refresh(user)
                if not connection_maintenance_eligible(user):
                    continue
                await ensure_instagram_token_fresh(conn, db)

        # No refresh grant (a standard app): a lapsed token is dead, never fresh.
        expire_lapsed_linkedin_tokens(db, now)
        linkedin_conns = (
            db.query(SocialConnection, User)
            .join(User, User.id == SocialConnection.user_id)
            .filter(
                SocialConnection.platform == "linkedin",
                SocialConnection.access_token.isnot(None),
                SocialConnection.refresh_token.isnot(None),
                SocialConnection.token_expires_at.isnot(None),
                SocialConnection.token_expires_at > now,
                SocialConnection.token_expires_at < threshold,
                _alive_status_filter(),
            )
            .all()
        )

        if linkedin_conns:
            logger.info("Background sweep: %d LinkedIn tokens to refresh", len(linkedin_conns))
            for conn, user in linkedin_conns:
                db.refresh(user)
                if not connection_maintenance_eligible(user):
                    continue
                await ensure_linkedin_token_fresh(conn, db)

        # Pinterest rotates its refresh token, which dies 60 days after the last refresh:
        # an account idle that long loses its grant unless this pass renews it. No
        # ``> now`` filter — a lapsed access token is still renewable while the
        # refresh token lives. A refused grant becomes refresh_failed (the reconnect alert).
        pinterest_conns = (
            db.query(SocialConnection, User)
            .join(User, User.id == SocialConnection.user_id)
            .filter(
                SocialConnection.platform == "pinterest",
                SocialConnection.access_token.isnot(None),
                SocialConnection.refresh_token.isnot(None),
                SocialConnection.token_expires_at.isnot(None),
                SocialConnection.token_expires_at < now + PINTEREST_REFRESH_MARGIN,
                _alive_status_filter(),
            )
            .all()
        )
        if pinterest_conns:
            logger.info("Background sweep: %d Pinterest tokens to refresh", len(pinterest_conns))
            for conn, user in pinterest_conns:
                db.refresh(user)
                if not connection_maintenance_eligible(user):
                    continue
                try:
                    await ensure_pinterest_token_fresh(conn, db)
                except CodedHTTPException as exc:
                    if exc.status_code != 503:
                        raise
                    # Pinterest did not answer: the next night retries; the grant is untouched.
                    logger.warning("Pinterest token refresh unavailable for connection %s", conn.id)

        # Bluesky is deliberately NOT swept here. Its access tokens live 60
        # minutes. It has its own entitlement-gated daily sweep and a just-in-time
        # refresh before authenticated actions.
    except (ProgrammingError, OperationalError) as e:
        # This startup sweep runs its first pass the instant `back` boots. During
        # a deploy the new image can boot a beat before its Alembic migration
        # runs (`up -d` before `alembic upgrade`), so
        # a SELECT over the ORM model hits a column that doesn't exist yet
        # (UndefinedColumn) — or a momentary DB blip. It self-heals on the next
        # sweep once the schema catches up, so log at warning to keep this benign,
        # deploy-window transient out of error tracking instead of paging on it.
        logger.warning(
            "refresh_expiring_tokens skipped this pass — transient DB error, "
            "likely a mid-deploy schema mismatch that self-heals: %s", e,
        )
        db.rollback()
    except Exception:
        logger.exception("Error in refresh_expiring_tokens")
        db.rollback()
    finally:
        db.close()


# The loop that used to drive `refresh_expiring_tokens` + the profile sweep from `app.main.lifespan`
# lives on Celery Beat now (`app/tasks/token_refresh.py`). It cannot come back: the API runs
# `--workers 4`, so a lifespan loop would be four concurrent sweeps racing over single-use tokens.
