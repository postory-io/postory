"""The account's voice on the AI-profile tab: its settings payload and the paid rebuild.

One builder, so the user's ``GET /accounts/{id}/settings`` and any other view of
the same account cannot drift on what the voice fields mean.

"Refresh writing profile" is a ``voice`` run of the refresh core (``x_data.refresh.start_paid_run``):
it holds the price under the connection's fence and refuses a short balance before
anything is written. The core does not queue a voice run; :func:`execute_voice_run`
executes it after the response and lands it — charged only when a profile was built,
0 when the model call failed.
"""

from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy.orm import Session

from app.schemas.connectors import AccountSettingsResponse
from app.services.voice_corpus import archive_voice, voice_corpus_counts
from app.services.voice_profile import render_voice_profile, voice_ready

logger = logging.getLogger(__name__)


def account_settings_response(db: Session, connection) -> AccountSettingsResponse:
    """The connection's AI-profile settings with its voice counts, profile text and
    whether a "Refresh writing profile" run is live."""
    from app.services.x_data import pricing, runs
    from app.services.x_data.voice import VOICE_MIN_POSTS

    posts, replies = voice_corpus_counts(db, connection)
    response = AccountSettingsResponse.model_validate(connection)
    response.voice_profile_text = render_voice_profile(connection.voice_profile)
    response.voice_post_count = posts
    response.voice_reply_count = replies
    response.voice_ready = voice_ready(db, connection, posts)
    response.voice_min_posts = VOICE_MIN_POSTS
    response.voice_buildable = archive_voice(db, connection.id, connection.platform)
    live = runs.active_run_for(db, connection.id)
    response.voice_refresh_active = live is not None and live.kind == "voice"
    response.data_refresh_active = live is not None and live.kind != "voice"
    response.voice_refresh_price = float(pricing.VOICE_PRICE)
    return response


def apply_settings_update(connection, update: dict) -> None:
    """A validated ``AccountSettingsUpdate`` dump written onto ``connection`` (uncommitted).
    The posting language is the user's own choice, marked so no read overwrites it."""
    from app.agents.graph.pipeline.account_language import set_user_language

    update = dict(update)
    if "posting_language" in update:
        set_user_language(connection, update.pop("posting_language"))
    for field, value in update.items():
        setattr(connection, field, value)


def save_settings(db: Session, connection, update: dict) -> tuple[AccountSettingsResponse, bool]:
    """A validated ``AccountSettingsUpdate`` dump saved on ``connection``, and its answer:
    the one write of the account page's ``PUT /accounts/{id}/settings`` and MCP's
    ``update_instructions``. A posting language sent back to
    automatic claims the page's one read of it: True — the caller runs
    :func:`read_card_language` after its answer (``posting_language_reading``)."""
    apply_settings_update(connection, update)
    db.commit()
    db.refresh(connection)
    response = account_settings_response(db, connection)
    reading = False
    if "posting_language" in update:
        reading = bool(start_language_read(connection, response.voice_post_count, force=True))
        response.posting_language_reading = reading
    return response, reading


def start_language_read(connection, post_count: int, force: bool = False) -> Optional[bool]:
    """Claim a read of the account's posting language for the Writing profile card when it
    was never read: existing accounts fill in on their first view, one call
    each. True: claimed, the caller runs ``read_card_language`` after its response; False:
    one is running; None: no read (read already, the user's, too few posts, or one just ran).
    ``force``: the user's "Detect from posts" — read now, whatever a card view read before."""
    from app.agents.graph.pipeline.account_language import card_read_due, start_detection

    return start_detection(connection.id, force=force) if card_read_due(connection, post_count) else None


async def read_card_language(connection_id) -> None:
    from app.agents.graph.pipeline.account_language import detect_posting_language

    await detect_posting_language(str(connection_id))


class VoiceNeedsPosts(ValueError):
    """Under :data:`x_data.voice.VOICE_MIN_POSTS` archive posts with text: no profile
    can be built (LinkedIn, with no archive, has 0). Nothing was written."""

    code = "voice_needs_posts"

    def __init__(self, posts: int, minimum: int):
        super().__init__(f"{posts} posts, a writing profile needs {minimum}")
        self.posts = posts
        self.minimum = minimum


def require_voice_posts(db: Session, connection) -> int:
    """The account's archive posts with text; :class:`VoiceNeedsPosts` under the minimum."""
    from app.services.x_data.voice import VOICE_MIN_POSTS

    posts = voice_corpus_counts(db, connection)[0]
    if posts < VOICE_MIN_POSTS:
        raise VoiceNeedsPosts(posts, VOICE_MIN_POSTS)
    return posts


def start_voice_refresh(db: Session, connection, user, *, trigger: str = "user", idempotency_key=None):
    """The live or new paid ``voice`` run for ``connection`` — THE entry of "Refresh
    writing profile": the account page (``trigger="user"``), MCP and ``/api/v1``
    (``"mcp"``) call it.

    Raises :class:`VoiceNeedsPosts` (checked first, before any lock or hold), then what
    ``start_paid_run`` raises: ``CreditShortfall`` / ``LimitExceeded`` (no credits),
    ``runs.ActiveRunConflict`` (a data refresh is running), ``RefreshNotSupported``
    (LinkedIn), ``runs.XUserIdMissing``, ``AtCapacity`` (X's data provider wall).
    A live ``voice`` run is returned as is (joined, nothing held again).
    ``idempotency_key``: a NEW run carries it, so its caller can find it again.
    """
    from app.services.x_data.refresh import start_paid_run

    require_voice_posts(db, connection)
    return start_paid_run(
        db, connection, kind="voice", trigger=trigger, user=user, idempotency_key=idempotency_key,
    )


#: Builds started by :func:`spawn_voice_run`, held so the loop does not drop them.
_SPAWNED: set = set()


def spawn_voice_run(run_id) -> None:
    """Run :func:`execute_voice_run` on the running loop, detached from the caller's task.

    For MCP and ``/api/v1``: a client that drops its call cancels
    its request, never the build — the task claims, builds and lands the run (charged
    only when a profile was built), as the web route's background task does; a run whose
    process died is landed at 0 by the reaper (``runs.fail_stale_runs``). A second
    spawn of the same run is a no-op: only one caller claims a pending run.
    """
    import asyncio

    task = asyncio.get_running_loop().create_task(execute_voice_run(run_id), name=f"voice-run:{run_id}")
    _SPAWNED.add(task)
    task.add_done_callback(_SPAWNED.discard)


def _claim(db: Session, run_id):
    """The run's connection once this caller claimed the pending run, else None."""
    from app.models.social_connection import SocialConnection
    from app.models.x_import import XImportRun
    from app.services.x_data import runs

    if not runs.mark_running(db, run_id):
        return None  # already running elsewhere, cancelled or landed
    run = db.get(XImportRun, run_id)
    connection = db.get(SocialConnection, run.social_connection_id) if run else None
    if connection is None:
        _land(db, run_id, built=False)
    return connection


def _land(db: Session, run_id, *, built: bool) -> None:
    from app.services.x_data import runs

    if built:
        runs.finalize_run(db, run_id, status="completed", delivered=True)
    else:
        runs.finalize_run(
            db, run_id, status="failed", error_code="voice_not_built",
            error_message="The writing profile could not be built this time.",
        )


async def execute_voice_run(run_id) -> None:
    """Build the profile for a claimed ``voice`` run and land it; every exit lands the row."""
    from app.database import SessionLocal
    from app.services.loop_safe_locks import run_off_loop
    from app.services.x_data import voice

    db = SessionLocal()
    try:
        connection = await run_off_loop(_claim, db, run_id)
        if connection is None:
            return
        try:
            built = await voice.refresh_voice_if_due(db, connection, force=True)
        except Exception:
            logger.error("account_voice: voice run %s failed", run_id, exc_info=True)
            db.rollback()
            built = False
        # Off the loop: settling the hold waits on the credit lock.
        await run_off_loop(_land, db, run_id, built=built)
    finally:
        db.close()


__all__ = [
    "VoiceNeedsPosts", "account_settings_response", "apply_settings_update", "execute_voice_run",
    "read_card_language", "require_voice_posts", "save_settings", "spawn_voice_run", "start_language_read",
    "start_voice_refresh",
]
