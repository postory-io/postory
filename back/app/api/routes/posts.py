"""Post API routes for managing saved posts.

HTTP concerns only: the logic lives in ``app/services/posts/`` so the
MCP tools reach the same code without going through our own API. The three
session-shaped handlers are ``posts_session.py``; both routers carry the same
``/posts`` prefix and the same ``/api`` mount, so no path moved.

The underscore aliases at the bottom are load-bearing:
``services/agent_runner.py`` and test modules
import these names from HERE and monkeypatch them here, so the move must not be
visible to them.
"""

import logging
from datetime import datetime
from typing import Annotated, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user
from app.database import get_db
from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.schemas.auto_plug import AutoPlugInput
from app.schemas.post import (
    ClearArchiveQuery,
    CreatePostRequest,
    PostListFilters,
    PostResponse,
    PaginatedPostsResponse,
    UnschedulePostRequest,
    UpdatePostRequest,
    UpdatePostStatusRequest,
)
# NOT imported at module level: `agent_runner` pulls in app.agents -> the ADK graph
# -> litellm, ~7 s and ~950 modules. The single handler
# that needs it imports it locally. See app/services/__init__.py.
from app.services.access import require_write_access
from app.services.adk_session import get_session
from app.services.loop_safe_locks import run_off_loop
from app.services.session_edit_lease import async_session_edit_lease
from app.services.posts.created_event import capture_post_created
from app.services.posts.duplicate import capture_duplicated
from app.services.media import delete_media_for_posts, get_post_media
from app.services.post_review import client_review_for, client_reviews_for
from app.services import posts as posts_service
from app.services.publish.cancel import (
    rows_to_keep_clause,
    unschedule_post as service_unschedule,
)
from app.services.coded_http_error import DELIVERY_CHANGED, CodedHTTPException
from app.services.posts.guards import refuse_unless_status
from app.services.post_status import ever_delivered_clause, was_ever_delivered
from app.services.plugs.runs import load_run_summaries, save_plug
from app.services.posts import (
    apply_thread_parts,
    keep_owned_variants,
    load_delivered_connection_ids,
    load_platform_deleted_connection_ids,
    load_publishing_connection_ids,
    post_to_response,
    prune_dead_variant_keys,
    refuse_if_mid_publish,
    resolve_thread_parts,
    resolve_variant_ids,
    strings_to_parts,
)

logger = logging.getLogger(__name__)

from app.api.routes import post_chat_links, tiktok_media

router = APIRouter(prefix="/posts", tags=["Posts"])
router.include_router(post_chat_links.router)
router.include_router(tiktok_media.router)
CurrentUser = Annotated[User, Depends(get_current_active_user)]
DbSession = Annotated[Session, Depends(get_db)]


_capture_post_created = capture_post_created


# Rows an unschedule / Back-to-Draft must NOT delete. The clause itself lives
# with the delivery rules (services/publish/cancel.py) because the MCP
# ``cancel_scheduled`` tool ends a schedule through the same code; this module
# keeps the old private name so its two call sites read unchanged.
_rows_to_keep_clause = rows_to_keep_clause


def _hydrate(db: Session, post: Post, connection: SocialConnection | None) -> PostResponse:
    """The single-post response every write handler returns: full per-part media
    and where the post has really been delivered."""
    media_list = get_post_media(db, post.id)
    delivered = load_delivered_connection_ids(db, [post.id]).get(post.id)
    response = post_to_response(
        post, connection, media_list, delivered_connection_ids=delivered,
        publishing_connection_ids=load_publishing_connection_ids(db, [post.id]).get(post.id),
        platform_deleted_connection_ids=load_platform_deleted_connection_ids(db, [post.id]).get(post.id),
        auto_plug_runs=load_run_summaries(db, [post]).get(post.id),
        client_review=client_review_for(db, post),
    )
    from app.models.user import User
    from app.schemas.post_delivery import PublicationPriceResponse
    from app.services.publish_credits import queued_prices

    owner = db.get(User, post.user_id)
    response.publication_prices = [PublicationPriceResponse(**price) for price in queued_prices(db, owner, post)] if owner is not None else []
    return response


@router.get("", response_model=PaginatedPostsResponse)
def list_posts(
    current_user: CurrentUser,
    db: DbSession,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    connection_id: Optional[str] = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    cursor: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=200),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    has_media: Optional[bool] = Query(default=None),
    created_via: Optional[str] = Query(default=None, max_length=16),
    label_id: Optional[list[UUID]] = Query(None, max_length=50, description="Repeatable: posts carrying any of these labels."),
    delivery: Optional[Literal["waiting", "failed"]] = Query(None, description="With status=scheduled: a delivery still to go out, or failed."),
) -> PaginatedPostsResponse:
    """List posts filtered by status with cursor-based pagination."""
    page = posts_service.list_posts(
        db,
        current_user,
        PostListFilters(
            status=status_filter,
            connection_id=connection_id,
            limit=limit,
            cursor=cursor,
            q=q,
            date_from=date_from,
            date_to=date_to,
            has_media=has_media,
            created_via=created_via,
            label_ids=label_id or [],
            delivery=delivery,
        ),
    )
    plug_runs = load_run_summaries(db, [post for post, _ in page.rows])
    reviews = client_reviews_for(db, [post for post, _ in page.rows])
    return PaginatedPostsResponse(
        posts=[
            post_to_response(
                post,
                conn,
                page.media_by_post.get(post.id, []),
                delivered_connection_ids=page.delivered_by_post.get(post.id),
                publishing_connection_ids=page.publishing_by_post.get(post.id),
                platform_deleted_connection_ids=page.platform_deleted_by_post.get(post.id),
                published_at=page.published_at_by_post.get(post.id),
                published_deliveries=page.deliveries_by_post.get(post.id),
                failed_deliveries=page.failed_by_post.get(post.id),
                publishing_deliveries=page.publishing_rows_by_post.get(post.id),
                list_at=page.list_at_by_post.get(post.id),
                auto_plug_runs=plug_runs.get(post.id),
                client_review=reviews.get(post.id),
            )
            for post, conn in page.rows
        ],
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )


@router.post("", response_model=PostResponse, status_code=status.HTTP_201_CREATED)
def create_post(
    data: CreatePostRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> PostResponse:
    """Create a new post manually."""
    created = posts_service.create_post(db, current_user, data, created_via="web")
    if not created.replayed:
        _capture_post_created(
            db=db,
            user=current_user,
            post=created.post,
            source="manual",
            connection=created.connection,
        )
    return post_to_response(created.post, created.connection)


@router.get("/{post_id}", response_model=PostResponse)
def get_post(
    post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> PostResponse:
    """Fetch a single post with its full per-part media set.

    Used by the thread editor to (re)hydrate parts 1..N with their media from
    the source-of-truth post/shadow. Not status-filtered so session shadows
    (status ``session_shadow``) are fetchable.
    """
    post, connection = posts_service.get_post(db, current_user, post_id)
    return _hydrate(db, post, connection)


@router.post("/{post_id}/duplicate", response_model=PostResponse, status_code=status.HTTP_201_CREATED)
def duplicate_post(
    post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> PostResponse:
    """Duplicate a post into a new independent draft (content + parts + media).

    Used by the Calendar History "Duplicate" action to repurpose a past post.
    Copies the source's text parts and per-part media (server-side R2 copy);
    the new post is always a fresh ``draft`` with no schedule.
    """
    dup = posts_service.duplicate_post(db, current_user, post_id)
    # `post_created` (source duplicate) and `post_repurposed`: MCP `duplicate_draft` fires the same.
    capture_duplicated(db, current_user, dup)
    post, connection, media_list = dup.post, dup.connection, dup.media_list
    return post_to_response(post, connection, media_list)


@router.put("/{post_id}", response_model=PostResponse)
async def update_post(
    post_id: UUID,
    data: UpdatePostRequest,
    current_user: CurrentUser,
    db: DbSession,
    session_id: str | None = Query(default=None),
) -> PostResponse:
    """Update post content and per-account settings.

    Semantics:
    - Only fields present in the request body are applied (see model_fields_set).
    - topic_tag / community_id / share_with_followers are stored per
      social_connection_id in `per_connection_settings`. The top-level
      columns mirror the values for the currently active connection
      (what the publish pipeline uses).
    - Switching `social_connection_id` without passing per-account fields
      loads the stored values for the new connection (or defaults).
    """
    # The docstring above is the published OpenAPI description — it stays here
    # verbatim even though the logic moved, or the contract diff loses it.
    # The save waits for the post's row lock: off the loop, or a second save of the
    # same post would freeze the worker that must close the first (loop_safe_locks).
    if session_id is not None:
        session = await get_session(current_user.id, session_id)
        if not session or not any(
            p.get("db_post_id") == str(post_id)
            for p in list(session.state.get("posts") or []) + list(session.state.get("archived_posts") or [])
        ):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session post not found")
        async with async_session_edit_lease(current_user.id, session_id):
            post, connection = await run_off_loop(
                posts_service.update_post, db, current_user, post_id, data, owner_edit=True)
    else:
        # The owner's own save: its MCP-frozen deliveries send this version.
        post, connection = await run_off_loop(
            posts_service.update_post, db, current_user, post_id, data, owner_edit=True)
    return _hydrate(db, post, connection)


@router.patch("/{post_id}/status", response_model=PostResponse)
def update_post_status(
    post_id: UUID,
    data: UpdatePostStatusRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> PostResponse:
    """Change post status."""
    post, connection = posts_service.get_post(db, current_user, post_id)
    if data.status.value == "archived":
        # One archive path for the web and the MCP `archive_draft` tool: it
        # cancels live schedule rows, refuses mid-publish and commits.
        post = posts_service.archive_post(db, current_user, post, expect_status=data.expect_status)
        return _hydrate(db, post, connection)
    # Read again under the post's lock, held to the commit below: a delivery
    # scheduled meanwhile (its create takes this lock) is either seen by
    # ``expect_status`` or waits, never deleted by a "back to draft" that
    # checked a stale status. Taken after the archive branch, which locks in
    # its own order (delivery locks, then the post).
    post, connection = posts_service.get_post(db, current_user, post_id, for_update=True)
    refuse_unless_status(post, data.expect_status)
    if data.status.value == "draft":
        # Restore / Back to Draft: the one path MCP `restore_draft` takes too
        # (drops the rows a draft must not keep, re-anchors the card; commits).
        if was_ever_delivered(db, post.id, current_user.id):
            require_write_access(current_user)  # a published post is no draft to take back in view mode
        post = posts_service.return_to_draft(db, current_user, post)
        return _hydrate(db, post, connection)
    require_write_access(current_user)  # view mode archives a draft and takes one back, no more
    post.status = data.status.value
    post.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(post)
    return _hydrate(db, post, connection)


@router.put("/{post_id}/auto-plug", response_model=PostResponse)
def update_auto_plug(
    post_id: UUID,
    data: AutoPlugInput,
    current_user: CurrentUser,
    db: DbSession,
) -> PostResponse:
    """Change or remove the Auto-plug of a post that already went out, while
    one of its deliveries still watches its likes (409 ``auto_plug_settled``
    once each has fired or ended). Only the plug changes."""
    post, connection = posts_service.get_post(db, current_user, post_id, for_update=True)
    save_plug(db, post, data)
    db.refresh(post)
    return _hydrate(db, post, connection)


@router.post("/{post_id}/unschedule", response_model=PostResponse)
def unschedule_post(
    post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    data: Optional[UnschedulePostRequest] = None,
) -> PostResponse:
    """Move a scheduled post back to draft.

    Drops the schedule rows that keep the post in the queue (pending/failed/
    cancelled/skipped) so it leaves cleanly. A 'publishing' row is left alone:
    it's mid-flight in the Celery publisher, and deleting it would race that
    task (risking a lost record or a duplicate platform post) — the post stays
    'scheduled' until the publisher reconciles it. An already-published row is
    also kept so a partially-published post doesn't lose its history; it
    archives the post instead. Backs the Scheduled-tab card's "Move to Drafts"
    action.
    """
    # The rules above are `services/publish/cancel.py::unschedule_post` — the
    # MCP `cancel_scheduled` tool ends a schedule through the same code, so a
    # docstring is the wrong place to keep them. (A comment, not part of the
    # docstring: the docstring is the public OpenAPI description.)
    if data is not None and data.expect_delivery_ids is not None:
        # The rows the user confirmed dropping, compared under the post lock (a
        # delivery's create takes it) and the rows' own (the scheduler's claim
        # takes those): a sibling scheduled or claimed since the read refuses.
        post, connection = posts_service.get_post(db, current_user, post_id, for_update=True)
        dropped = {
            row_id
            for (row_id,) in db.query(ScheduledPost.id)
            .filter(
                ScheduledPost.post_id == post_id,
                ScheduledPost.user_id == current_user.id,
                ~_rows_to_keep_clause(),
            )
            .with_for_update()
        }
        if dropped != set(data.expect_delivery_ids):
            db.rollback()
            raise CodedHTTPException(
                status.HTTP_409_CONFLICT,
                "This post's deliveries changed in the meantime. Reload to see them.",
                code=DELIVERY_CHANGED,
            )
    else:
        post, connection = posts_service.get_post(db, current_user, post_id)
    service_unschedule(db, current_user, post)
    db.commit()
    db.refresh(post)
    return _hydrate(db, post, connection)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
# Sync on purpose: the body is blocking SQLAlchemy + blocking boto3, and a bulk
# clear can run for seconds. As `async def` that stalled the event loop of a
# single uvicorn worker for the whole delete; as a plain `def` FastAPI runs it in
# the threadpool. (A comment, not a docstring — the docstring is the public
# OpenAPI description.)
def delete_all_posts_by_status(
    current_user: CurrentUser,
    db: DbSession,
    query: Annotated[ClearArchiveQuery, Query()],
) -> None:
    """Delete every archived post for good. Takes no filter: any other parameter is refused (422)."""
    # One posts SELECT decides both which blobs die and which rows die, exactly
    # as the per-post loop did — no R2 round-trip (and no second snapshot) sits
    # between the two. Then one batched R2 delete for the whole set, before the
    # DB commit: this endpoint's ordering contract, NOT purge_user_data's
    # commit-then-delete invariant.
    # Replies are not listed in any tab (`not_a_reply`), so "Clear archived"
    # must not reach them either: deleting a sent reply would also cascade its
    # delivery rows away and take the Data page's "via AI app" chip with them.
    # A post that went out is not in the Archive list and is never cleared in
    # bulk: the cascade would take its delivery history out of Published too.
    posts = db.query(Post).filter(
        Post.user_id == current_user.id,
        Post.status == query.status,
        posts_service.not_a_reply(),
        ~ever_delivered_clause(),
        # Locked, its status read again under the lock: one restored in another tab meanwhile is no longer cleared.
        # In id order, as every other lock of several posts (``media_locking.lock_posts``).
    ).order_by(Post.id).with_for_update(of=Post).all()
    # ScheduledPost rows die by FK cascade, with no guard of their own. A row
    # mid-publish would then have its per-part commit update zero rows
    # (StaleDataError) with the post already live on the platform and no record
    # of it. Refuse the whole clear until it resolves — publishing takes seconds.
    refuse_if_mid_publish(db, [p.id for p in posts], current_user.id)
    delete_media_for_posts(db, [p.id for p in posts])
    for p in posts:
        db.delete(p)
    db.commit()


@router.delete("/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_post(
    post_id: UUID,
    current_user: CurrentUser,
    db: DbSession,
    undelivered_only: bool = Query(False, description="The Archive's delete: refuse (409 post_not_archived) a post no longer archived, and (409 post_delivered) a post Published shows or whose delete would drop a delivery record."),
) -> None:
    """Delete a post permanently."""
    posts_service.delete_post(db, current_user, post_id, undelivered_only=undelivered_only)


# ─── moved-helper aliases ────────────────────────────────────────────────────
# These helpers now live in ``app/services/posts/``. The names stay HERE because
# other modules import them from this one and tests monkeypatch them on this
# module — a repoint would break the patch silently (the patched attribute would
# no longer be the one the caller reads). Do not delete without repointing every
# importer: ``services/agent_runner.py``, ``tests/unit/api/test_posts_helpers.py``,
# ``tests/unit/services/test_threads_util.py``,
# ``tests/integration/api/test_posts_threads.py``, ``tests/test_agent_runner.py``.
# (The chat-session code imports the ``app.services.posts`` names directly since
# the sessions route split; patch those in ``app.services.sessions.posts``.)
_resolve_thread_parts = resolve_thread_parts
_strings_to_parts = strings_to_parts
_apply_thread_parts = apply_thread_parts
_resolve_variant_ids = resolve_variant_ids
_keep_owned_variants = keep_owned_variants
_prune_dead_variant_keys = prune_dead_variant_keys
_refuse_if_mid_publish = refuse_if_mid_publish
_load_delivered_connection_ids = load_delivered_connection_ids
_post_to_response = post_to_response
