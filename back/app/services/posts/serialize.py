"""Post → JSON. Two shapes, one source of truth for the part/media grouping.

* ``post_to_response`` is the web shape every ``/api/posts`` route returns.
* ``post_to_mcp_dict`` is the agent shape — parts-shaped on purpose
  so it round-trips into ``update_draft`` unchanged.

Both regroup a flat media list onto part 1 (``segment_id IS NULL``) vs. each
segment, and sort segments and media by ``position``.

Moved out of ``app/api/routes/posts.py`` unchanged apart from the new
``created_via`` field and the MCP shape.
"""


from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.models.social_connection import SocialConnection
from app.schemas.post import PostResponse
from app.services.mcp_client_names import client_identity_for_row, identity_fields
from app.services.publish.reply_target import read_target

from .guards import edit_version
from .validation import validate_draft


def load_delivered_connection_ids(db: Session, post_ids: list) -> dict:
    """``{post_id: [connection_id, ...]}`` — the distinct accounts each post has
    really been delivered to (published schedule rows ∪ successful direct
    publishes), oldest delivery first. One query for the whole page."""
    if not post_ids:
        return {}
    from app.models.publish_task import PublishTask

    scheduled = (
        db.query(
            ScheduledPost.post_id,
            ScheduledPost.social_connection_id,
            func.min(ScheduledPost.published_at).label("at"),
        )
        .filter(
            ScheduledPost.post_id.in_(post_ids),
            ScheduledPost.status == "published",
        )
        .group_by(ScheduledPost.post_id, ScheduledPost.social_connection_id)
    )
    direct = (
        db.query(
            PublishTask.post_id,
            PublishTask.social_connection_id,
            func.min(PublishTask.created_at).label("at"),
        )
        .filter(
            PublishTask.post_id.in_(post_ids),
            PublishTask.status == "success",
            PublishTask.social_connection_id.isnot(None),
        )
        .group_by(PublishTask.post_id, PublishTask.social_connection_id)
    )
    rows = sorted(
        scheduled.all() + direct.all(),
        key=lambda r: (r.at is None, r.at),
    )
    out: dict = {}
    for post_id, connection_id, _at in rows:
        seen = out.setdefault(post_id, [])
        if connection_id not in seen:
            seen.append(connection_id)
    return out


def load_platform_deleted_connection_ids(db: Session, post_ids: list) -> dict:
    """``{post_id: [connection_id, ...]}`` — the accounts each post went to
    directly (a Publish now) whose every successful copy Postory deleted from its
    platform: the root part's ``platform_deletions`` row is done, as
    ``posts.published.platform_deleted_ids`` reads it. A scheduled delivery says
    it on its own row (``platform_deleted``). One query for the whole page."""
    if not post_ids:
        return {}
    from sqlalchemy import and_

    from app.models.platform_deletion import DONE_STATUSES, PlatformDeletion
    from app.models.publish_task import PublishTask

    out: dict = {}
    for post_id, connection_id in (
        db.query(PublishTask.post_id, PublishTask.social_connection_id)
        .outerjoin(
            PlatformDeletion,
            and_(
                PlatformDeletion.delivery_id == PublishTask.id,
                PlatformDeletion.part_index == 0,
                PlatformDeletion.status.in_(DONE_STATUSES),
            ),
        )
        .filter(
            PublishTask.post_id.in_(post_ids),
            PublishTask.status == "success",
            PublishTask.social_connection_id.isnot(None),
        )
        .group_by(PublishTask.post_id, PublishTask.social_connection_id)
        .having(
            func.count(func.distinct(PlatformDeletion.delivery_id))
            == func.count(func.distinct(PublishTask.id))
        )
        .all()
    ):
        out.setdefault(post_id, []).append(connection_id)
    return out


def load_publishing_connection_ids(db: Session, post_ids: list) -> dict:
    """``{post_id: [connection_id, ...]}`` — the accounts a Publish now of each post
    still holds (``pending`` / ``publishing``: a thread waiting on its next part
    too), as ``publish.claims.publishing_accounts`` refuses a second copy for.
    One query for the whole page."""
    if not post_ids:
        return {}
    from app.models.publish_task import PublishTask
    from app.services.publish.direct import ACTIVE_TASK_STATUSES

    out: dict = {}
    for post_id, connection_id in (
        db.query(PublishTask.post_id, PublishTask.social_connection_id)
        .filter(
            PublishTask.post_id.in_(post_ids),
            PublishTask.status.in_(ACTIVE_TASK_STATUSES),
            PublishTask.social_connection_id.isnot(None),
        )
        .order_by(PublishTask.created_at)
        .all()
    ):
        seen = out.setdefault(post_id, [])
        if connection_id not in seen:
            seen.append(connection_id)
    return out


def _group_media(post, media_list: list | None) -> tuple[list, dict]:
    """``(part-1 media, {segment_id: [media]})`` from a flat list or the ORM."""
    if media_list is not None:
        # An ``unplaced`` row is on no part: never part 1.
        media_list = [m for m in media_list if not getattr(m, "unplaced", False)]
        part1_media = [m for m in media_list if m.segment_id is None]
        seg_media: dict = {}
        for m in media_list:
            if m.segment_id is not None:
                seg_media.setdefault(m.segment_id, []).append(m)
        return part1_media, seg_media
    return list(post.media or []), {s.id: list(s.media or []) for s in post.segments}


def post_to_response(
    post: Post,
    connection: SocialConnection | None = None,
    media_list: list | None = None,
    delivered_connection_ids: list | None = None,
    publishing_connection_ids: list | None = None,
    platform_deleted_connection_ids: list | None = None,
    published_at=None,
    published_deliveries: list | None = None,
    failed_deliveries: list | None = None,
    publishing_deliveries: list | None = None,
    list_at=None,
    auto_plug_runs: list | None = None,
    client_review: dict | None = None,
) -> PostResponse:
    """Convert a Post model to PostResponse with optional social connection info.

    ``media_list`` (when given) is the post's full media set across all parts;
    it's grouped by ``segment_id`` here — NULL → part 1's ``media``, otherwise
    onto the matching segment. When omitted, the ORM relationships are used.
    """
    from app.schemas.post import SegmentResponse
    from app.schemas.post_label import PostLabelResponse
    from app.schemas.post_media import PostMediaResponse
    from app.services.post_labels import labels_for_row

    def _resp(m) -> PostMediaResponse:
        return PostMediaResponse(
            id=m.id,
            public_url=m.public_url,
            media_type=m.media_type,
            mime_type=m.mime_type,
            file_size=m.file_size,
            file_name=m.file_name,
            status=m.status,
            position=m.position,
            uploaded_at=m.uploaded_at,
            expires_at=m.expires_at,
            duration_seconds=m.duration_seconds,
            width=m.width,
            height=m.height,
            frame_rate=m.frame_rate,
            # getattr: the unit tests' media stand-ins predate these columns.
            alt_text=getattr(m, "alt_text", None),
            asset_id=getattr(m, "asset_id", None),
            removed_reason=getattr(m, "removed_reason", None),
        )

    part1_media, seg_media = _group_media(post, media_list)

    media_responses = [
        _resp(m) for m in sorted(part1_media, key=lambda x: x.position)
    ]

    segments = [
        SegmentResponse(
            id=s.id,
            content=s.content,
            media=[
                _resp(m)
                for m in sorted(seg_media.get(s.id, []), key=lambda x: x.position)
            ],
            delay_seconds=getattr(s, "delay_seconds", None),
        )
        for s in sorted(post.segments, key=lambda s: s.position)
    ]

    return PostResponse(
        id=post.id,
        content=post.content,
        segments=segments,
        is_thread=post.is_thread,
        status=post.status,
        model=post.model,
        social_connection_id=post.social_connection_id,
        social_connection_platform=connection.platform if connection else None,
        social_connection_username=connection.platform_username if connection else None,
        social_connection_display_name=connection.platform_display_name if connection else None,
        social_connection_avatar_url=connection.platform_avatar_url if connection else None,
        topic_tag=post.topic_tag,
        community_id=post.community_id,
        share_with_followers=post.share_with_followers,
        is_ghost=post.is_ghost,
        per_connection_settings=post.per_connection_settings or {},
        media=media_responses,
        first_comment=getattr(post, "first_comment", None),
        first_comment_delay_seconds=getattr(post, "first_comment_delay_seconds", None),
        # The Auto-plug and each delivery's run
        # (``plugs.runs.load_run_summaries``); getattr for the test stand-ins.
        plug_min_likes=getattr(post, "plug_min_likes", None),
        plug_window_minutes=getattr(post, "plug_window_minutes", None),
        plug_reply=getattr(post, "plug_reply", None),
        plug_repost=bool(getattr(post, "plug_repost", False)),
        auto_plug_runs=auto_plug_runs or [],
        created_at=post.created_at,
        updated_at=post.updated_at,
        event_date=post.event_date,
        edit_version=edit_version(post),
        delivered_connection_ids=delivered_connection_ids or [],
        publishing_connection_ids=publishing_connection_ids or [],
        platform_deleted_connection_ids=platform_deleted_connection_ids or [],
        published_at=published_at,
        list_at=list_at,
        published_deliveries=published_deliveries or [],
        failed_deliveries=failed_deliveries or [],
        publishing_deliveries=publishing_deliveries or [],
        # getattr, not attribute access: this shaper is called with lightweight
        # stand-ins in the unit tests, and a missing provenance is a legitimate
        # value (older rows have none).
        created_via=getattr(post, "created_via", None),
        # Cached per session: a list caller primes the page in one query
        # (``listing.list_posts``); a single-post caller costs one at most.
        **identity_fields(client_identity_for_row(post), prefix="mcp_"),
        # Off the post's own snapshot columns — no query, and None for every
        # post that is not a reply.
        reply_to=read_target(post),
        # Primed per page by ``listing.list_posts``; one query for a single post.
        labels=[PostLabelResponse.model_validate(lab) for lab in labels_for_row(post)],
        # ``services/post_review.client_review_for`` — the caller's, it needs the db.
        client_review=client_review,
    )


def _iso(value) -> str | None:
    return value.isoformat() if value is not None else None


def _media_item(m) -> dict:
    """One attachment as an agent reads it: ``alt_text`` only when set, so a
    model can read back the alt it set or the one taken from the library;
    ``asset_id`` (its library file, what ``read_video`` takes) only when it has one."""
    item = {"id": str(m.id), "type": m.media_type, "url": m.public_url}
    if asset_id := getattr(m, "asset_id", None):
        item["asset_id"] = str(asset_id)
    alt = getattr(m, "alt_text", None)  # test stand-ins may predate the column
    if alt:
        item["alt_text"] = alt
    return item


def agent_media(items: list) -> list:
    """The attachments an agent surface (MCP, ``/api/v1``) counts and lists:
    uploaded files only. ``get_post_media`` and the list's batch load keep
    ``removed`` rows for the web app's retention notes, so the
    agent-facing shapes drop them here (``scheduled_posts_serialize._shown``)."""
    return [m for m in items if m.status == "uploaded"]


def post_to_mcp_dict(
    db: Session,
    post: Post,
    connection: SocialConnection | None = None,
    media_list: list | None = None,
) -> dict:
    """The agent-facing draft shape.

    Parts-shaped on purpose: ``parts[n].id`` is the segment id ``update_draft``
    needs to keep a part's media across an edit, so a draft read here can be
    written straight back. Dates are ISO 8601 with an offset; ids are strings,
    because a JSON-RPC client has no UUID type.

    Uploaded files only (``agent_media``): a row the retention sweep removed
    has no file, and only the web app's own read shows it.
    """
    part1_media, seg_media = _group_media(post, media_list)
    part1_media = agent_media(part1_media)
    seg_media = {seg_id: agent_media(items) for seg_id, items in seg_media.items()}

    def _part(n: int, seg_id, text: str, items: list) -> dict:
        """One part, in both shapes: ``media`` to read, ``media_ids`` to write.

        The read shape and the write shape have to correspond or the round trip
        the docstrings promise cannot be performed from ``get_draft`` alone:
        ``update_draft`` takes ``media_ids``, so the part carries exactly that
        list beside the rich one. Same order, same rows.
        """
        ordered = sorted(items, key=lambda x: x.position)
        return {
            "n": n,
            "id": seg_id,
            "text": text,
            "media": [_media_item(m) for m in ordered],
            "media_ids": [str(m.id) for m in ordered],
        }

    parts: list[dict] = [_part(1, None, post.content or "", part1_media)]
    for n, seg in enumerate(sorted(post.segments, key=lambda s: s.position), start=2):
        parts.append(
            _part(n, str(seg.id), seg.content or "", seg_media.get(seg.id, []))
        )

    delivered = load_delivered_connection_ids(db, [post.id]).get(post.id) or []
    schedules = (
        db.query(ScheduledPost.id, ScheduledPost.scheduled_at, ScheduledPost.status)
        .filter(ScheduledPost.post_id == post.id)
        .order_by(ScheduledPost.scheduled_at)
        .all()
    )

    return {
        "id": str(post.id),
        "status": post.status,
        "created_via": getattr(post, "created_via", None),
        "connection_id": str(post.social_connection_id) if post.social_connection_id else None,
        "handle": connection.platform_username if connection else None,
        "parts": parts,
        "community_id": post.community_id,
        "share_with_followers": post.share_with_followers,
        "event_date": _iso(post.event_date),
        "created_at": _iso(post.created_at),
        "updated_at": _iso(post.updated_at),
        "delivered_to": [str(cid) for cid in delivered],
        "schedules": [
            {"id": str(sid), "scheduled_at": _iso(at), "status": st}
            for sid, at, st in schedules
        ],
        "validation": validate_draft(db, post, connection).to_dict(),
    }
