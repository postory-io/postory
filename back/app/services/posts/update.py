"""Save a draft: content, thread parts and the per-account settings map.

Moved out of ``app/api/routes/posts.py`` unchanged except for one
addition: the save now takes ``refuse_if_mid_publish`` first. Editing a post
whose direct publish is already dispatched changed the copy the worker was
about to read — see ``guards.py`` for why ``PublishTask`` was not covered.

Its own module, not ``crud.py``: the three CRUD bodies plus this one are over
the 500-line cap.
"""

from datetime import datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.post import UpdatePostRequest
from app.services.access import require_write_access

from .capabilities import check_multipart_targets
from .comment import apply_comment_fields, apply_target_marks, check_comment_limits
from app.services.plugs.config import apply_plug_fields, check_plug
from .crud import get_post
from .guards import (
    refuse_if_mid_publish,
    refuse_unless_edit_version,
    refuse_unless_event_date,
    refuse_unless_status,
)
from .ownership import (
    keep_owned_variants,
    owned_target_ids,
    prune_dead_variant_keys,
    resolve_variant_ids,
)
from .media_swap import apply_swaps
from .parts import apply_thread_parts, resolve_thread_parts


def update_post(
    db: Session,
    user: User,
    post_id: UUID,
    data: UpdatePostRequest,
    *,
    target_connection_ids: list[UUID] | None = None,
    commit: bool = True,
    owner_edit: bool = False,
) -> tuple[Post, SocialConnection | None]:
    """Update post content and per-account settings. Commits (``commit=False``:
    flushes only — a Studio card edit commits it with the session write).

    Semantics:
    - Only fields present in the request body are applied (see model_fields_set).
    - topic_tag / community_id / share_with_followers are stored per
      social_connection_id in `per_connection_settings`. The top-level
      columns mirror the values for the currently active connection
      (what the publish pipeline uses).
    - Switching `social_connection_id` without passing per-account fields
      loads the stored values for the new connection (or defaults).
    - `target_connection_ids` (the web sends none) replaces the
      draft's accounts: the first must be the (new) primary, the others are
      marked, and an account dropped from the set loses its whole entry
      (`post_variants.retarget_settings`).
    """
    from app.services import post_generation_receipts as receipts

    post, connection = get_post(db, user, post_id, for_update=True)
    change = receipts.begin(db, post_id)  # a generation's run changes drafts alone
    previous_targets: list[str] = []
    if target_connection_ids:
        from app.services.post_variants import draft_target_ids

        previous_targets = draft_target_ids(post)
    # The caller's read still holds (a calendar draft card is still a draft).
    refuse_unless_status(post, data.expect_status)
    if post.status != "draft":
        require_write_access(user)  # view mode edits drafts alone, never what is scheduled or out
    refuse_unless_event_date(post, data.expect_event_date)
    # A stale tab's save never overwrites a newer copy.
    refuse_unless_edit_version(post, data.expect_edit_version)
    # What a dispatched publisher is about to read must not change under it.
    refuse_if_mid_publish(db, [post.id], user.id)
    from app.services.publish.copy_edit import capture, reconcile

    delivery_copies = capture(db, post, user.id)
    provided = data.model_fields_set

    if "content" in provided and data.content is not None:
        post.content = data.content

    if "event_date" in provided and data.event_date is not None:
        post.event_date = data.event_date

    settings_map = dict(post.per_connection_settings or {})

    supplied_variant_ids = (
        set(data.connection_content_overrides or {})
        | set(data.connection_parts_overrides or {})
        | set(data.connection_platform_settings or {})
    )
    content_overrides = data.connection_content_overrides
    parts_overrides = data.connection_parts_overrides
    platform_settings = data.connection_platform_settings
    if supplied_variant_ids:
        usable_ids, platforms_by_id = resolve_variant_ids(
            db, user.id, supplied_variant_ids
        )
        content_overrides = keep_owned_variants(content_overrides, usable_ids)
        parts_overrides = keep_owned_variants(parts_overrides, usable_ids)
        platform_settings = keep_owned_variants(platform_settings, usable_ids)
        # A version whose account is gone can no longer be published, so the
        # stored entry goes with it instead of blocking every future save.
        settings_map = prune_dead_variant_keys(db, user.id, settings_map)
        if content_overrides is not None:
            from app.services.post_variants import merge_content_overrides

            canonical = data.content if data.content is not None else post.content
            settings_map = merge_content_overrides(
                settings_map,
                content_overrides,
                canonical_content=canonical,
                platforms=platforms_by_id,
            )
        if platform_settings is not None:
            from app.services.post_variants import merge_platform_settings

            settings_map = merge_platform_settings(
                settings_map,
                {
                    connection_id: value.model_dump(exclude_unset=True)
                    for connection_id, value in platform_settings.items()
                },
                platforms=platforms_by_id,
            )
    if parts_overrides is not None:
        from app.services.post_variants import merge_parts_overrides

        if "parts" in provided and data.parts is not None:
            canonical_parts = [
                part.content
                for part in resolve_thread_parts(
                    data.content if data.content is not None else post.content,
                    data.parts,
                )
            ]
        else:
            from app.services.post_variants import canonical_post_parts

            canonical_parts = canonical_post_parts(post)
            if data.content is not None:
                canonical_parts[0] = data.content
        try:
            settings_map = merge_parts_overrides(
                settings_map,
                parts_overrides,
                canonical_parts=canonical_parts,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    switching = (
        "social_connection_id" in provided
        and data.social_connection_id is not None
        and post.social_connection_id != data.social_connection_id
    )

    # The connection whose settings this request targets. `per_connection_settings` is
    # JSONB, so its keys are strings — a UUID key would never match an existing entry.
    if "social_connection_id" in provided and data.social_connection_id is not None:
        target_conn_id = str(data.social_connection_id)
    elif post.social_connection_id is not None:
        target_conn_id = str(post.social_connection_id)
    else:
        target_conn_id = None

    # Update the target connection's settings map entry for any per-account
    # fields provided in the request.
    per_account_fields = {"topic_tag", "community_id", "share_with_followers", "is_ghost"}
    has_per_account_update = bool(provided & per_account_fields)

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

    # Apply account switch. The ownership lookup is the same one
    # `connection_content_overrides` does above — without it, any UUID the caller sends
    # is persisted, and the response is then built from an UNFILTERED re-query that
    # echoes back the owning user's platform, handle and avatar.
    if "social_connection_id" in provided:
        if data.social_connection_id is not None:
            owns_target = (
                db.query(SocialConnection.id)
                .filter(
                    SocialConnection.id == data.social_connection_id,
                    SocialConnection.user_id == user.id,
                )
                .first()
            )
            if owns_target is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Account not found",
                )
            post.social_connection_id = data.social_connection_id
        else:
            post.social_connection_id = None

    # Sync top-level (publish-time) columns to reflect the currently active
    # connection's stored settings. Request-provided values win; otherwise
    # pull from the map (or reset to defaults when no entry exists).
    active_conn_id = str(post.social_connection_id) if post.social_connection_id else None
    active_entry = settings_map.get(active_conn_id, {}) if active_conn_id else {}

    active_settings_were_updated = (
        active_conn_id is not None
        and platform_settings is not None
        and any(
            str(connection_id) == active_conn_id
            for connection_id in platform_settings
        )
    )

    if "topic_tag" in provided:
        post.topic_tag = data.topic_tag
    elif switching or active_settings_were_updated:
        post.topic_tag = active_entry.get("topic_tag")

    if "community_id" in provided:
        post.community_id = data.community_id
    elif switching or active_settings_were_updated:
        post.community_id = active_entry.get("community_id")

    if "share_with_followers" in provided:
        post.share_with_followers = (
            True if data.share_with_followers is None else data.share_with_followers
        )
    elif switching or active_settings_were_updated:
        post.share_with_followers = bool(active_entry.get("share_with_followers", True))

    if "is_ghost" in provided:
        post.is_ghost = bool(data.is_ghost)
    elif switching or active_settings_were_updated:
        post.is_ghost = bool(active_entry.get("is_ghost", False))

    # Thread parts (replace-all). Applied after the connection switch so the
    # platform check uses the final active connection. Overrides post.content.
    canonical_count: int | None = None
    if "parts" in provided and data.parts is not None:
        base_content = data.content if data.content is not None else post.content
        new_parts = resolve_thread_parts(base_content, data.parts)
        canonical_count = len(new_parts)
        # Ghost posts must be a single text post (Meta: no multi-part threads).
        effective_ghost = bool(data.is_ghost) if "is_ghost" in provided else post.is_ghost
        if effective_ghost and len(new_parts) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ghost posts must be a single text post",
            )
        apply_thread_parts(db, post, new_parts, user.id)
    if data.media_swaps:
        apply_swaps(db, user, post, data.media_swaps)

    # The first comment, accounts' own comments and the composer's selected
    # accounts (``comment.py``); checked against each account's own limit below.
    settings_map = apply_comment_fields(db, post, user.id, data, settings_map)
    settings_map = apply_target_marks(db, user.id, data, settings_map, post.social_connection_id)
    # The Auto-plug (``plugs/config.py``), checked with the comment below.
    apply_plug_fields(post, data, user=user)

    if target_connection_ids and post.social_connection_id is not None:
        from app.services.post_variants import retarget_settings

        settings_map = retarget_settings(
            settings_map,
            owned_target_ids(db, user.id, post.social_connection_id, target_connection_ids),
            previous_ids=previous_targets,
        )

    post.per_connection_settings = settings_map
    post.updated_at = datetime.utcnow()
    # Parts every account can take (its own version too, a newly added
    # account too), and a comment only where one goes.
    if canonical_count is None:
        from app.services.post_variants import canonical_post_parts

        canonical_count = len(canonical_post_parts(post))
    check_multipart_targets(db, post, user.id, canonical_count)
    check_comment_limits(db, post, user.id)
    check_plug(db, post, user.id)
    refuse_undeliverable_schedule(db, post, user.id)
    reconcile(db, post, user.id, delivery_copies, owner_edit=owner_edit)
    receipts.end(db, change)
    if commit:
        db.commit()
        db.refresh(post)
    else:
        db.flush()

    if "social_connection_id" in provided:
        connection = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == post.social_connection_id)
            .first()
            if post.social_connection_id
            else None
        )

    return post, connection


def refuse_undeliverable_schedule(db: Session, post: Post, user_id: UUID) -> None:
    """400 when the edit leaves a queued delivery of this post unpublishable.

    A ``pending`` schedule row is a promise to deliver this copy to its account
    later; the scheduled-posts endpoint refused copy that account cannot take
    (``validate_effective_parts``: a free X account over 280, Threads over 500,
    …), so an edit must not slip it in afterwards — it would only fail at
    delivery time (QA on: a 399-character edit for a free X account was
    saved while publish-now refused it). Same validator, same mode-dependent
    permission check and same message the schedule call gives.

    A post with no pending row is a draft and stays freely editable: a draft
    may hold over-limit text to trim later. A row whose account is gone is
    skipped — it cannot be delivered either way and re-timing it says so.
    """
    from app.services.post_delivery_validation import validate_effective_parts
    from app.services.post_plan import delivery_texts

    rows = (
        db.query(ScheduledPost)
        .filter(
            ScheduledPost.post_id == post.id,
            ScheduledPost.user_id == user_id,
            ScheduledPost.status == "pending",
        )
        .all()
    )
    if not rows:
        return
    # ``apply_thread_parts`` may have added or deleted segment rows outside the
    # loaded collection: flush and re-read it so the parts checked are the
    # parts being saved. A refusal rolls the whole request back.
    db.flush()
    db.expire(post, ["segments"])
    for sp in rows:
        if sp.social_connection is None:
            continue
        # The whole plan, as the schedule call checks it: the finisher and the
        # first comment go out too (``services/post_plan.py``).
        validate_effective_parts(
            post,
            sp.social_connection,
            delivery_texts(db, post, sp.social_connection),
            require_publish_permissions=sp.mode == "auto",
        )
