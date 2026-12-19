"""The card PUT's one write path onto a board post, shared with the agent.

:func:`apply_card_edit` applies an ``UpdateSessionPostRequest`` to a board post dict
in memory: its account (owned), text and thread parts, date, each account's own
text or parts version (``post_variants.merge_content_overrides`` /
``merge_parts_overrides``), its network settings (``merge_platform_settings``,
which validates: 422 ``network_settings_invalid``) and the accounts it goes to
(:func:`_apply_targets`, the composer's ticked channels). No DB write: it reads
only to check ownership and the accounts a card already went out to (409
:class:`VersionAlreadySent`). Refusals raise the domain errors of
:mod:`app.services.sessions.errors`, or the settings merge's coded 422.

Two callers: the card PUT (``posts.update_session_post``, which then writes the
shadow and the saved draft and commits with the session) and the agent's setup
change (``card_change``, which builds on a copy, dry-validates, then writes).
"""

from datetime import datetime
from typing import Any, Mapping
from uuid import UUID

from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.session import SplitToFitRequest, UpdateSessionPostRequest
from app.services.sessions.errors import (
    AccountNotFound,
    GhostThreadRefused,
    PartsOverrideInvalid,
    ThreadPlatformRefused,
    VariantAccountsInvalid,
    VariantAccountsUnavailable,
    VersionAlreadySent,
)
from app.services.sessions.post_updates import thread_parts

_PER_ACCOUNT_FIELDS = {"topic_tag", "community_id", "share_with_followers", "is_ghost"}


def apply_card_edit(db, current_user: User, state: Mapping[str, Any], post: dict,
                    data: UpdateSessionPostRequest, *, draft=None, now: datetime) -> None:
    """``data`` onto the board post ``post``, in place (module docstring). ``state``: the
    chat's (its main account is a card's main when it has none of its own); ``draft``: the
    card's saved draft (``posts.card_draft``), whose deliveries the sent-version check reads."""
    provided = data.model_fields_set
    if "social_connection_id" in provided and data.social_connection_id is not None:
        _require_owned_account(db, current_user, data.social_connection_id)
        # A card given an account again is for it (and its marks) once more.
        post.pop("accounts_cleared", None)

    if "post" in provided and data.post is not None:
        post["post"] = data.post
        if "parts" not in provided and "parts" in post:
            # A single post's text is its one text: no one-entry list stale under it (
            # Fit read the old parts[0] after an undo and said a 639-character post was within 500).
            post["parts"] = thread_parts(post["parts"])
    if "parts" in provided and data.parts is not None:
        _apply_parts(db, current_user, post, data, provided)
    if "event_date" in provided and data.event_date is not None:
        post["event_date"] = data.event_date.isoformat()
    post["updated_at"] = now.isoformat()

    _refuse_sent_versions(db, current_user, post, draft, data)
    before = dict(post.get("per_connection_settings") or {})
    settings_map = _merge_variant_overrides(db, current_user, post, data, dict(before))
    _apply_per_account_settings(post, data, provided, settings_map)
    if "target_connection_ids" in provided and data.target_connection_ids is not None:
        main = post.get("social_connection_id")
        _apply_targets(db, current_user, post, data.target_connection_ids, main_id=state.get("social_connection_id"))
        if post.get("social_connection_id") and post.get("social_connection_id") != main:
            sync_primary_settings(post, provided)
    _mark_own_versions(post, before, data)


def sync_primary_settings(post: dict, provided: set) -> None:
    """The main account changed by the ticked accounts (no ``social_connection_id`` of its own): the
    settings the card keeps on the post itself are the new main's — its entry's, else their defaults —
    as an explicit switch takes them (:func:`_apply_per_account_settings`); a field this request sets
    stays as set (a Threads card's ghost on A made B a ghost post when "only B" moved the main)."""
    entry = (post.get("per_connection_settings") or {}).get(str(post.get("social_connection_id"))) or {}
    defaults = {"topic_tag": None, "community_id": None, "share_with_followers": True, "is_ghost": False}
    for key, default in defaults.items():
        if key in provided:
            continue
        value = entry.get(key, default) if isinstance(entry, dict) else default
        post[key] = bool(value) if key in ("share_with_followers", "is_ghost") else value


def _mark_own_versions(post: dict, before: Mapping[str, Any], data: UpdateSessionPostRequest) -> None:
    """The accounts whose own text this edit wrote, marked the user's own; one whose version it
    dropped ("Use shared text again") or took off the card, unmarked (``post_updates.OWN_VERSIONS_KEY``):
    an agent edit of the shared text never re-adapts a version typed here. A save
    that sends every version back unchanged (the composer's) marks none, nor does a split of the
    shared words by code (``SplitToFitRequest``); a version split again stays as it was marked — one
    typed text (``content_override``) becomes parts, so it is marked as the parts of the user's own."""
    from app.services.post_variants import has_own_version
    from app.services.sessions.post_updates import OWN_VERSIONS_KEY, marked_own, own_text

    named = {str(i) for i in (data.connection_content_overrides or {})} | {
        str(i) for i in (data.connection_parts_overrides or {})}
    if not named and OWN_VERSIONS_KEY not in post:
        return
    after = post.get("per_connection_settings") or {}
    add = [i for i in named if has_own_version(after.get(i)) and own_text(after.get(i)) != own_text(before.get(i))]
    if isinstance(data, SplitToFitRequest):
        add = [i for i in add if own_text(before.get(i))[0] is None and has_own_version(before.get(i))]
    drop = [i for i in named if not has_own_version(after.get(i))]
    marks = marked_own(post, add=add, drop=drop)
    if marks:
        post[OWN_VERSIONS_KEY] = marks
    else:
        post.pop(OWN_VERSIONS_KEY, None)


def _require_owned_account(db, current_user: User, social_connection_id) -> None:
    """Ownership check for the plain social_connection_id (bug #4 / I62).

    Unlike connection_content_overrides below, this id was written straight into
    session state and onto the shadow Post — which is what the publisher then posts
    as — so a guessed/foreign id let one tenant target another's account. Mirror
    the posts PUT route: 404 (never 403) on an id the caller doesn't own. Runs
    before any of the checks below so nothing about a peer's connection (its
    platform, via the threads guard) can be read out of the response.
    """
    try:
        target_uuid = UUID(str(social_connection_id))
    except (TypeError, ValueError):
        raise AccountNotFound()
    owns_target = (
        db.query(SocialConnection.id)
        .filter(
            SocialConnection.id == target_uuid,
            SocialConnection.user_id == current_user.id,
        )
        .first()
    )
    if not owns_target:
        raise AccountNotFound()


def _apply_parts(db, current_user: User, post: dict, data: UpdateSessionPostRequest, provided: set) -> None:
    """Thread parts (replace-all). Overrides `post` with part 1.

    Each part may carry media_ids; the text is stored in session state and the full
    parts (incl. media) are applied to the shadow DB post by :func:`_sync_shadow_post`.
    """
    cleaned = [
        (p.content or "").rstrip()
        for p in data.parts
        if (p.content and p.content.strip()) or p.media_ids
    ]
    if not cleaned:
        cleaned = [post.get("post", "")]
    if len(cleaned) > 1:
        # Ghost posts must be a single text post (Meta: no multi-part).
        effective_ghost = (
            bool(data.is_ghost) if "is_ghost" in provided
            else bool(post.get("is_ghost", False))
        )
        if effective_ghost:
            raise GhostThreadRefused()
        # Safety net (FE also gates): threads only on X/Threads/Bluesky.
        check_conn_id = (
            data.social_connection_id
            if ("social_connection_id" in provided and data.social_connection_id)
            else post.get("social_connection_id")
        )
        if check_conn_id:
            from app.services.threads_util import can_thread
            try:
                plat = (
                    db.query(SocialConnection.platform)
                    .filter(
                        SocialConnection.id == UUID(str(check_conn_id)),
                        SocialConnection.user_id == current_user.id,
                    )
                    .scalar()
                )
            except ValueError:
                plat = None
            if plat and not can_thread(plat):
                raise ThreadPlatformRefused(plat)
    from app.models.post_segment import PostSegment

    old_delays = list(post.get("part_delays") or [])
    card_ids = [UUID(str(v)) for v in (post.get("saved_draft_id"), post.get("db_post_id")) if v]
    part_ids = [p.id for p in data.parts if p.id]
    by_id = dict(db.query(PostSegment.id, PostSegment.delay_seconds).filter(
        PostSegment.id.in_(part_ids), PostSegment.post_id.in_(card_ids),
        PostSegment.user_id == current_user.id).all()) if card_ids and part_ids else {}
    post["part_delays"] = [None if i == 0 else
                           p.delay_seconds if "delay_seconds" in p.model_fields_set else
                           by_id[p.id] if p.id in by_id else old_delays[i] if i < len(old_delays) else None
                           for i, p in enumerate(data.parts)
                           if (p.content and p.content.strip()) or p.media_ids]
    post["post"] = cleaned[0]
    post["parts"] = cleaned if len(cleaned) > 1 else None
    post["is_thread"] = len(cleaned) > 1


def _refuse_sent_versions(db, current_user: User, post: dict, draft, data: UpdateSessionPostRequest) -> None:
    """An account the card already went out to keeps the text it took: no own-text change for it
    (the card's "Update to the shared text" wiped a published LinkedIn version)."""
    changed = set(data.connection_content_overrides or {}) | set(data.connection_parts_overrides or {})
    if not changed:
        return
    sent = card_sent_accounts(db, current_user, post, draft)
    if any(sent.get(str(account_id)) in ("published", "publishing") for account_id in changed):
        raise VersionAlreadySent()


def card_sent_accounts(db, current_user: User, post: dict, draft) -> dict[str, str]:
    """``{account id: "published" | "publishing" | "partial"}`` for a board card: its saved
    draft's and its shadow's deliveries (``board_sent.sent_accounts``), a scheduled one the
    worker is sending right now counted as publishing. The saved draft is read by the card's
    ``saved_draft_id`` too: one that went out everywhere is no editable draft any more
    (``studio_actions.saved_draft``: ``draft`` None) and still holds what went out."""
    post_ids = {str(i) for i in (getattr(draft, "id", None), post.get("db_post_id"), post.get("saved_draft_id")) if i}
    if not post_ids:
        return {}
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services.sessions.board_sent import sent_accounts

    ids = []
    for value in post_ids:
        try:
            ids.append(UUID(value))
        except (TypeError, ValueError):
            continue  # not an id: nothing of the user's under it (the queries below are the user's alone)
    if not ids:
        return {}
    rows = db.query(ScheduledPost).filter(ScheduledPost.user_id == current_user.id, ScheduledPost.post_id.in_(ids)).all()
    tasks = db.query(PublishTask).filter(PublishTask.user_id == current_user.id, PublishTask.post_id.in_(ids)).all()
    sent = sent_accounts(tasks, rows)
    # A scheduled delivery the worker is sending right now is going out too.
    sent.update({str(r.social_connection_id): "publishing" for r in rows if r.status == "publishing" and r.social_connection_id})
    return sent


def _merge_variant_overrides(db, current_user: User, post: dict, data: UpdateSessionPostRequest, settings_map: dict) -> dict:
    """Per-connection content/parts overrides, restricted to accounts the caller owns."""
    supplied_variant_ids = (
        set(data.connection_content_overrides or {})
        | set(data.connection_parts_overrides or {})
        | {str(value) for value in (data.connection_platform_settings or {})}
    )
    if supplied_variant_ids:
        override_ids = supplied_variant_ids
        try:
            override_uuids = {UUID(value) for value in override_ids}
        except (TypeError, ValueError):
            raise VariantAccountsInvalid()
        owned_rows = (
            db.query(SocialConnection.id, SocialConnection.platform)
            .filter(
                SocialConnection.user_id == current_user.id,
                SocialConnection.id.in_(override_uuids),
            )
            .all()
        )
        owned_ids = {str(row[0]) for row in owned_rows}
        if owned_ids != override_ids:
            raise VariantAccountsUnavailable()
        if data.connection_content_overrides is not None:
            from app.services.post_variants import merge_content_overrides

            settings_map = merge_content_overrides(
                settings_map,
                data.connection_content_overrides,
                canonical_content=post.get("post", ""),
                platforms={str(row[0]): row[1] for row in owned_rows},
            )
        if data.connection_platform_settings is not None:
            from app.services.post_variants import merge_platform_settings

            settings_map = merge_platform_settings(
                settings_map,
                {
                    str(connection_id): value.model_dump(exclude_unset=True)
                    for connection_id, value in data.connection_platform_settings.items()
                },
                platforms={str(row[0]): row[1] for row in owned_rows},
            )
    if data.connection_parts_overrides is not None:
        from app.services.post_variants import merge_parts_overrides

        canonical_parts = thread_parts(post.get("parts")) or [post.get("post", "")]
        try:
            settings_map = merge_parts_overrides(
                settings_map,
                data.connection_parts_overrides,
                canonical_parts=canonical_parts,
            )
        except ValueError as exc:
            raise PartsOverrideInvalid(str(exc)) from exc
    return settings_map


def _apply_per_account_settings(post: dict, data: UpdateSessionPostRequest, provided: set, settings_map: dict) -> None:
    """Per-connection settings logic — mirrors posts PUT route."""
    switching = (
        "social_connection_id" in provided
        and data.social_connection_id is not None
        and post.get("social_connection_id") != data.social_connection_id
    )

    if "social_connection_id" in provided and data.social_connection_id is not None:
        target_conn_id = data.social_connection_id
    else:
        target_conn_id = post.get("social_connection_id")

    has_per_account_update = bool(provided & _PER_ACCOUNT_FIELDS)

    if target_conn_id and has_per_account_update:
        entry = dict(settings_map.get(target_conn_id, {}))
        if "topic_tag" in provided:
            entry["topic_tag"] = data.topic_tag
        if "community_id" in provided:
            entry["community_id"] = data.community_id
        if "share_with_followers" in provided:
            entry["share_with_followers"] = (
                True if data.share_with_followers is None else data.share_with_followers
            )
        if "is_ghost" in provided:
            entry["is_ghost"] = bool(data.is_ghost)
        settings_map[target_conn_id] = entry

    if "social_connection_id" in provided:
        post["social_connection_id"] = data.social_connection_id

    active_conn_id = post.get("social_connection_id")
    active_entry = settings_map.get(active_conn_id, {}) if active_conn_id else {}

    if "topic_tag" in provided:
        post["topic_tag"] = data.topic_tag
    elif switching:
        post["topic_tag"] = active_entry.get("topic_tag")

    if "community_id" in provided:
        post["community_id"] = data.community_id
    elif switching:
        post["community_id"] = active_entry.get("community_id")

    if "share_with_followers" in provided:
        post["share_with_followers"] = (
            True if data.share_with_followers is None else data.share_with_followers
        )
    elif switching:
        post["share_with_followers"] = bool(active_entry.get("share_with_followers", True))

    if "is_ghost" in provided:
        post["is_ghost"] = bool(data.is_ghost)
    elif switching:
        post["is_ghost"] = bool(active_entry.get("is_ghost", False))

    post["per_connection_settings"] = settings_map


def _apply_targets(db, current_user: User, post: dict, target_ids: list[UUID], main_id=None) -> None:
    """The card's accounts as the composer's ticked channels: each but the main
    marked ``target``, every other entry's mark dropped (its version and settings
    kept) — ``mark_draft_targets``, the web composer's own save of its selection.
    The saved draft follows through ``_mirror_saved_draft`` (its target list is
    read from these marks). Every id must be the caller's (400 otherwise, as a
    variant id). ``main_id`` is the card's main: its own account, else the
    session's (as ``studio_drafts`` reads it), never marked as its own target."""
    wanted = {str(value) for value in target_ids}
    if wanted:
        owned = {
            str(row[0])
            for row in db.query(SocialConnection.id).filter(
                SocialConnection.user_id == current_user.id,
                SocialConnection.id.in_([UUID(value) for value in wanted]),
            )
        }
        if owned != wanted:
            raise VariantAccountsUnavailable()
    tick_accounts(post, target_ids, main_id=main_id)


def tick_accounts(post: dict, target_ids: list, main_id=None) -> None:
    """:func:`_apply_targets`' change of ``post``, in place, its ids checked by the caller (no database). The agent's
    check of a change not made yet reads it on a copy (``accounts_plan.post_after``)."""
    from app.services.post_variants import mark_draft_targets
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, ACCOUNTS_SET_KEY

    wanted = {str(value) for value in target_ids}
    # The user chose them: the agent's next edit keeps exactly these, never the chat's.
    post[ACCOUNTS_SET_KEY] = True
    if not wanted:
        # Every account taken off: the card is for none, not the chat's account.
        post["social_connection_id"] = None
        post[ACCOUNTS_CLEARED_KEY] = True
    else:
        post.pop(ACCOUNTS_CLEARED_KEY, None)
        main = post.get("social_connection_id") or main_id
        if main is None or str(main) not in wanted:
            # Replace-all: the list is the card's accounts, so a main it does not
            # hold (the chat's inherited one, or one named beside it) gives way to
            # the list's first.
            post["social_connection_id"] = str(target_ids[0])
    post["per_connection_settings"] = mark_draft_targets(
        post.get("per_connection_settings"), sorted(wanted), primary_id=post.get("social_connection_id") or main_id,
    )
