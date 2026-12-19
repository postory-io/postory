"""Create, read and delete one draft. ``update_post`` is ``update.py``; the
list query is ``listing.py`` (three modules because one would be over the
500-line cap).

Moved out of ``app/api/routes/posts.py`` so the web routes and the MCP
tools call the same code. Two things are new:

* every create stamps ``created_via`` — the caller says ``web``, ``chat``,
  ``duplicate``, ``session``, or an agent's ``mcp`` / ``api``
  (``services.posts.provenance``); there is no default, because a wrong
  provenance is worse than none;
* an optional ``idempotency_key`` makes a create replay-safe, following
  ``x_data/runs.py::create_run``: pre-select, insert, and on the unique-index
  race roll back and re-select rather than duplicating the draft.

Services raise ``HTTPException`` / ``LimitExceeded`` (the convention in
``media.py`` and ``plan_limits``); the MCP adapter maps them to tool errors.
"""

from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.post import CreatePostRequest
from app.services.coded_http_error import POST_DELIVERED, POST_NOT_ARCHIVED, CodedHTTPException
from app.services.media import delete_post_media
from app.services.post_status import delete_drops_delivery

from .capabilities import check_multipart_targets
from .comment import apply_comment_fields, apply_target_marks, check_comment_limits
from app.services.plugs.config import apply_plug_fields, check_plug
from .guards import refuse_if_mid_publish
from .ownership import (
    keep_owned_variants,
    load_connection,
    owned_target_ids,
    resolve_variant_ids,
)
from .parts import apply_thread_parts, resolve_thread_parts
from .published import published_at_subquery

#: Every value ``created_via`` may hold. Not a DB constraint: a column CHECK
#: would have to be widened by a migration for each new surface, and a NULL
#: (an older row) is legitimate.
#: ``repeat`` is a series' copy (``repeat.py``), ``rss`` a feed's draft
#: (``services/feeds/drafts.py``).
CREATED_VIA = ("web", "chat", "duplicate", "session", "mcp", "api", "repeat", "rss")


@dataclass
class CreatedPost:
    """``replayed`` is True when the idempotency key matched an existing draft —
    the caller must NOT re-fire analytics or re-charge anything for it."""

    post: Post
    connection: SocialConnection | None
    replayed: bool = False


def _find_replay(db: Session, user_id, idempotency_key) -> Post | None:
    if idempotency_key is None:
        return None
    return (
        db.query(Post)
        .filter(Post.user_id == user_id, Post.idempotency_key == idempotency_key)
        .one_or_none()
    )


def create_post(
    db: Session,
    user: User,
    data: CreatePostRequest,
    *,
    created_via: str,
    idempotency_key: UUID | None = None,
    mcp_grant_id: UUID | None = None,
    target_connection_ids: list[UUID] | None = None,
    plug_grant_id: UUID | None = None,
    commit: bool = True,
) -> CreatedPost:
    """Create one draft from a composer/agent payload. Commits, unless
    ``commit=False``: a draft made from a Set flushes here and commits once
    with its labels (``services/post_sets.py``).

    ``mcp_grant_id`` is WHICH AI app wrote it, beside ``created_via``'s "an AI
    app did". Only the MCP create passes one: a web, chat, duplicate or session
    write leaves it NULL, and nothing here derives it — a provenance that was
    not handed in was not recorded.

    ``target_connection_ids`` (the web sends none): the draft's
    accounts, the primary (``social_connection_id``) first; each other one is
    marked in its settings entry (``post_variants.TARGET_KEY``).

    ``plug_grant_id``: the AI app a Set's Auto-plug is bound to, held by the
    caller first (``plugs/config.apply_plug_fields``).
    """
    # Before any validation: a replay must return the draft it already made, not
    # re-judge a payload whose verdict is already recorded in that row.
    replay = _find_replay(db, user.id, idempotency_key)
    if replay is not None:
        return CreatedPost(
            replay, load_connection(db, user.id, replay.social_connection_id), True
        )

    connection = load_connection(db, user.id, data.social_connection_id)

    parts = resolve_thread_parts(data.content, data.parts)

    initial_settings: dict = {}
    if connection:
        initial_settings[str(connection.id)] = {
            "topic_tag": data.topic_tag,
            "community_id": data.community_id,
            "share_with_followers": data.share_with_followers,
            "is_ghost": bool(data.is_ghost or False),
        }

    variant_ids = (
        set(data.connection_content_overrides)
        | set(data.connection_parts_overrides)
        | set(data.connection_platform_settings)
    )
    content_overrides = data.connection_content_overrides
    parts_overrides = data.connection_parts_overrides
    platform_settings = data.connection_platform_settings
    if variant_ids:
        usable_ids, platforms_by_id = resolve_variant_ids(db, user.id, variant_ids)
        content_overrides = keep_owned_variants(content_overrides, usable_ids)
        parts_overrides = keep_owned_variants(parts_overrides, usable_ids)
        platform_settings = keep_owned_variants(platform_settings, usable_ids)
        if content_overrides:
            from app.services.post_variants import merge_content_overrides

            initial_settings = merge_content_overrides(
                initial_settings,
                content_overrides,
                canonical_content=parts[0].content,
                platforms=platforms_by_id,
            )
        if platform_settings:
            from app.services.post_variants import merge_platform_settings

            initial_settings = merge_platform_settings(
                initial_settings,
                {
                    connection_id: value.model_dump(exclude_unset=True)
                    for connection_id, value in platform_settings.items()
                },
                platforms=platforms_by_id,
            )
    if parts_overrides:
        from app.services.post_variants import merge_parts_overrides

        try:
            initial_settings = merge_parts_overrides(
                initial_settings,
                parts_overrides,
                canonical_parts=[part.content for part in parts],
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc

    if target_connection_ids and connection is not None:
        from app.services.post_variants import retarget_settings

        initial_settings = retarget_settings(
            initial_settings,
            owned_target_ids(db, user.id, connection.id, target_connection_ids),
        )

    active_entry = (
        initial_settings.get(str(data.social_connection_id), {})
        if data.social_connection_id
        else {}
    )
    post = Post(
        id=uuid4(),
        user_id=user.id,
        content=parts[0].content,
        status="draft",
        model=data.model,
        social_connection_id=data.social_connection_id if connection else None,
        # Named and not there: disconnected since (an open composer or a chat card), never "no account".
        main_account_gone=bool(data.social_connection_id and not connection),
        topic_tag=active_entry.get("topic_tag", data.topic_tag),
        community_id=active_entry.get("community_id", data.community_id),
        share_with_followers=bool(
            active_entry.get("share_with_followers", data.share_with_followers)
        ),
        is_ghost=bool(active_entry.get("is_ghost", data.is_ghost or False)),
        per_connection_settings=initial_settings,
        created_via=created_via,
        idempotency_key=idempotency_key,
        mcp_grant_id=mcp_grant_id,
    )
    # Only set event_date when the client sent one; otherwise let the column
    # server default fill now() (passing None here would insert NULL).
    if data.event_date is not None:
        post.event_date = data.event_date
    # The first comment, accounts' own comments and the composer's selected
    # accounts (``comment.py``); checked against each account's own limit.
    settings_map = apply_comment_fields(db, post, user.id, data, dict(initial_settings))
    settings_map = apply_target_marks(db, user.id, data, settings_map, post.social_connection_id)
    post.per_connection_settings = settings_map
    # The Auto-plug (``plugs/config.py``), checked with the comment below.
    apply_plug_fields(post, data, user=user, grant_id=plug_grant_id)
    # Parts every account can take, and a comment only where one goes.
    check_multipart_targets(db, post, user.id, len(parts))
    check_comment_limits(db, post, user.id)
    check_plug(db, post, user.id)
    from app.services import post_generation_receipts as receipts

    receipts.before_create(db)
    try:
        db.add(post)
        apply_thread_parts(db, post, parts, user.id)
        receipts.created(db, post, idempotency_key)
        if commit:
            db.commit()
        else:
            db.flush()
    except IntegrityError:
        # Lost the race on uq_posts_idempotency — a concurrent request with the
        # same key won between the pre-select above and this flush.
        db.rollback()
        replay = _find_replay(db, user.id, idempotency_key)
        if replay is None:
            raise
        return CreatedPost(
            replay, load_connection(db, user.id, replay.social_connection_id), True
        )
    if commit:
        db.refresh(post)
    return CreatedPost(post, connection)


def get_post(
    db: Session, user: User, post_id: UUID, *, for_update: bool = False
) -> tuple[Post, SocialConnection | None]:
    """One post with its (user-scoped) connection, or 404.

    Not status-filtered, so session shadows (status ``session_shadow``) are
    fetchable — the thread editor rehydrates parts from them.
    """
    if for_update:
        from .locking import lock_post

        lock_post(db, user.id, post_id)
    query = (
        db.query(Post, SocialConnection)
        .outerjoin(SocialConnection, Post.social_connection_id == SocialConnection.id)
        # The two post/reply JSON mirrors run to ~1 MB on an active account and no
        # caller of this function reads either one (the web post routes, the
        # update/archive services and every ``mcp/*_ops`` caller were checked).
        # ``defer``, not ``load_only``: a whitelist would make every OTHER
        # column lazy, and ``reply_permission`` (post_delivery_validation) and
        # ``platform_avatar_url`` (serialize) ARE read off this row.
        .options(
            defer(SocialConnection.last_posts),
            defer(SocialConnection.last_replies),
        )
        .filter(Post.id == post_id, Post.user_id == user.id)
    )
    row = (query.populate_existing() if for_update else query).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Post not found")
    return row[0], row[1]


def delete_post(db: Session, user: User, post_id: UUID, *, undelivered_only: bool = False) -> None:
    """Delete a post permanently. Commits.

    ``undelivered_only`` (the Archive's delete, however stale its list): refuse
    (409 ``post_not_archived``) a post no longer archived — restored to Draft or
    rescheduled since the list loaded, its pending delivery would go with it;
    refuse (409 ``post_delivered``) a post Published shows — Published and the
    publications feed join ``posts``, so it would vanish from both
    and a post whose delete would drop a delivery record: a scheduled
    delivery that went live, which the FK cascade takes. A post sent only by
    direct publish to an account since disconnected deletes: Published cannot
    show it and its ``publish_tasks`` row is no FK, so it outlives the post.
    """
    post, _connection = get_post(db, user, post_id, for_update=True)

    if undelivered_only:
        if post.status != "archived":
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT,
                "This post was moved out of the Archive, so it wasn't deleted.",
                code=POST_NOT_ARCHIVED,
            )
        shown = published_at_subquery(user.id)
        if db.query(select(shown.c.post_id).where(shown.c.post_id == post.id).exists()).scalar():
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT,
                "This post was published, so it stays in Published.",
                code=POST_DELIVERED,
            )
        if delete_drops_delivery(db, post.id, user.id):
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT,
                "Part of this post went out, so it's kept with its delivery history.",
                code=POST_DELIVERED,
            )

    # Same reason as the bulk clear: the FK cascade would drop a 'publishing' row
    # out from under the Celery publisher, leaving the post live on the platform
    # with no record and no credit charge.
    refuse_if_mid_publish(db, [post.id], user.id)

    delete_post_media(db, post.id)
    db.delete(post)
    db.commit()
