"""The Studio chat list (the rail) and a chat's rename."""

from __future__ import annotations

import base64
import binascii
import json
import logging
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.schemas.studio import StudioProjectAccount, StudioProjectSummary

logger = logging.getLogger(__name__)

ADK_APP_NAME = "postory"


class StudioProjectNotFound(Exception):
    pass


class InvalidStudioCursor(Exception):
    pass


async def rename_ai_project(user_id: UUID, session_id: UUID, title: str, *, edit_lease_token: str | None = None) -> None:
    # Local import keeps the ADK dependency tree off the list's requests.
    from app.services.adk_session import update_session_state

    session = await update_session_state(
        user_id,
        str(session_id),
        {"session_name": title, "last_activity": datetime.now().timestamp()},
        with_events=False,
        edit_lease_token=edit_lease_token,
    )
    if session is None:
        raise StudioProjectNotFound


def _encode_cursor(updated_at: datetime, project_type: str, project_id: str) -> str:
    payload = json.dumps(
        [updated_at.isoformat(timespec="microseconds"), project_type, project_id],
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(payload).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        timestamp, project_type, project_id = json.loads(raw)
        updated_at = datetime.fromisoformat(timestamp)
        if updated_at.tzinfo is not None:
            updated_at = updated_at.astimezone(timezone.utc).replace(tzinfo=None)
        # A cursor minted before the Formatter went may still name a
        # "formatter" row: it pages on, as the row's time and id still order the feed.
        if project_type not in ("ai", "formatter"):
            raise ValueError
        UUID(project_id)
        return updated_at, project_type, project_id
    except (
        ValueError,
        TypeError,
        binascii.Error,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ):
        raise InvalidStudioCursor from None


def _search_pattern(search: Optional[str]) -> Optional[str]:
    if search is None or not search.strip():
        return None
    escaped = (
        search.strip()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def _project_query(has_cursor: bool, searching: bool = False) -> str:
    """SQL for the Post Studio's chat feed (the rail).

    The ADK `sessions` table also holds the legacy Account Assistant chats
    (`state->>'surface' = 'assistant'`; that product left Postory). They are
    never listed here — absent means "posts" (every row created before the split).
    The Formatter's projects went with its page: their texts are drafts.

    The rail polls this: with no search the page's ids are picked first, so the names,
    previews and accounts are read out of those chats' states alone, not every chat's.
    """
    cursor_clause = """
      AND (updated_at < :cursor_at
           OR (updated_at = :cursor_at AND type > :cursor_type)
           OR (updated_at = :cursor_at AND type = :cursor_type AND id > :cursor_id))
    """ if has_cursor else ""
    page_clause = "" if searching else f"""
              AND s.id IN (
                  SELECT id FROM (
                      SELECT s.id, 'ai'::text AS type, s.update_time AS updated_at
                      FROM sessions s
                      WHERE s.app_name = :app_name AND s.user_id = :adk_user_id
                        AND COALESCE(s.state->>'surface', 'posts') <> 'assistant'
                  ) feed
                  WHERE true {cursor_clause}
                  ORDER BY updated_at DESC, type ASC, id ASC
                  LIMIT :fetch_limit
              )
    """
    return f"""
        WITH projects AS (
            SELECT s.id, 'ai'::text AS type,
                   -- A chat with no name yet has an empty title: each reader labels it in
                   -- the user's language (the rail and header), never English text here.
                   COALESCE(s.state->>'session_name', '') AS title,
                   NULLIF(left(s.state->>'last_message', 160), '') AS preview,
                   s.create_time AS created_at, s.update_time AS updated_at,
                   NULLIF(s.state->>'social_connection_id', '') AS social_connection_id,
                   (s.state->'social_connection_ids')::text AS social_connection_ids,
                   s.state->>'social_connection_platform' AS social_connection_platform,
                   s.state->>'social_connection_username' AS social_connection_username
            FROM sessions s
            WHERE s.app_name = :app_name AND s.user_id = :adk_user_id
              AND COALESCE(s.state->>'surface', 'posts') <> 'assistant'
              {page_clause}
        )
        SELECT * FROM projects
        WHERE (:search IS NULL
               OR title ILIKE :search ESCAPE '\\'
               OR preview ILIKE :search ESCAPE '\\'
               OR social_connection_platform ILIKE :search ESCAPE '\\'
               OR social_connection_username ILIKE :search ESCAPE '\\')
        {cursor_clause}
        ORDER BY updated_at DESC, type ASC, id ASC
        LIMIT :fetch_limit
    """


def _row_account_ids(row) -> list[str]:
    """A chat's accounts, the main one first: its ``social_connection_ids``
    (an older chat holds only its main one)."""
    from app.services.sessions.accounts import chat_account_ids

    try:
        ids = json.loads(row["social_connection_ids"] or "null")
    except ValueError:
        ids = None
    return chat_account_ids({
        "social_connection_id": row["social_connection_id"],
        "social_connection_ids": ids if isinstance(ids, list) else None,
    })


def _accounts_by_id(db: Session, user_id: UUID, ids: set[str]) -> dict[str, StudioProjectAccount]:
    """The user's own connections among ``ids``; a disconnected one is left out."""
    uuids = [UUID(i) for i in ids if _is_uuid(i)]
    if not uuids:
        return {}
    # The five shown columns only: this list is polled every few seconds, and the full
    # entity drags the last_posts/last_replies mirrors and three Fernet decrypts.
    rows = (
        db.query(
            SocialConnection.id,
            SocialConnection.platform,
            SocialConnection.platform_username,
            SocialConnection.platform_display_name,
            SocialConnection.platform_avatar_url,
        )
        .filter(SocialConnection.user_id == user_id, SocialConnection.id.in_(uuids))
        .all()
    )
    return {
        str(c.id): StudioProjectAccount(
            id=c.id,
            platform=c.platform,
            username=c.platform_username,
            display_name=c.platform_display_name,
            avatar_url=c.platform_avatar_url,
        )
        for c in rows
    }


def _is_uuid(value: str) -> bool:
    try:
        UUID(value)
    except ValueError:
        return False
    return True


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _media_activity(db: Session, user_id: UUID, session_ids: list[str]) -> set[str]:
    """Durable work on the listed chats, including a dialog's draw on a board post.

    Read structured ids only. No dependency on whichever chat the browser has open,
    or on the turn's Redis key surviving once an async video has been dispatched.
    """
    from app.models.image_generation import ImageGeneration
    from app.models.video_generation import VIDEO_OPEN_STATUSES, VideoGeneration
    from app.services.images import jobs as images
    from app.services.sessions.image_offers import board_posts
    from app.services.videos import jobs as videos, pipeline

    draws = db.query(ImageGeneration).filter(
        ImageGeneration.user_id == user_id, ImageGeneration.status.in_(("queued", "running")),
    ).all()
    clips = db.query(VideoGeneration).filter(
        VideoGeneration.user_id == user_id, VideoGeneration.status.in_(VIDEO_OPEN_STATUSES),
    ).all()
    if not draws and not clips:
        return set()
    images.close_stale(db, draws)
    draws = [(r.session_id, r.post_id, r.id, r.idempotency_key) for r in draws if r.status != "failed"]
    videos.close_stale(db, clips)
    for row in clips:
        pipeline.revive(db, row)
    clips = [(r.session_id, r.post_id, r.id, r.offer_id) for r in clips if r.status in VIDEO_OPEN_STATUSES]
    if not draws and not clips:
        return set()
    metadata = db.execute(text("""
        SELECT id, jsonb_build_object('posts', state->'posts', '_action_cards_log', state->'_action_cards_log') AS state
        FROM sessions WHERE app_name = :app AND user_id = :owner AND id = ANY(:ids)
    """), {"app": ADK_APP_NAME, "owner": str(user_id), "ids": session_ids}).mappings().all()
    active = set()
    for session in metadata:
        state = session["state"]
        posts = set(board_posts(state))
        cards = [c for e in state.get("_action_cards_log") or [] if isinstance(e, dict)
                 for c in e.get("cards") or [] if isinstance(c, dict)]
        generations = set()
        offers = set()
        for card in cards:
            video = card.get("video") or {}
            generation = video.get("generation") if card.get("kind") in ("video", "video_offer") else card.get("generation")
            if isinstance(generation, dict):
                generations.add(str(generation.get("id")))
            if card.get("offer_id"):
                offers.add(str(card["offer_id"]))
        if any(sid == session["id"] or post in posts or str(gid) in generations or str(offer) in offers
               for sid, post, gid, offer in [*draws, *clips]):
            active.add(session["id"])
    return active


def _public_ids(db: Session, user_id: UUID, session_ids: list[str]) -> set[str]:
    """The listed chats with a live public link."""
    from app.models.chat_share_link import ChatShareLink

    if not session_ids:
        return set()
    rows = db.query(ChatShareLink.session_id).filter(
        ChatShareLink.user_id == user_id,
        ChatShareLink.session_id.in_(session_ids),
        ChatShareLink.revoked_at.is_(None),
    )
    return {row[0] for row in rows}


def list_studio_projects(
    db: Session,
    user_id: UUID,
    *,
    limit: int,
    cursor: Optional[str],
    search: Optional[str],
) -> tuple[list[StudioProjectSummary], Optional[str], bool]:
    """Return the Post Studio's projects in a stable activity-ordered feed."""
    cursor_values = _decode_cursor(cursor) if cursor else None
    # ADK creates `sessions` lazily: a database it never touched has no chats yet.
    if not db.execute(text("SELECT to_regclass('public.sessions')")).scalar():
        return [], None, False
    params = {
        "app_name": ADK_APP_NAME,
        "adk_user_id": str(user_id),
        "search": _search_pattern(search),
        "fetch_limit": limit + 1,
    }
    if cursor_values:
        params.update(
            cursor_at=cursor_values[0],
            cursor_type=cursor_values[1],
            cursor_id=cursor_values[2],
        )
    rows = db.execute(
        text(_project_query(cursor_values is not None, searching=params["search"] is not None)), params
    ).mappings().all()
    has_more = len(rows) > limit
    rows = rows[:limit]

    active_ids: set[str] = set()
    if any(row["type"] == "ai" for row in rows):
        try:
            from app.services.task_redis import get_user_active_sessions

            active_ids = set(get_user_active_sessions(str(user_id)))
        except Exception:
            logger.warning("Could not load Studio project activity state", exc_info=True)
        active_ids |= _media_activity(db, user_id, [row["id"] for row in rows])

    account_ids = {row["id"]: _row_account_ids(row) for row in rows}
    accounts = _accounts_by_id(db, user_id, {i for ids in account_ids.values() for i in ids})
    public_ids = _public_ids(db, user_id, [row["id"] for row in rows])
    projects = [
        StudioProjectSummary(
            id=UUID(row["id"]),
            type=row["type"],
            title=row["title"],
            preview=row["preview"],
            created_at=_utc(row["created_at"]),
            updated_at=_utc(row["updated_at"]),
            accounts=[accounts[i] for i in account_ids[row["id"]] if i in accounts],
            activity_state=("processing" if row["id"] in active_ids else "idle"),
            is_public=row["id"] in public_ids,
        )
        for row in rows
    ]
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = _encode_cursor(last["updated_at"], last["type"], last["id"])
    return projects, next_cursor, has_more
