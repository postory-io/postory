"""The wire shape of one ``scheduled_posts`` row — ``ScheduledPostResponse``.

Moved out of ``api/routes/scheduled_posts.py`` so the write path
(``services/scheduled_posts_write.py``) and the action router
(``api/routes/scheduled_posts_actions.py``) shape rows without importing a
route module. Pure: reads the row and its loaded relationships, writes nothing.
"""

from typing import Iterable, Optional

from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.exc import UnmappedInstanceError

from app.models.platform_deletion import DONE_STATUSES, PlatformDeletion
from app.models.scheduled_post import ScheduledPost
from app.schemas.post_label import PostLabelResponse
from app.schemas.scheduled_post import (
    ApprovedDelivery,
    ApprovedDeliveryPart,
    ScheduledPostResponse,
)
from app.services.delivery_supersede import superseded_ids
from app.services.mcp_client_names import client_identity_for_row, identity_fields, prime_client_names
from app.services.networks.catalog import delivery_post_type
from app.services.post_labels import labels_for_row, prime_labels
from app.services.publish import added_comment, async_delivery
from app.services.publish.reply_target import read_target
from app.services.publish.waiting import next_part

#: ``db.info`` key: ``{scheduled_post_id: bool}`` — deleted from its platform.
_DELETED_CACHE_KEY = "_scheduled_platform_deleted"


def prime_platform_deleted(db: Session, rows: Iterable[ScheduledPost]) -> None:
    """Load, in one query, which of a page's published rows were deleted from
    their platform — their root part (``part_index`` 0, the last one a delete
    removes: ``publish/platform_delete`` goes newest first) is gone."""
    ids = [r.id for r in rows if r.status == "published"]
    if not ids:
        return
    gone = {
        delivery_id
        for (delivery_id,) in db.query(PlatformDeletion.delivery_id).filter(
            PlatformDeletion.delivery_id.in_(ids),
            PlatformDeletion.part_index == 0,
            PlatformDeletion.status.in_(DONE_STATUSES),
        )
    }
    db.info.setdefault(_DELETED_CACHE_KEY, {}).update({i: i in gone for i in ids})


#: ``db.info`` key: ``{scheduled_post_id: bool}`` — a failure a later delivery replaced.
_SUPERSEDED_CACHE_KEY = "_scheduled_superseded"


def prime_superseded(db: Session, rows: Iterable[ScheduledPost]) -> None:
    """Load, in one query, which of a page's failed rows a later delivery to
    the same account superseded (``delivery_supersede``)."""
    rows = [r for r in rows if r.status == "failed"]
    if not rows:
        return
    replaced = superseded_ids(db, rows)
    db.info.setdefault(_SUPERSEDED_CACHE_KEY, {}).update({r.id: r.id in replaced for r in rows})


#: ``db.info`` key: ``{post_id: client_review dict | None}``.
_CLIENT_REVIEW_CACHE_KEY = "_scheduled_client_review"


def prime_client_reviews(db: Session, rows: Iterable[ScheduledPost]) -> None:
    """Load, fresh, each post's ``client_review`` for a page of rows: one
    query for the posts' requests, one fingerprint per post that has one."""
    from app.services.post_review import client_reviews_for

    posts = list({r.post_id: r.post for r in rows if r.post is not None}.values())
    if not posts:
        return
    reviews = client_reviews_for(db, posts)
    db.info.setdefault(_CLIENT_REVIEW_CACHE_KEY, {}).update({post.id: reviews.get(post.id) for post in posts})


def prime_page(db: Session, rows: list[ScheduledPost]) -> None:
    """Everything a page of rows reads beyond the rows: labels, deletions,
    superseded failures, client reviews and who wrote each post and row."""
    prime_client_names(db, {who.mcp_grant_id for r in rows for who in (r, r.post) if who is not None})
    prime_labels(db, {r.post_id for r in rows})
    prime_platform_deleted(db, rows)
    prime_superseded(db, rows)
    prime_client_reviews(db, rows)


def _client_review(sp: ScheduledPost) -> Optional[dict]:
    """The row's post's ``client_review``: the page's primed cache, else one
    read for this post; None for a stand-in with no session (unit tests)."""
    if sp.post is None:
        return None
    try:
        db = object_session(sp)
    except UnmappedInstanceError:
        return None
    if db is None:
        return None
    cache = db.info.setdefault(_CLIENT_REVIEW_CACHE_KEY, {})
    if sp.post_id not in cache:
        prime_client_reviews(db, [sp])
    return cache.get(sp.post_id)


def _superseded(sp: ScheduledPost) -> bool:
    """Whether this failed row's account got the post later: the page's primed
    cache, else one query; False for a stand-in with no session (unit tests)."""
    if sp.status != "failed":
        return False
    try:
        db = object_session(sp)
    except UnmappedInstanceError:
        return False
    if db is None:
        return False
    cache = db.info.setdefault(_SUPERSEDED_CACHE_KEY, {})
    if sp.id not in cache:
        prime_superseded(db, [sp])
    return bool(cache.get(sp.id))


def _platform_deleted(sp: ScheduledPost) -> bool:
    """Whether the delivery is gone from its platform: the page's primed cache,
    else one query; False for a stand-in with no session (unit tests)."""
    if sp.status != "published":
        return False
    try:
        db = object_session(sp)
    except UnmappedInstanceError:
        return False
    if db is None:
        return False
    cache = db.info.setdefault(_DELETED_CACHE_KEY, {})
    if sp.id not in cache:
        prime_platform_deleted(db, [sp])
    return bool(cache.get(sp.id))


def _shown(m, retention_notes: bool) -> bool:
    """An attachment the row lists: an uploaded one, and with ``retention_notes``
    (the web app's own read) one the user's media settings removed,
    so the post says why its file is gone. Every other reader (MCP, the public
    API, writes) keeps uploaded files only; the publisher reads its own
    (``publish/media_selection``: uploaded only)."""
    if m.status == "uploaded":
        return True
    return retention_notes and m.status == "removed" and getattr(m, "removed_reason", None) == "retention"


def _media_dict(m) -> dict:
    extra = {"removed_reason": m.removed_reason} if getattr(m, "removed_reason", None) else {}
    return {
        "id": str(m.id),
        "public_url": m.public_url,
        "media_type": m.media_type,
        "mime_type": m.mime_type,
        "file_size": m.file_size,
        "file_name": m.file_name,
        "status": m.status,
        "position": m.position,
        "uploaded_at": m.uploaded_at.isoformat() if m.uploaded_at else None,
        "expires_at": m.expires_at.isoformat() if m.expires_at else None,
        "duration_seconds": m.duration_seconds,
        "width": m.width,
        "height": m.height,
        "frame_rate": m.frame_rate,
        **extra,
    }


def _frozen_media(sp: ScheduledPost, snapshot: list, retention_notes: bool = False) -> dict[str, dict]:
    """The attachments a frozen snapshot names, by id — read from the media
    table, so one since removed from the draft still shows: the publisher
    sends it by id (``publish/media_selection``: the owner's, uploaded). One
    query, and only for a row whose snapshot names any; none for a stand-in
    with no session (unit tests)."""
    ids = {str(v) for item in snapshot if isinstance(item, dict) for v in (item.get("media_ids") or [])}
    if not ids:
        return {}
    try:
        db = object_session(sp)
    except UnmappedInstanceError:
        return {}
    if db is None:
        return {}
    from app.models.post_media import PostMedia

    rows = db.query(PostMedia).filter(
        PostMedia.id.in_(ids),
        PostMedia.user_id == sp.user_id,
        PostMedia.status.in_(("uploaded", "removed")),
    ).all()
    return {str(m.id): _media_dict(m) for m in rows if _shown(m, retention_notes)}


def _tiktok_look(sp: ScheduledPost, approval: Optional[dict], post_media: list[dict]) -> tuple[Optional[int], Optional[str]]:
    """A TikTok delivery's cover: (a video's moment in ms, a photo post's cover photo id). Read from what
    the delivery froze, else from the post's own settings; a row confirmed on the old review page
    (until 2026-12-25) keeps them in its approval."""
    part = next(iter(sp.resolved_parts or []), None) or {}
    frozen = part.get("network_settings") if isinstance(part, dict) else None
    stored = (getattr(sp.post, "per_connection_settings", None) or {}).get(str(sp.social_connection_id)) or {}
    options = approval["options"] if approval else (frozen if frozen is not None else stored)
    media = [str(i) for i in (approval["media"] if approval else part.get("media_ids") or [m["id"] for m in post_media])]
    videos = {m["id"] for m in post_media if m.get("media_type") == "video"}
    if not media:
        return None, None
    if (options.get("post_type") == "video") if approval else media[0] in videos:
        return options.get("video_cover_timestamp_ms") or 0, None
    cover = options.get("photo_cover_index") or 0
    return None, media[cover if cover < len(media) else 0]


def _approved_delivery(sp: ScheduledPost, retention_notes: bool = False) -> Optional[ApprovedDelivery]:
    """The frozen snapshot this row will send, or None when the draft is live.

    The condition is the publisher's own: ``resolve_scheduled_parts`` treats the
    snapshot as authoritative exactly when ``parts_confirmed_at`` is set and the
    snapshot is non-empty. Anything else — every web row, whose ``resolved_parts``
    is written at send time as a record — keeps the live draft, so it gets None
    and its wire shape is unchanged.
    """
    snapshot = sp.resolved_parts or []
    if sp.parts_confirmed_at is None or not snapshot:
        return None
    confirmed = sp.confirmed_settings if isinstance(sp.confirmed_settings, dict) else {}
    frozen = _frozen_media(sp, snapshot, retention_notes)
    parts = []
    for item in snapshot:
        if not isinstance(item, dict):
            continue
        ids = [str(value) for value in (item.get("media_ids") or [])]
        parts.append(ApprovedDeliveryPart(
            content=item.get("text") or "",
            media_ids=ids,
            media=[frozen[i] for i in ids if i in frozen],
        ))
    return ApprovedDelivery(
        confirmed_at=sp.parts_confirmed_at,
        parts=parts,
        content=parts[0].content if parts else None,
        is_thread=len(parts) > 1,
        # The publisher merges confirmed_settings over exactly these two
        # defaults, so mirroring them is what makes this block the truth about
        # what goes out rather than a partial view of it.
        topic_tag=None,
        is_ghost=False,
        community_id=confirmed.get("community_id"),
        share_with_followers=bool(confirmed.get("share_with_followers", True)),
        source=sp.created_via,
        # Memoised on the request's session (``services/mcp_client_names``), so a
        # page of rows sharing one grant costs one query and one with no MCP
        # rows none. Only a label that resolves is returned: DCR client rows are
        # swept independently of grants.
        **identity_fields(client_identity_for_row(sp)),
    )


def _scheduled_post_to_response(sp: ScheduledPost, *, retention_notes: bool = False) -> ScheduledPostResponse:
    """Convert a ScheduledPost model to response with joined post/connection data.

    ``retention_notes``: also list the files the media settings removed (``_shown``)."""
    post_content = None
    post_parts: list[str] = []
    is_thread = False
    post_topic_tag = None
    post_community_id = None
    post_share_with_followers = True
    post_is_ghost = False
    post_media: list[dict] = []
    post_segments: list[dict] = []
    reply_to = None
    labels: list[PostLabelResponse] = []
    approval = (getattr(sp, "confirmed_settings", None) or {}).get("tiktok")
    repeat_interval = None
    repeat_until = None

    if sp.post:
        labels = [PostLabelResponse.model_validate(lab) for lab in labels_for_row(sp.post)]
        repeat_interval = getattr(sp.post, "repeat_interval", None)
        repeat_until = getattr(sp.post, "repeat_until", None) if repeat_interval else None
        from app.services.post_variants import effective_post_parts
        from app.services.post_variants import (
            effective_connection_settings,
            effective_post_content,
        )

        connection = sp.social_connection or sp.social_connection_id
        post_content = effective_post_content(sp.post, connection)
        post_parts = effective_post_parts(sp.post, connection)
        is_thread = len(post_parts) > 1
        entry = effective_connection_settings(sp.post, sp.social_connection_id)
        post_topic_tag = entry["topic_tag"]
        post_community_id = entry["community_id"]
        post_share_with_followers = entry["share_with_followers"]
        post_is_ghost = entry["is_ghost"]
        # Three snapshot columns on the post row we already hold — no extra
        # query, and None for every post that is not a reply.
        reply_to = read_target(sp.post)

        def _sorted_uploaded(media) -> list:
            return sorted(
                (m for m in (media or []) if _shown(m, retention_notes)),
                key=lambda x: x.position,
            )

        # Part 1 media (segment_id IS NULL via the filtered relationship).
        post_media = [_media_dict(m) for m in _sorted_uploaded(sp.post.media)]

        if approval:
            # The delivered sequence (the creator's order); the cover is marked by photo_cover_media_id, never
            # moved to the front — a cover-first card read as a reverted reorder.
            by_id = {item["id"]: item for item in post_media}
            post_media = [by_id[i] for i in approval["media"] if i in by_id]
            post_content = approval["caption"]
        # Full per-part structure (part 1 + each segment with its own media).
        if is_thread:
            post_segments = [{"content": post_parts[0], "media": post_media}]
            canonical_segments = sorted(sp.post.segments, key=lambda s: s.position)
            for index, content in enumerate(post_parts[1:]):
                seg = canonical_segments[index] if index < len(canonical_segments) else None
                post_segments.append(
                    {
                        "content": content,
                        "media": (
                            [_media_dict(m) for m in _sorted_uploaded(seg.media)]
                            if seg is not None
                            else []
                        ),
                    }
                )

    conn_platform = None
    conn_username = None
    conn_display_name = None
    conn_avatar_url = None

    if sp.social_connection:
        conn_platform = sp.social_connection.platform
        conn_username = sp.social_connection.platform_username
        conn_display_name = sp.social_connection.platform_display_name
        conn_avatar_url = sp.social_connection.platform_avatar_url

    video_cover_ms, photo_cover = (
        _tiktok_look(sp, approval, post_media) if conn_platform == "tiktok" else (None, None))
    return ScheduledPostResponse(
        id=sp.id,
        post_id=sp.post_id,
        social_connection_id=sp.social_connection_id,
        user_id=sp.user_id,
        scheduled_at=sp.scheduled_at,
        status=sp.status,
        mode=sp.mode,
        retry_count=sp.retry_count,
        failure_code=added_comment.shown_code(sp),
        media_reason=sp.media_reason,
        published_at=sp.published_at,
        platform_post_id=sp.platform_post_id,
        platform_post_url=sp.platform_post_url,
        next_retry_at=sp.next_retry_at,
        cancel_requested_at=sp.cancel_requested_at,
        platform_post_ids=sp.platform_post_ids or [],
        published_part_count=sp.published_part_count,
        # What an async transfer with nothing out yet is doing (as Publish now's
        # status read, ``publish/views.tasks_status``).
        delivery_stage=(async_delivery.stage(sp)
                        if sp.status == "publishing" and not sp.published_part_count else None),
        next_part=next_part(sp),
        delivery_note=async_delivery.note(sp) if sp.status == "published" else None,
        created_at=sp.created_at,
        updated_at=sp.updated_at,
        post_content=post_content,
        post_parts=post_parts,
        is_thread=is_thread,
        post_topic_tag=post_topic_tag,
        post_community_id=post_community_id,
        post_share_with_followers=post_share_with_followers,
        post_is_ghost=post_is_ghost,
        post_media=post_media,
        post_segments=post_segments,
        social_connection_platform=conn_platform,
        social_connection_username=conn_username,
        social_connection_display_name=conn_display_name,
        social_connection_avatar_url=conn_avatar_url,
        created_via=sp.created_via,
        approved_delivery=_approved_delivery(sp, retention_notes),
        reply_to=reply_to,
        **identity_fields(client_identity_for_row(sp)),
        post_created_via=getattr(sp.post, "created_via", None),
        **identity_fields(client_identity_for_row(sp.post), prefix="post_"),
        labels=labels,
        platform_deleted=_platform_deleted(sp),
        superseded=_superseded(sp),
        video_cover_timestamp_ms=video_cover_ms,
        tiktok_inbox=sp.status == "published" and
            ((getattr(sp, "confirmed_settings", None) or {}).get("tiktok_state") or {}).get("phase") == "inbox",
        photo_cover_media_id=photo_cover,
        repeat_interval=repeat_interval,
        repeat_until=repeat_until,
        post_type=delivery_post_type(conn_platform, sp.resolved_parts, sp.post, sp.social_connection_id),
        client_review=_client_review(sp),
    )
