"""The posts a chat session holds in ``state``: edit, archive, restore, purge.

Moved out of the four post handlers (formerly ``app/api/routes/sessions.py``, now
``sessions_posts.py``). Each function takes the caller's already-loaded session
and returns the session ``update_session_state`` returned — ``None`` when that
write failed, which the route maps to its 500. Refusals raise the domain errors
in :mod:`app.services.sessions.errors`.

The one ``HTTPException`` here is pass-through, not raised: the thread helpers in
``app.services.posts`` refuse invalid parts with their own 4xx, and
:func:`_sync_shadow_post` rolls back and re-raises it with its status intact.

``apply_thread_parts`` / ``resolve_thread_parts`` are imported at module level so
a test patches them HERE (``app.services.sessions.posts.apply_thread_parts``).
"""

import logging
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import HTTPException

from app.agents.tools.post_undo import change_delta
from app.models.user import User
from app.schemas.session import UpdateSessionPostRequest
from app.services.adk_session import update_session_state
from app.services.posts import apply_thread_parts, resolve_thread_parts, sync_shadow_thread_text
from app.services.loop_safe_locks import run_off_loop
from app.services.session_edit_lease import require_edit_lease
from app.services.sessions.card_edit import apply_card_edit
from app.services.sessions.post_shadow_commit import write_state_then_commit
from app.services.sessions.post_shadow_probe import normalized_revision
from app.services.sessions.errors import SessionPostNotFound, ShadowSyncFailed

# Pinned to the route's name: this code logged as the route before the move.
logger = logging.getLogger("app.api.routes.sessions")

def _find(posts: list, post_id: str):
    for p in posts:
        if p.get("id") == post_id:
            return p
    return None


def card_draft(db, current_user: User, post: dict):
    """The saved draft a board card's parts and media live on once saved (still a
    draft or scheduled; ``studio_actions.saved_draft``), else ``None`` — the card
    is then its session shadow (``db_post_id``). One source of truth per card: a
    thread saved, then given an image on part 2, has it on the draft /drafts and
    Edit & Schedule read, never on an unsaved copy only the first save copied."""
    if not post.get("saved_draft_id"):
        return None
    from app.services.studio_actions import saved_draft

    draft, _gone = saved_draft(db, current_user, post)
    return draft


def card_post_id(db, current_user: User, post: dict):
    """The id of the DB post a board card's parts and media live on (:func:`card_draft`)."""
    draft = card_draft(db, current_user, post)
    return str(draft.id) if draft is not None else post.get("db_post_id")


def _old_values(post: dict, now: datetime) -> dict:
    """The pre-edit values the archived copy keeps (captured before any change)."""
    return {
        "post": post.get("post", ""),
        "parts": post.get("parts"),
        "part_delays": post.get("part_delays"),
        "is_thread": bool(post.get("is_thread")),
        "created_at": post.get("created_at", now.isoformat()),
        "updated_at": post.get("updated_at", now.isoformat()),
        "topic_tag": post.get("topic_tag"),
        "community_id": post.get("community_id"),
        "share_with_followers": bool(post.get("share_with_followers", True)),
        "is_ghost": bool(post.get("is_ghost", False)),
        "social_connection_id": post.get("social_connection_id"),
        "accounts_cleared": bool(post.get("accounts_cleared")),
        "event_date": post.get("event_date"),
        "per_connection_settings": dict(post.get("per_connection_settings") or {}),
    }


def _content_of(post: dict) -> tuple:
    """The post's visible text as History compares it.

    The main text, thread parts and is_thread, and every per-account text version
    (``content_override`` / ``parts_override`` in per_connection_settings): an edit
    saved as one account's own version is text the user sees, so it archives too.
    Non-text per-account options (topic, community, sharing, ghost) are settings.
    """
    from app.services.post_variants import CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY

    versions = []
    for conn_id, entry in sorted((post.get("per_connection_settings") or {}).items()):
        if not isinstance(entry, dict):
            continue
        text = entry.get(CONTENT_OVERRIDE_KEY)
        parts = entry.get(PARTS_OVERRIDE_KEY)
        if text is not None or parts is not None:
            versions.append((str(conn_id), text, list(parts) if isinstance(parts, list) else parts))
    return (
        post.get("post") or "",
        list(post.get("parts") or []),
        bool(post.get("is_thread")),
        tuple(post.get("part_delays") or [None] * max(1, len(post.get("parts") or []))),
        tuple(versions),
    )


def _shadow_media_layout(db, current_user: User, db_post_id) -> tuple | None:
    """Which media each part of the shadow post holds, in order (part 1 = post level).

    Compared before and after the shadow sync: a save that moves, adds or drops a
    part's media changes it. Order within a part is read by position, never the
    raw position number (a save renumbers per part what an upload numbered per post).
    """
    if not db_post_id:
        return None
    from app.models.post_media import PostMedia
    from app.models.post_segment import PostSegment

    try:
        post_uuid = UUID(str(db_post_id))
    except (TypeError, ValueError):
        return None
    seg_pos = dict(
        db.query(PostSegment.id, PostSegment.position)
        .filter(PostSegment.post_id == post_uuid, PostSegment.user_id == current_user.id)
        .all()
    )
    rows = (
        db.query(PostMedia.id, PostMedia.segment_id, PostMedia.position)
        .filter(PostMedia.post_id == post_uuid, PostMedia.user_id == current_user.id,
                PostMedia.unplaced.is_(False))
        .all()
    )
    by_part: dict = {}
    for media_id, segment_id, position in rows:
        part = 0 if segment_id is None else seg_pos.get(segment_id, -1)
        by_part.setdefault(part, []).append((position, str(media_id)))
    return tuple(
        (part, tuple(mid for _, mid in sorted(items)))
        for part, items in sorted(by_part.items())
    )


def _saved_parts(db, current_user: User, draft, resolved, revision, studio_revision, *, check: bool = True) -> None:
    """A saved card's thread parts (text + per-part media, segment ids) onto its
    saved draft, as the card's composer and the Edit & Schedule modal send them —
    their ids are the draft's (:func:`card_draft`). Under the draft's row lock, as
    ``update_post`` takes it. Refused (409) mid-publish, and (400) when a queued
    delivery could not take the parts — a free X account's part over 280 — with the
    schedule call's own check (``refuse_undeliverable_schedule``), never only at
    publish time. ``check=False``: the same save's account versions are still
    to come (:func:`_mirror_saved_draft_accounts`), which checks the draft whole."""
    from app.models.post import Post
    from app.services.posts.guards import refuse_if_mid_publish
    from app.services.posts.update import refuse_undeliverable_schedule

    from app.services.publish.copy_edit import capture, reconcile

    db.query(Post.id).filter(Post.id == draft.id, Post.user_id == current_user.id).with_for_update().one()
    refuse_if_mid_publish(db, [draft.id], current_user.id)
    before = capture(db, draft, current_user.id)
    apply_thread_parts(db, draft, resolved, current_user.id)
    if check:
        refuse_undeliverable_schedule(db, draft, current_user.id)
    reconcile(db, draft, current_user.id, before, owner_edit=True)
    draft.updated_at = max(revision, normalized_revision(draft.updated_at) or revision)
    draft.studio_edit_revision = studio_revision


def mirror_shadow_settings(db_post, post: dict) -> None:
    """A board card's account and settings onto its shadow DB post (the card PUT's
    shadow write, the agent's setup change too: ``card_change``): the main account
    (none for a card on no account), the per-account settings map and the main
    account's top-level topic, community, sharing and ghost columns."""
    db_post.topic_tag = post.get("topic_tag")
    db_post.community_id = post.get("community_id")
    db_post.share_with_followers = bool(post.get("share_with_followers", True))
    db_post.is_ghost = bool(post.get("is_ghost", False))
    sc = post.get("social_connection_id")
    if post.get("accounts_cleared"):
        db_post.social_connection_id = None
    elif sc is not None:
        try:
            db_post.social_connection_id = UUID(sc) if sc else None
        except (ValueError, TypeError):
            pass
    db_post.per_connection_settings = dict(post.get("per_connection_settings") or {})


async def _sync_shadow_post(db, current_user: User, post: dict, data: UpdateSessionPostRequest,
                            provided: set, session_id: str, edit_lease_token: str | None,
                            draft=None):
    """Keep the shadow DB post (used for scheduling/publishing) in sync.

    Runs BEFORE the session-state write on purpose (invariant 5: state and shadow
    must be content-identical after a successful edit). The shadow is what the
    scheduler and publisher read, so if it can't be updated we leave BOTH copies on
    the pre-edit content and fail the request — a 200 here would tell the user
    their edit saved while the row that actually publishes still holds the old text.
    Its steps that wait for the post's row lock run off the event loop.

    ``draft`` is a saved card's draft (:func:`card_draft`): parts go onto it with
    their media, and the shadow takes their text only (it keeps its own media).
    """
    db_post_id = post.get("db_post_id")
    with_parts = "parts" in provided and data.parts is not None
    saved = draft if with_parts and draft is not None and str(draft.id) != str(db_post_id) else None
    if not db_post_id and saved is None:
        return None
    try:
        from app.models.post import Post
        db_post = (
            db.query(Post)
            .filter(Post.id == UUID(db_post_id), Post.user_id == current_user.id)
            .first()
        ) if db_post_id else None
        if db_post is None and saved is not None:
            if edit_lease_token:
                await run_off_loop(require_edit_lease, session_id, edit_lease_token)
            studio_revision = uuid4()

            def write_draft_parts() -> None:
                resolved = resolve_thread_parts(post.get("post", ""), data.parts)
                _saved_parts(db, current_user, saved, resolved, datetime.now(timezone.utc), studio_revision, check=False)
                db.flush()

            await run_off_loop(write_draft_parts)
            return saved.id, studio_revision
        if db_post:
            from app.services.publish.copy_edit import capture, reconcile

            before = await run_off_loop(capture, db, db_post, current_user.id)
            if edit_lease_token:
                await run_off_loop(require_edit_lease, session_id, edit_lease_token)
            previous_revision = normalized_revision(db_post.updated_at)
            revision = datetime.now(timezone.utc)
            if previous_revision is not None and revision <= previous_revision:
                revision = previous_revision + timedelta(microseconds=1)
            studio_revision = uuid4()

            def write_shadow() -> None:
                # When parts were provided, apply the full thread (text + per-part
                # media) to the card's post so each part keeps its own media;
                # otherwise just mirror the single content. This is the source of
                # truth the publisher reads (get_thread_parts_media).
                if with_parts:
                    resolved = resolve_thread_parts(post.get("post", ""), data.parts)
                    if saved is not None:
                        _saved_parts(db, current_user, saved, resolved, revision, studio_revision, check=False)
                        sync_shadow_thread_text(db, db_post, [p.content for p in resolved], current_user.id,
                                                delays=post.get("part_delays"))
                    else:
                        apply_thread_parts(db, db_post, resolved, current_user.id)
                else:
                    db_post.content = post.get("post", db_post.content)
                mirror_shadow_settings(db_post, post)
                if "event_date" in provided and data.event_date is not None:
                    db_post.event_date = data.event_date
                db_post.updated_at = revision
                db_post.studio_edit_revision = studio_revision
                db.flush()
                reconcile(db, db_post, current_user.id, before, owner_edit=True)

            await run_off_loop(write_shadow)
            return db_post.id, studio_revision
    except HTTPException:
        # A deliberate 4xx from the sync helpers (validation) — keep its
        # status, just make sure nothing half-written stays in the session.
        db.rollback()
        raise
    except Exception:
        logger.exception("Failed to sync shadow DB post %s", db_post_id)
        db.rollback()
        raise ShadowSyncFailed()


def _swap_card_media(db, current_user: User, post_id: str, swaps) -> None:
    """The card's staged pictures (an image put on a background) onto the post its media lives on, in
    the edit's own transaction, by the guards of a composer save (``posts.update.update_post``)."""
    from app.services.posts import get_post
    from app.services.posts.guards import refuse_if_mid_publish
    from app.services.posts.media_swap import apply_swaps
    from app.services.posts.update import refuse_undeliverable_schedule
    from app.services.publish.copy_edit import capture, reconcile

    try:
        post, _connection = get_post(db, current_user, UUID(str(post_id)), for_update=True)
        refuse_if_mid_publish(db, [post.id], current_user.id)
        before = capture(db, post, current_user.id)
        apply_swaps(db, current_user, post, swaps)
        refuse_undeliverable_schedule(db, post, current_user.id)
        reconcile(db, post, current_user.id, before, owner_edit=True)
        db.flush()
    except HTTPException:
        db.rollback()
        raise


async def _mirror_saved_draft(db, current_user: User, state: dict, post: dict, draft,
                              session_id: str, edit_lease_token: str | None, event_date=None):
    """A saved card's edit onto its saved draft, live (:func:`card_draft`): the one
    path a later Save or Queue takes (``studio_drafts.update_session_draft``) — its
    text, account, the accounts it goes to and each one's own version (an account
    removed loses its version, one added brings its own). Flushed only: the card
    edit's write commits it with the session (``write_state_then_commit``). So
    /drafts, Edit & Schedule and the publisher read the card as it is, never as it
    was at its last save. Raises what ``update_post`` raises (409 mid-publish, 400
    for a thread on an account that cannot thread or a queued copy over a limit):
    the edit is refused whole, the session left as it was."""
    from app.services.studio_drafts import update_session_draft

    if edit_lease_token:
        await run_off_loop(require_edit_lease, session_id, edit_lease_token)
    try:
        await run_off_loop(
            update_session_draft, db, current_user, state, post, draft, commit=False, event_date=event_date)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        logger.exception("Failed to update saved draft %s", draft.id)
        db.rollback()
        raise ShadowSyncFailed()
    revision = uuid4()
    draft.studio_edit_revision = revision
    db.flush()
    # The draft now holds this revision: a later Save has nothing to copy.
    post["saved_revision"] = post.get("updated_at")
    return draft.id, revision


async def _mirror_saved_draft_accounts(db, current_user: User, state: dict, post: dict, draft,
                                       session_id: str, edit_lease_token: str | None, event_date=None) -> None:
    """A saved thread card's accounts (and a date it was given) onto its draft,
    beside its parts (:func:`_sync_shadow_post`): the same lease and transaction,
    refused whole. The draft is checked once, as this save leaves it — its new
    parts with its new versions (``refuse_undeliverable_schedule``)."""
    from app.services.posts.update import refuse_undeliverable_schedule
    from app.services.studio_drafts import update_session_draft_accounts

    if edit_lease_token:
        await run_off_loop(require_edit_lease, session_id, edit_lease_token)

    def write_accounts() -> None:
        update_session_draft_accounts(db, current_user, state, post, draft, event_date=event_date)
        refuse_undeliverable_schedule(db, draft, current_user.id)

    try:
        await run_off_loop(write_accounts)
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        logger.exception("Failed to update saved draft %s accounts", draft.id)
        db.rollback()
        raise ShadowSyncFailed()
    db.flush()


async def update_session_post(db, current_user: User, session_id: str, session, post_id: str, data: UpdateSessionPostRequest, *, edit_lease_token: str | None = None):
    """Update a post in place; a content change archives the old version to History."""
    original_posts = deepcopy(session.state.get("posts", []))
    original_archived = deepcopy(session.state.get("archived_posts", []))
    current_posts = deepcopy(original_posts)
    post = _find(current_posts, post_id)
    if not post:
        raise SessionPostNotFound()

    now = datetime.now(timezone.utc)
    provided = data.model_fields_set
    # Once saved, the card is its saved draft: a draft edited outside Studio (the
    # Calendar composer) comes onto the card before this edit, which then writes the
    # draft whole — never the card's stale text over the composer's.
    draft = card_draft(db, current_user, post)
    pulled_history: list = []
    if draft is not None:
        from app.services.sessions.draft_pull import draft_card, pull_drafts

        pulled, pulled_history, _ids = pull_drafts(
            {**session.state, "posts": [post]}, {post_id: draft_card(draft)}, now.isoformat(),
        )
        if pulled[0] is not post:
            post.clear()
            post.update(pulled[0])

    # Capture old values before modification (an account given again below
    # clears the card's "for none": its old copy keeps it).
    old = _old_values(post, now)
    old_content = _content_of(post)

    # Once saved, the card is its saved draft: parts (and their media) go onto it in
    # _sync_shadow_post, every other edit through _mirror_saved_draft.
    with_parts = "parts" in provided and data.parts is not None
    media_post_id = str(draft.id) if draft is not None else post.get("db_post_id")
    tracks_media = with_parts and bool(media_post_id)
    old_media = _shadow_media_layout(db, current_user, media_post_id) if tracks_media else None

    # The one write path with the agent's setup change: account, text,
    # parts, date, versions, settings and the accounts it goes to, checked.
    apply_card_edit(db, current_user, session.state, post, data, draft=draft, now=now)

    logger.info(f"[ROUTE] update_post_route - updated post id={post_id}")

    shadow_write = await _sync_shadow_post(
        db, current_user, post, data, provided, session_id, edit_lease_token,
        draft=draft if with_parts else None,
    )
    new_date = data.event_date if "event_date" in provided else None
    if draft is not None and not with_parts:
        draft_write = await _mirror_saved_draft(
            db, current_user, session.state, post, draft, session_id, edit_lease_token, event_date=new_date,
        )
        shadow_write = shadow_write or draft_write
    elif draft is not None and str(draft.id) != str(post.get("db_post_id")):
        # A saved thread's parts went onto its draft above; its accounts go
        # there in the same write, never left for a later Save to copy.
        await _mirror_saved_draft_accounts(
            db, current_user, session.state, post, draft, session_id, edit_lease_token, event_date=new_date,
        )

    if data.media_swaps and media_post_id:
        await run_off_loop(_swap_card_media, db, current_user, media_post_id, data.media_swaps)

    # History keeps a copy of the OLD version only when this save changed the
    # content (main text, thread parts, their media, any account's own text
    # version). A settings-only save (date, account, topic/community, sharing,
    # ghost) updates the post and its shadow but adds no History entry identical
    # to the live post.
    content_changed = _content_of(post) != old_content or (
        tracks_media
        and _shadow_media_layout(db, current_user, media_post_id) != old_media
    )
    archived_posts_list = deepcopy(original_archived) + pulled_history
    if content_changed:
        archived_posts_list.append({
            "id": str(uuid4()),
            "post": old["post"],
            "parts": old["parts"],
            "part_delays": old["part_delays"],
            "is_thread": old["is_thread"],
            "created_at": old["created_at"],
            "updated_at": old["updated_at"],
            "archived_at": now.isoformat(),
            "original_post_id": post_id,  # Link to the original post
            "model": post.get("model"),  # Preserve model info
            "parent_id": post.get("parent_id"),  # Preserve parent chain
            "topic_tag": old["topic_tag"],  # Preserve old topic tag
            "community_id": old["community_id"],  # Preserve old community id
            "share_with_followers": old["share_with_followers"],
            "is_ghost": old["is_ghost"],  # Preserve old ghost flag
            "social_connection_id": old["social_connection_id"],
            "accounts_cleared": old["accounts_cleared"],
            "event_date": old["event_date"],
            "per_connection_settings": old["per_connection_settings"],
            # A hand edit keeps the post's asked length; undo restores it as it was.
            "requested_char_limit": post.get("requested_char_limit"),
        })

    # Update session state (selected_post_id stays the same since ID didn't change)
    logger.info(f"[ROUTE] update_post_route - saving {len(current_posts)} posts, {len(archived_posts_list)} archived to state")
    # A hand edit is the chat's last change: "undo" puts the text from before it back.
    record = change_delta(session.state, current_posts, archived_posts_list)
    return await write_state_then_commit(
        db, current_user.id, session_id, post_id, shadow_write,
        current_posts, archived_posts_list, original_posts, original_archived,
        edit_lease_token, update_session_state,
        extra_delta=record, original_extra={key: session.state.get(key) for key in record},
    )



from app.services.sessions.post_archive import (
    archive_session_post as archive_session_post,
    delete_archived_session_post as delete_archived_session_post,
    purge_session_shadow_posts as purge_session_shadow_posts,
    refuse_session_delete_during_publish as refuse_session_delete_during_publish,
    restore_session_post as restore_session_post,
)
