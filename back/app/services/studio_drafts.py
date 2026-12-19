"""The one way a Studio session post becomes a draft (step 1).

Both Studio saves — the agent's ``save_to_drafts`` tool
(``agents/tools/post_core_manage.save_to_drafts_core``) and the board's "Save to
drafts" (``services/sessions/post_from_session.create_post_from_session``) — used
to insert a bare ``Post`` each, with its own subset of fields. They now both call
:func:`save_session_post`, which goes through ``services.posts.create_post``: the
same create a composer save makes (ownership-scoped account, thread parts, the
per-account versions and platform settings, the thread/platform check), then
copies the session shadow's media and fires ``post_created``.

Provenance stays what Studio wrote before: ``created_via="chat"`` and the
``post_created`` source ``"chat"``. The draft is a new independent copy; the
session post stays on the board.

A board post is saved once: edited since, it updates that same draft in place
(:func:`update_session_draft`, through ``services.posts.update_post`` — its
text, thread parts and per-account versions), never a second copy.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents.slug_compat import normalize_model_slug
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.post import ConnectionPlatformSettingsInput, CreatePostRequest, UpdatePostRequest
from app.services.post_variants import (
    CONTENT_OVERRIDE_KEY,
    PARTS_OVERRIDE_KEY,
    PLATFORM_SETTING_KEYS,
    TARGET_KEY,
    has_own_version,
    is_kept_entry,
)
from app.services.posts import create_post, strings_to_parts, update_post
from app.services.posts.created_event import capture_post_created_safe
from app.services.posts.provenance import is_agent_write

logger = logging.getLogger(__name__)


@dataclass
class SavedDraft:
    """The draft a session post became. ``media_count`` is the media copied from
    the session shadow (0 when it had none or the shadow is not the user's)."""

    post: Post
    connection: SocialConnection | None
    media_count: int = 0
    replayed: bool = False


def _uuid(value: Any) -> UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except ValueError:
        return None


ACCOUNTS_CLEARED_KEY = "accounts_cleared"
#: A board card cleared because its account was disconnected (``Post.main_account_gone`` on a card): the draft it
#: is saved as keeps the mark, or an AI app would send it to another account.
MAIN_GONE_KEY = "main_account_gone"
#: A board card whose accounts someone chose (the card's picker, ``sessions/posts._apply_targets``;
#: a create, ``versions.add_network_versions``; a save or copy on named accounts): it goes to its
#: own main account and target marks only, never the chat's other accounts.
ACCOUNTS_SET_KEY = "accounts_set"


def card_connection_id(state: Mapping[str, Any], session_post: Mapping[str, Any]) -> UUID | None:
    """A board card's main account: its own, else (a chat never pinned, ``sessions/account_set``) the one
    it was written for (``account_set.legacy_main``), else the session's — none once the user took
    every account off it (``ACCOUNTS_CLEARED_KEY``)."""
    from app.services.sessions.account_set import legacy_main

    if session_post.get(ACCOUNTS_CLEARED_KEY):
        return None
    return _uuid(
        session_post.get("social_connection_id")
        or legacy_main(state, session_post)
        or state.get("social_connection_id")
    )


def _variant_fields(settings: Mapping[str, Any] | None) -> dict[str, Any]:
    """The session post's ``per_connection_settings`` as ``CreatePostRequest``
    fields, so ``create_post`` stores them by the same rules as a composer save:
    an account's own parts or text, its platform settings, and its ``target``
    mark (the draft's extra accounts). A key that is not a UUID is dropped."""
    content: dict[UUID, str] = {}
    parts: dict[UUID, list[dict[str, str]]] = {}
    platform: dict[UUID, ConnectionPlatformSettingsInput] = {}
    targets: list[UUID] = []
    for raw_id, entry in (settings or {}).items():
        connection_id = _uuid(raw_id)
        if connection_id is None or not isinstance(entry, Mapping):
            continue
        own_parts = entry.get(PARTS_OVERRIDE_KEY)
        own_text = entry.get(CONTENT_OVERRIDE_KEY)
        if isinstance(own_parts, list) and own_parts:
            parts[connection_id] = [{"content": str(part or "")} for part in own_parts]
        elif isinstance(own_text, str):  # ``""`` too: an own blank caption
            content[connection_id] = own_text
        values = {key: entry[key] for key in PLATFORM_SETTING_KEYS if key in entry}
        if values:
            platform[connection_id] = ConnectionPlatformSettingsInput(**values)
        if entry.get(TARGET_KEY) is True:
            targets.append(connection_id)
    return {
        "connection_content_overrides": content,
        "connection_parts_overrides": parts,
        "connection_platform_settings": platform,
        "targets": targets,
    }


def _copy_shadow_media(db: Session, user: User, post: Post, shadow_id: UUID | None) -> int:
    """Copy the session shadow's media onto the new draft; how many it holds.

    Thread parts map by position: the shadow's segments onto the draft's newly
    created ones, so each part's media follows it. Only the user's own shadow is
    read — ``copy_post_media`` reads the source unscoped, so an unowned id would
    pull another tenant's files into this draft.
    """
    from app.services.media import copy_post_media, get_post_media

    if shadow_id is None:
        return 0
    shadow = (
        db.query(Post).filter(Post.id == shadow_id, Post.user_id == user.id).first()
    )
    if shadow is None:
        return 0
    src_segs = sorted(shadow.segments, key=lambda s: s.position)
    dst_segs = sorted(post.segments, key=lambda s: s.position)
    segment_id_map = {src.id: dst.id for src, dst in zip(src_segs, dst_segs)}
    copy_post_media(db, shadow.id, post.id, user.id, segment_id_map)
    db.commit()
    return len(get_post_media(db, post.id) or [])


def save_session_post(
    db: Session,
    user: User,
    state: Mapping[str, Any],
    session_post: Mapping[str, Any],
    *,
    created_via: str = "chat",
    mcp_grant_id: UUID | None = None,
    placement_at: datetime | None = None,
    session_id: str | None = None,
    idempotency_key: UUID | None = None,
) -> SavedDraft:
    """Save one session post (a ``state["posts"]`` dict) as a new draft. Commits.

    ``idempotency_key`` (a feed item's id): a second save with it answers the
    draft the first made (``replayed``) instead of a second draft.

    ``state`` gives the session's account when the post names none. Raises what
    ``create_post`` raises (``HTTPException`` 400 for a thread on an account
    that cannot thread, or a version keyed by another user's account).
    """
    parts = strings_to_parts(session_post.get("parts"), session_post.get("post", ""), session_post.get("part_delays"))
    connection_id = card_connection_id(state, session_post)
    variants = _variant_fields(session_post.get("per_connection_settings"))
    data = CreatePostRequest(
        content=parts[0].content,
        parts=parts if len(parts) > 1 else None,
        model=normalize_model_slug(session_post.get("model")),
        social_connection_id=connection_id,
        topic_tag=session_post.get("topic_tag"),
        community_id=session_post.get("community_id"),
        share_with_followers=bool(session_post.get("share_with_followers", True)),
        is_ghost=bool(session_post.get("is_ghost") or False),
        event_date=placement_at,
        connection_content_overrides=variants["connection_content_overrides"],
        connection_parts_overrides=variants["connection_parts_overrides"],
        connection_platform_settings=variants["connection_platform_settings"],
    )
    targets = variants["targets"]
    created = create_post(
        db,
        user,
        data,
        created_via=created_via,
        idempotency_key=idempotency_key,
        mcp_grant_id=mcp_grant_id,
        target_connection_ids=[connection_id, *targets] if targets and connection_id else None,
    )
    post, connection = created.post, created.connection
    if not created.replayed and len(parts) > 1 and any(not p.content.strip() for p in parts):
        # Canonical board parts may carry media without text; their media are copied below.
        # The public payload resolver cannot retain these empty placeholders before that copy.
        from app.services.posts import apply_thread_parts

        apply_thread_parts(db, post, parts, user.id)
        db.commit()
    if created.replayed:
        return SavedDraft(post, connection, replayed=True)
    if post.social_connection_id is None and session_post.get(MAIN_GONE_KEY):
        post.main_account_gone = True
        db.commit()

    def capture(media_count: int) -> None:
        capture_post_created_safe(
            db=db,
            user=user,
            post=post,
            source="chat",
            connection=connection,
            media_count=media_count,
            session_id=session_id or state.get("_session_id"),
            created_via=created_via if is_agent_write(created_via) else None,
        )

    try:
        media_count = _copy_shadow_media(db, user, post, _uuid(session_post.get("db_post_id")))
    except Exception:
        # The draft is committed: its event fires now, or a retry of the same key
        # replays it and never does.
        db.rollback()
        capture(0)
        raise
    capture(media_count)
    logger.info(
        "[STUDIO] saved session post %s as draft %s (parts=%d, media=%d)",
        session_post.get("id"), post.id, len(parts), media_count,
    )
    return SavedDraft(post, connection, media_count)


def update_session_draft(
    db: Session,
    user: User,
    state: Mapping[str, Any],
    session_post: Mapping[str, Any],
    post: Post,
    *,
    commit: bool = True,
    event_date: datetime | None = None,
    origin: list[int | None] | None = None,
    merges: dict | None = None,
    expect_edit_version: str | None = None,
) -> SavedDraft:
    """Write the edited board post onto the draft it was saved as (``post``), in
    place: its text, thread parts, account and per-account versions — and
    ``event_date`` when the card edit set one (none keeps the draft's). Commits
    (``commit=False``: flushes — the card edit's own write commits it,
    ``sessions/posts.update_session_post``).

    Thread parts 2..N keep their segments (and media) by position — by ``origin`` when a chat thread edit
    removed, added or moved parts (``posts.parts_by_origin``: each part's media go with it); a version
    the board post no longer holds is removed from the draft, and its accounts
    become the board post's. Raises what ``update_post`` raises (400 for a
    thread on an account that cannot thread, 409 mid-publish; 409 ``post_changed``
    when ``expect_edit_version`` is given and the draft no longer has it).
    """
    from app.schemas.post import PartInput
    from app.services.posts.parts import parts_by_origin
    from app.services.publish.copy_edit import capture, reconcile

    # parts_by_origin can detach removed media before update_post gets its lock.
    # Capture under the aggregate lock before that preparatory mutation too.
    before_origin = capture(db, post, user.id) if origin else None
    parts = strings_to_parts(session_post.get("parts"), session_post.get("post", ""), session_post.get("part_delays"))
    if origin:
        keyed = parts_by_origin(db, post, [p.content for p in parts], user.id, origin, merges, session_post.get("part_delays"))
    else:
        segments = sorted(post.segments, key=lambda s: s.position)
        keyed = [parts[0]] + [
            PartInput(
                id=segments[i - 1].id if i - 1 < len(segments) else None,
                content=part.content,
                **({"delay_seconds": part.delay_seconds} if "delay_seconds" in part.model_fields_set else {}),
                media_ids=[m.id for m in segments[i - 1].media] if i - 1 < len(segments) else [],
            )
            for i, part in enumerate(parts[1:], start=1)
        ]
    accounts = _draft_account_fields(state, session_post, post)
    updated, connection = update_post(
        db,
        user,
        post.id,
        UpdatePostRequest(content=parts[0].content, parts=keyed, **accounts.request, **_dated(event_date),
                          **({"expect_edit_version": expect_edit_version} if expect_edit_version else {})),
        target_connection_ids=accounts.targets,
        commit=commit and before_origin is None,
        owner_edit=True,
    )
    if before_origin is not None:
        reconcile(db, updated, user.id, before_origin, owner_edit=True)
        if commit:
            db.commit()
            db.refresh(updated)
    logger.info(
        "[STUDIO] updated draft %s from session post %s (parts=%d)",
        updated.id, session_post.get("id"), len(parts),
    )
    return SavedDraft(updated, connection)


def _dated(event_date: datetime | None) -> dict[str, Any]:
    """``event_date`` as an update's field: only a date given (none keeps the draft's)."""
    return {"event_date": event_date} if event_date is not None else {}


@dataclass
class _DraftAccounts:
    request: dict[str, Any]
    targets: list[UUID] | None


def _draft_account_fields(state: Mapping[str, Any], session_post: Mapping[str, Any], post: Post) -> _DraftAccounts:
    """The board card's accounts as an ``update_post`` of its draft: its main, the
    accounts it goes to and each one's own version (one the card dropped goes
    back to the shared text). A card the user took every account off clears the
    draft's account and its marks; otherwise an unnamed main keeps the draft's."""
    from app.services.sessions.draft_pull import parked

    cleared = bool(session_post.get(ACCOUNTS_CLEARED_KEY))
    connection_id = None if cleared else card_connection_id(state, session_post) or post.social_connection_id
    # An account the card is not on keeps its own version on the card alone (``draft_pull.parked``): the
    # draft would read it as one it goes to.
    kept = set() if cleared else set(parked(session_post, connection_id))
    variants = _variant_fields({k: v for k, v in (session_post.get("per_connection_settings") or {}).items()
                                if str(k) not in kept})
    content = dict(variants["connection_content_overrides"])
    own_parts = dict(variants["connection_parts_overrides"])
    # A version the draft holds that the board post dropped goes back to the shared
    # text; one stored as parts and now a single text is written as one part (the
    # parts merge runs after the text merge and would drop a new text override).
    for raw_id, entry in (post.per_connection_settings or {}).items():
        cid = _uuid(raw_id)
        entry = entry if isinstance(entry, Mapping) else {}
        if cid is None or not has_own_version(entry):
            continue
        if cid in content and entry.get(PARTS_OVERRIDE_KEY):
            # An own blank caption goes as text beside a parts clear (which keeps it).
            own_parts[cid] = [{"content": content.pop(cid)}] if content[cid] else None
        elif cid not in content and cid not in own_parts:
            # A parts version goes by the parts merge (it drops the text key too);
            # a null text override alone would leave the draft's parts in place.
            if entry.get(PARTS_OVERRIDE_KEY):
                own_parts[cid] = None
            else:
                content[cid] = None
    request: dict[str, Any] = {
        "social_connection_id": connection_id,
        "connection_content_overrides": content,
        "connection_parts_overrides": own_parts,
        "connection_platform_settings": _cleared_settings(
            variants["connection_platform_settings"], session_post.get("per_connection_settings"), post,
        ),
    }
    if cleared:
        # No account and no marks: the composer's empty selection, as the web saves it.
        request["target_connection_ids"] = []
    targets = variants["targets"]
    return _DraftAccounts(request, [connection_id, *targets] if connection_id else None)


def _cleared_settings(platform: dict[UUID, ConnectionPlatformSettingsInput],
                      board: Mapping[str, Any] | None, post: Post) -> dict[UUID, ConnectionPlatformSettingsInput]:
    """``platform`` (the board entries' settings) with an explicit null for each setting the
    draft holds and the board entry no longer has — ``merge_platform_settings`` drops a key
    only on null, so a removed community, reply rule or title would stay on the draft and its
    queued delivery, as a dropped text version is cleared above. A
    Disconnect's kept entry (``is_kept_entry``) is no account's settings and stays."""
    board_entries = {_uuid(raw_id): entry for raw_id, entry in (board or {}).items()}
    merged = dict(platform)
    for raw_id, entry in (post.per_connection_settings or {}).items():
        cid = _uuid(raw_id)
        if cid is None or not isinstance(entry, Mapping) or is_kept_entry(entry):
            continue
        kept = board_entries.get(cid)
        kept = kept if isinstance(kept, Mapping) else {}
        gone = {key: None for key in PLATFORM_SETTING_KEYS if key in entry and key not in kept}
        if not gone:
            continue
        current = merged.get(cid)
        merged[cid] = ConnectionPlatformSettingsInput(
            **{**gone, **(current.model_dump(exclude_unset=True) if current is not None else {})},
        )
    return merged


def update_session_draft_accounts(
    db: Session,
    user: User,
    state: Mapping[str, Any],
    session_post: Mapping[str, Any],
    post: Post,
    *,
    event_date: datetime | None = None,
) -> SavedDraft:
    """The board card's accounts alone onto its saved draft (a thread edit wrote
    its parts there already), with ``event_date`` when the edit set one:
    flushed, committed by the card edit's own write."""
    accounts = _draft_account_fields(state, session_post, post)
    updated, connection = update_post(
        db, user, post.id, UpdatePostRequest(**accounts.request, **_dated(event_date)),
        target_connection_ids=accounts.targets, commit=False, owner_edit=True,
    )
    return SavedDraft(updated, connection)
