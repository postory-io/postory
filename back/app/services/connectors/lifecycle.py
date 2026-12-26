"""Threads connect / retry, and disconnect for every platform.

``connect_threads`` and ``retry_threads_analysis`` read
``exchange_threads_token`` and ``run_threads_background_analysis`` from THIS
module's namespace at call time, so a test fakes them here
(``app.services.connectors.lifecycle``).
"""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.connection_analysis_reaper import analysis_inflight_cutoff
from app.services.connection_processing_issue import clear_issue
from app.services.connectors.background_analysis import run_threads_background_analysis
from app.services.connectors.threads_oauth import (
    _consume_threads_state,
    exchange_threads_token,
    threads_scopes,
)
from app.services.social_account_ownership import (
    claim_social_account,
    enforce_new_social_account_limit,
    translate_social_account_integrity_error,
)
from app.services import edition_data
from app.services import publish_failure_codes as failure_codes
from app.services.publish_failure_codes import with_failure_code

logger = logging.getLogger(__name__)


async def run_connect_refresh_task(connection_id) -> None:
    """The free connect refresh, after the analysis (``x_data.connect``): free
    only while the account has never had a successful refresh, on connect,
    reconnect and retry alike. A function-local import: ``x_data`` imports the
    connectors package."""
    from app.services.x_data.connect import run_connect_refresh_task as task

    await task(connection_id)


async def connect_threads(
    db: Session,
    user_id: UUID,
    code: str,
    background_tasks: BackgroundTasks,
    state: str | None = None,
) -> SocialConnection:
    """Complete Threads OAuth flow (fast) and schedule background analysis."""
    # CSRF gate first: never spend the authorization code on a callback that this
    # user did not start.
    _consume_threads_state(user_id, state)
    # Phase 1: Token exchange + profile (fast)
    data = await exchange_threads_token(code)

    refreshed_at = datetime.now(timezone.utc)
    expires_at = refreshed_at + timedelta(seconds=data["expires_in"])

    # Upsert: update if same platform_user_id exists, create if not
    existing, ownership_exempt = claim_social_account(
        db,
        user_id=user_id,
        platform="threads",
        platform_user_id=data["profile"].get("id"),
    )
    # Threads answers no scope list: record what this user's authorize URL
    # asked (``threads_scopes``; claim_social_account loaded the user).
    from app.services.networks.registry import preview_access

    owner = db.get(User, user_id)
    granted_scopes = " ".join(threads_scopes(preview_access(owner)))

    if existing:
        existing.access_token = data["access_token"]
        existing.granted_scopes = granted_scopes
        existing.token_expires_at = expires_at
        existing.token_refreshed_at = refreshed_at
        existing.token_status = "valid"
        existing.platform_user_id = data["profile"].get("id")
        existing.platform_username = data["profile"].get("username")
        existing.platform_display_name = data["profile"].get("name")
        existing.platform_avatar_url = data["profile"].get(
            "threads_profile_picture_url"
        )
        existing.verified_type = "blue" if data["profile"].get("is_verified") else None
        existing.bio = data["profile"].get("threads_biography")
        existing.ownership_exempt = ownership_exempt
        existing.processing_status = "processing"
        clear_issue(existing)
        existing.processing_stage = "fetching_posts"
        existing.posts_fetched_count = 0
        db.commit()
        db.refresh(existing)
        existing.is_reconnect = True  # transient; consumed by route handler for analytics
        background_tasks.add_task(
            run_threads_background_analysis, user_id, existing.id,
            skip_profile_fetch=True, capture_analytics=True,
        )
        background_tasks.add_task(run_connect_refresh_task, existing.id)
        return existing

    # Net-new account: enforce the plan-based social-account cap. Reconnect-safe
    # (the existing-row branch above already returned), and the check itself
    # double-guards by (user_id, platform_user_id). Raises LimitExceeded (429),
    # releasing the ownership lock first (see db_locks.py).
    enforce_new_social_account_limit(
        db, user_id=user_id, platform="threads", platform_user_id=data["profile"].get("id")
    )

    connection = SocialConnection(
        user_id=user_id,
        platform="threads",
        platform_user_id=data["profile"].get("id"),
        ownership_exempt=ownership_exempt,
        platform_username=data["profile"].get("username"),
        platform_display_name=data["profile"].get("name"),
        platform_avatar_url=data["profile"].get("threads_profile_picture_url"),
        verified_type="blue" if data["profile"].get("is_verified") else None,
        bio=data["profile"].get("threads_biography"),
        last_posts=None,
        access_token=data["access_token"],
        granted_scopes=granted_scopes,
        token_expires_at=expires_at,
        token_refreshed_at=refreshed_at,
        token_status="valid",
        processing_status="processing",
        processing_error=None,
        processing_stage="fetching_posts",
        posts_fetched_count=0,
    )
    db.add(connection)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        translate_social_account_integrity_error(exc, platform="threads")
    db.refresh(connection)
    connection.is_reconnect = False  # transient; consumed by route handler for analytics

    background_tasks.add_task(
        run_threads_background_analysis, user_id, connection.id,
        skip_profile_fetch=True, capture_analytics=True,
    )
    background_tasks.add_task(run_connect_refresh_task, connection.id)
    return connection


async def retry_threads_analysis(
    db: Session, user_id: UUID, connection_id: UUID, background_tasks: BackgroundTasks
) -> SocialConnection:
    """Retry background analysis for an existing Threads connection."""
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
            # Another network's id must never run the Threads analysis on its
            # token — it fails as "Threads authorization expired" and marks
            # that row expired (a LinkedIn card's Refresh Data).
            SocialConnection.platform == "threads",
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No Threads connection found",
        )
    if not connection.access_token:
        raise with_failure_code(HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No access token available. Please reconnect Threads.",
            ), failure_codes.AUTH)

    # A run that is still heartbeating is alive — spawning a second concurrent
    # run would double the provider fetches and race the row writes. A stalled
    # run stops heartbeating, so a genuine retry passes this within minutes.
    if connection.processing_status == "processing" and (
        connection.updated_at or connection.created_at
    ) >= analysis_inflight_cutoff():
        return connection

    connection.processing_status = "processing"
    clear_issue(connection)
    connection.processing_stage = "fetching_posts"
    connection.posts_fetched_count = 0
    db.commit()
    db.refresh(connection)

    background_tasks.add_task(
        run_threads_background_analysis, user_id, connection.id,
        capture_analytics=True,
    )
    background_tasks.add_task(run_connect_refresh_task, connection.id)
    return connection


def _cleanup_session_state(db: Session, user_id: UUID, connection_id_str: str) -> None:
    """Remove references to a disconnected social connection from session state.

    ``sessions`` is ADK's table: google-adk creates ``state`` as ``json`` on a new
    database (DynamicJSON keeps key order), while older databases have ``jsonb``.
    Every jsonb operator here reads ``state::jsonb``; the result assigns back to
    either column type (jsonb -> json is an assignment cast).
    """
    user_id_str = str(user_id)

    # 1. Where it is the chat's main account and others of the chat live on, the next one is the main one.
    _next_mains(db, user_id, connection_id_str)

    # 2. Clear session-level binding (nothing live left, or an AI app's chat)
    db.execute(
        text("""
            UPDATE sessions
            SET state = state::jsonb || '{"social_connection_id": null, "social_connection_platform": null, "social_connection_username": null, "social_connection_avatar_url": null}'::jsonb
            WHERE app_name = 'postory' AND user_id = :user_id
              AND state->>'social_connection_id' = :connection_id
        """),
        {"user_id": user_id_str, "connection_id": connection_id_str},
    )

    # 3. Take it out of the chat's default accounts and their contexts ("Write for", sessions/accounts.py).
    # An older chat's dead ids: agents/shared/connected_accounts.drop_disconnected.
    db.execute(
        text("""
            UPDATE sessions
            SET state = (state::jsonb #- ARRAY['_account_contexts', CAST(:connection_id AS text)])
                || CASE WHEN jsonb_typeof(state::jsonb->'social_connection_ids') = 'array'
                        THEN jsonb_build_object('social_connection_ids',
                             (state::jsonb->'social_connection_ids') - CAST(:connection_id AS text))
                        ELSE '{}'::jsonb END
            WHERE app_name = 'postory' AND user_id = :user_id
              AND (state::jsonb->'social_connection_ids' ? :connection_id
                   OR state::jsonb->'_account_contexts' ? :connection_id)
        """),
        {"user_id": user_id_str, "connection_id": connection_id_str},
    )

    # 4. Take it off the posts (posts[] and archived_posts[]) whose own main account it is.
    _take_off_posts(db, user_id, connection_id_str)


def _next_mains(db: Session, user_id: UUID, connection_id_str: str) -> None:
    """Each chat whose main account it was, on its next live one (``account_set.next_main``: no post moves), under
    the row locks of :func:`_take_off_posts`."""
    from app.services.sessions.account_set import next_main, user_account_ids

    chats = db.execute(
        text("""
            SELECT id, state FROM sessions
            WHERE app_name = 'postory' AND user_id = :user_id AND state->>'social_connection_id' = :connection_id
            ORDER BY id FOR UPDATE
        """),
        {"user_id": str(user_id), "connection_id": connection_id_str},
    ).mappings().all()
    user = db.get(User, user_id) if chats else None
    if user is None:
        return
    live = user_account_ids(db, user_id) - {connection_id_str}
    written: dict = {}
    for chat in chats:
        _merge_state(db, user_id, chat["id"], next_main(db, user, chat["state"], live, written))


def _merge_state(db: Session, user_id: UUID, session_id: str, delta: dict) -> None:
    if not delta:
        return
    db.execute(
        text("""
            UPDATE sessions SET state = state::jsonb || CAST(:delta AS jsonb)
            WHERE app_name = 'postory' AND user_id = :user_id AND id = :id
        """),
        {"user_id": str(user_id), "id": session_id, "delta": json.dumps(delta)},
    )


def _take_off_posts(db: Session, user_id: UUID, connection_id_str: str) -> None:
    """Each chat's posts off their gone main account (``account_set.off_gone_main``). The rows are locked, so no
    turn's write is lost between the read and the write; the connection's own row may still be unflushed."""
    from app.services.sessions.account_set import off_gone_main, user_account_ids

    keys = ("posts", "archived_posts")
    holds = {key: json.dumps({key: [{"social_connection_id": connection_id_str}]}) for key in keys}
    chats = db.execute(
        text("""
            SELECT id, state->'posts' AS posts, state->'archived_posts' AS archived_posts FROM sessions
            WHERE app_name = 'postory' AND user_id = :user_id
              AND (state::jsonb @> CAST(:posts AS jsonb) OR state::jsonb @> CAST(:archived_posts AS jsonb))
            ORDER BY id FOR UPDATE
        """),
        {"user_id": str(user_id), **holds},
    ).mappings().all()
    if not chats:
        return
    live = user_account_ids(db, user_id) - {connection_id_str}
    for chat in chats:
        delta = {
            key: [off_gone_main(p, live) if isinstance(p, dict)
                  and p.get("social_connection_id") == connection_id_str else p for p in chat[key]]
            for key in keys if isinstance(chat[key], list)
        }
        _merge_state(db, user_id, chat["id"], delta)


#: The account's Platform Data on the rows that outlive its connection (their FK is
#: SET NULL because each is a credit or publish meter). The meters read only ids,
#: owner, status, funding, timing and ``handle_only``; everything the network told
#: us goes. ``platform_deletions.platform_post_id`` is NOT NULL and unique per
#: delivery: it becomes ``removed:<row id>``, so the history still shows the post
#: as deleted from its network.
_FORGET_PLATFORM_DATA = (
    """
    UPDATE publish_tasks
    SET platform_post_id = NULL, platform_post_url = NULL, platform_post_ids = '[]'::jsonb
    WHERE social_connection_id = :cid
      AND (platform_post_id IS NOT NULL OR platform_post_url IS NOT NULL
           OR platform_post_ids <> '[]'::jsonb)
    """,
    """
    UPDATE platform_deletions SET platform_post_id = 'removed:' || id::text, last_error = NULL
    WHERE social_connection_id = :cid AND platform_post_id NOT LIKE 'removed:%'
    """,
)


def forget_platform_data(db: Session, connection_id: UUID) -> None:
    """Clear the account's network data from the rows that outlive its removal
    (no commit; in the disconnect's own transaction, before the row's delete)."""
    for statement in (*edition_data.FORGET_PLATFORM_DATA, *_FORGET_PLATFORM_DATA):
        db.execute(text(statement), {"cid": str(connection_id)})


def _forget_transfer(db: Session, connection: SocialConnection) -> None:
    """Drop the network's upload checkpoint (its post id, media id and link) from the publish
    rows that outlive the account. After its live deliveries are failed: none retries it now."""
    from app.services.publish.async_delivery import is_async, state_key

    if is_async(connection.platform):
        db.execute(text("""
            UPDATE publish_tasks SET confirmed_settings = NULLIF(confirmed_settings - :key, '{}'::jsonb)
            WHERE social_connection_id = :cid AND jsonb_exists(confirmed_settings, :key)
        """), {"cid": str(connection.id), "key": state_key(connection.platform)})


async def disconnect_connection(
    db: Session,
    user_id: UUID,
    connection_id: UUID,
    background_tasks: BackgroundTasks | None,
    *,
    revoke: bool = True,
) -> None:
    """Remove a social connection by ID; ``revoke=False``: its grant is already dead."""
    connection = (
        db.query(SocialConnection)
        .filter(
            SocialConnection.id == connection_id,
            SocialConnection.user_id == user_id,
        )
        .first()
    )
    if not connection:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Connection not found",
        )
    conn_id_str = str(connection.id)

    # Snapshot the credentials BEFORE the delete: after delete+commit the ORM
    # instance is expired and reading access_token re-queries a deleted row.
    from app.services.connector_revoke import enqueue_revoke, snapshot_connection

    revoke_target = snapshot_connection(connection)

    # Cancel a live X account-data run BEFORE anything else touches the row.
    # Only ProfileAuditRun was cancelled here, so a running import kept paying
    # for provider pages after the connection was gone — and then broke: the
    # archive insert's foreign key fails, the session sits in a failed
    # transaction, and even the run's own error landing cannot commit, so the
    # row was left `running` for the five-minute reaper. `request_cancel`
    # commits; a running walk sees the flag at its next page boundary and lands
    # cancelled, settled for what it imported, while a pending one dies at once
    # charging nothing. Function-local import: `x_data` imports this package
    # (voice enrichment), so a module-level import would be a cycle.
    from app.services.x_data import runs as x_data_runs

    live_data_run = x_data_runs.active_run_for(db, connection.id)
    if live_data_run is not None:
        x_data_runs.request_cancel(db, live_data_run)

    stale_tasks = edition_data.disconnect(db, connection)
    # What the network gave us about the account goes with it (privacy §14:
    # kept only while connected); the meter rows stay, emptied.
    forget_platform_data(db, connection.id)

    # scheduled_posts.social_connection_id is ON DELETE CASCADE, so this
    # account's delivery rows (pending, failed AND published, with their
    # permalinks) vanish the moment we commit — and nothing reconciled the parent
    # posts. A single-account scheduled post was left at status='scheduled' with
    # zero rows: absent from Drafts, absent from Archive, badge 0, off the
    # calendar, until the user happened to open the Scheduled tab and trip its
    # self-heal SQL — at a stale event_date. Snapshot what is about to disappear.
    from app.models.post import Post
    from app.models.scheduled_post import ScheduledPost

    dropped_earliest: dict = {}
    for row_post_id, row_scheduled_at in (
        db.query(ScheduledPost.post_id, ScheduledPost.scheduled_at)
        .filter(
            ScheduledPost.social_connection_id == connection.id,
            ScheduledPost.user_id == user_id,
        )
        .all()
    ):
        current = dropped_earliest.get(row_post_id, "missing")
        if current == "missing" or (
            row_scheduled_at is not None
            and (current is None or row_scheduled_at < current)
        ):
            dropped_earliest[row_post_id] = row_scheduled_at

    # Drop this account's per-post text versions from the posts the user can
    # still act on. The key survived the delete, the composer hydrated it back
    # from perConnectionSettings without checking it against the live
    # connectors, and update_post then rejected every save with "One or more
    # variant accounts are unavailable" — the post could no longer be saved,
    # scheduled or published at all.
    # Only draft/scheduled posts, though: on a published or archived post that
    # per-account entry IS the copy that went out, and deleting it rewrites
    # history to the shared text. Saves on those are already safe — the route
    # drops unowned override ids from the payload instead of 400ing.
    # A YouTube entry keeps what the user wrote (title, tags, description) for a
    # reconnect to take back (``youtube_data.keep_authored``).
    if connection.platform == "youtube":
        from app.services.connectors.youtube_data import keep_authored

        keep_authored(db, user_id, connection.id)
    else:
        db.execute(
            text(
                """
                UPDATE posts
                SET per_connection_settings = per_connection_settings - :connection_id
                WHERE user_id = :user_id
                  AND status IN ('draft', 'scheduled')
                  AND per_connection_settings ? :connection_id
                """
            ),
            {"user_id": str(user_id), "connection_id": conn_id_str},
        )

    # The delete clears ``posts.social_connection_id``: the posts it was the main account of remember
    # that, so a publish with no account named never takes one to another account.
    db.query(Post).filter(Post.user_id == user_id, Post.social_connection_id == connection.id).update(
        {Post.main_account_gone: True, Post.updated_at: Post.updated_at}, synchronize_session=False,
    )

    # Direct deliveries to this account can never run once it is gone (their FK is SET NULL, so no
    # worker can claim them): failed now, in the delete's own transaction (`publish/cancel.py`).
    from app.services.publish.cancel import (
        fail_publish_tasks_for_disconnect,
        settle_disconnected_publish_tasks,
    )

    failed_publishes = fail_publish_tasks_for_disconnect(db, user_id, connection.id)
    if connection.platform == "youtube":
        # No video id, link or upload state outlives it (the meter rows stay): privacy §14k.
        # Nor what AI apps were answered, chats and webhook events hold about it (read first: it names the
        # videos cleared next). None of these that fails keeps the channel and its tokens (``_apart``).
        from app.services.connectors.youtube_data import _apart, forget_copies, scrub_deliveries

        forget_copies(db, connection)
        scrub_deliveries(db, connection.id, settled_only=False)
        db.delete(connection)
        _apart(db, "the clearing of a chat's chosen account", lambda: _cleanup_session_state(db, user_id, conn_id_str))
    else:
        _forget_transfer(db, connection)
        db.delete(connection)
        _cleanup_session_state(db, user_id, conn_id_str)  # drop stale session-state references
    # Off the loop: the DELETE waits on the row lock a token refresh may hold (see db_locks.py).
    await asyncio.to_thread(db.commit)

    # Now that the rows are gone, put each parent post back where it belongs:
    # draft with no rows left, archived if a sibling account already published.
    from app.services.post_status import reconcile_post_scheduled_status

    for row_post_id, dropped_at in dropped_earliest.items():
        try:
            reconcile_post_scheduled_status(db, row_post_id, lock=True)
            if dropped_at is None:
                continue
            post = (
                db.query(Post)
                .filter(Post.id == row_post_id, Post.user_id == user_id)
                .first()
            )
            # Anchor a post that fell back to Drafts at the time it was due to go
            # out — its event_date can be weeks old (set at creation), which
            # would drop the card on a long-past day of the timeline.
            if post is not None and post.status == "draft":
                post.event_date = dropped_at
                db.commit()
        except Exception:
            db.rollback()
            logger.error(
                "disconnect: failed to reconcile post %s after dropping its "
                "delivery rows",
                row_post_id,
                exc_info=True,
            )

    settle_disconnected_publish_tasks(db, user_id, failed_publishes)

    # After the commit so a rollback can't leave a revoked-but-still-"running"
    # row; best-effort — the task also bails on the committed cancel/delete.
    for task_id in stale_tasks:
        try:
            from app.celery_app import celery_app

            celery_app.control.revoke(task_id, terminate=True, signal="SIGTERM")
        except Exception:
            logger.warning(
                "disconnect: failed to revoke analyzer task %s", task_id, exc_info=True
            )

    # Tell the provider to drop the grant too — "Disconnect" promises Postory can
    # no longer act on the account, and the row delete alone does not deliver that
    # (/L12). Strictly after the commit, off the request, and retried
    # until it goes through (``connector_revoke.enqueue_revoke``):
    # a slow provider never delays a disconnect that already completed locally.
    if revoke:
        enqueue_revoke(revoke_target, background_tasks)
