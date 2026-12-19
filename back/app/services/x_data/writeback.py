"""What Postory publishes, written straight into the archive — insert only.

A post that went out through Postory is the user's own post, so it belongs in
``x_imported_*`` the moment it is live rather than whenever the next import
happens to reach it. Without this the agent surfaces (MCP, the Data page, the
voice corpus) could not see what the agent itself had just published.

Three rules, and they are the whole of:

* **The write-back path is INSERT-ONLY.** Every statement it sends is
  ``ON CONFLICT DO NOTHING`` (``ingest._insert_batch(source="writeback")``), so a
  repeated write-back, a repair run, or a write-back that lands after the
  provider has already upgraded the row can never overwrite authoritative
  metrics, vectors or media with placeholders — and can never flip
  ``provisional`` in either direction. Only provider ingestion clears the flag.
* **The row it writes is honestly provisional.** Metrics are zeros, the vectors
  are NULL until the back-fill runs, and the media links are our R2 public URLs
  rather than X's CDN ones. ``provisional = True`` says so to every reader.
* **It never raises.** Same contract as ``charge_publish_credit``: the post is
  already live on the platform, and the one outcome worse than a missing archive
  row is a publish reported as failed because bookkeeping failed.

A PARTIAL thread is left alone (``len(tweet_ids) != len(parts)``): half a
thread's rows would still read as a complete one, and the next import writes the
whole thing correctly.

What a published post ANSWERS — the reply target and the ``replies`` row a
published reply becomes — lives in ``writeback_reply.py``; this module keeps the
two-branch choice between the ``posts`` and ``replies`` streams.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional, Sequence
from uuid import UUID

from sqlalchemy.orm import Session

from app.services.post_plan import REPLY_ROOT, plan_from_snapshot

from . import ingest, writeback_reply
from .classify import content_fields, reply_fields

logger = logging.getLogger(__name__)

#: Media rows a publish actually used. ``uploaded`` is the connector's own
#: filter (``x_connector_publish``), so the archive row lists exactly the files
#: that went to X.
_MEDIA_STATUS = "uploaded"


def record_published_post(
    db: Session,
    connection,
    *,
    post_id,
    parts: Sequence[tuple[str, Optional[Sequence]]],
    tweet_ids: Sequence[str],
    permalink: Optional[str] = None,
    published_at: Optional[datetime] = None,
) -> int:
    """Archive a thread Postory just published. Returns rows INSERTED.

    ``parts`` is the delivery's ordered ``(text, media_ids)`` plan — exactly what
    the publish loop sent, with ``media_ids`` None meaning "all of the post's
    media" (the connector's single-post behaviour). ``tweet_ids`` is the platform
    id of each part, in the same order.

    Part 1 lands in ``posts``; parts 2..N land in ``replies`` as self-thread
    continuations of the previous part, which is the shape the importer already
    stores a user's own thread in — so the next import upgrades these rows in
    place instead of creating a second shape beside them.

    UNLESS the post answers a received reply (``posts.reply_to_*``): part 1 is
    then a reply itself and lands in ``replies`` under the tweet it answers, so
    that the received reply reads as ANSWERED without a paid re-import
    (``received_read._answered_in_archive``). Nothing lands in ``posts``.

    Never raises (see the module docstring). A failure is logged, the session is
    rolled back, and 0 is returned.
    """
    try:
        written = _record(
            db,
            connection,
            post_id=post_id,
            parts=parts,
            tweet_ids=tweet_ids,
            permalink=permalink,
            published_at=published_at,
        )
    except Exception:
        logger.error(
            "x_data: archive write-back failed for post %s on connection %s",
            post_id,
            getattr(connection, "id", None),
            exc_info=True,
        )
        try:
            db.rollback()
        except Exception:
            logger.error("x_data: rollback after a failed write-back failed", exc_info=True)
        return 0
    return written


def record_single_publish(
    db: Session,
    *,
    user_id,
    connection_id,
    post_id,
    text: str,
    result: Optional[dict],
) -> int:
    """Archive one single-part tweet from a publish result. The route's entry.

    ``POST /connectors/x/publish`` calls the connector directly and gets back
    ``{tweet_id, permalink}``, so the whole delivery is one part with no media
    ids of its own — ``media_ids=None`` means "the post's own media", which is
    exactly what ``publish_to_x`` uploaded. The connection is looked up here,
    scoped to the caller and to X, so the route keeps one line.

    Never raises: the tweet is already live.
    """
    try:
        tweet_id = (result or {}).get("tweet_id")
        if not tweet_id:
            return 0
        from app.models.social_connection import SocialConnection

        connection = (
            db.query(SocialConnection)
            .filter(
                SocialConnection.id == connection_id,
                SocialConnection.user_id == user_id,
                SocialConnection.platform == "x",
            )
            .first()
        )
    except Exception:
        logger.error(
            "x_data: could not resolve the connection for a single-publish "
            "write-back (connection %s)",
            connection_id,
            exc_info=True,
        )
        return 0
    if connection is None:
        return 0
    return record_published_post(
        db,
        connection,
        post_id=post_id,
        parts=[(text, None)],
        tweet_ids=[str(tweet_id)],
        permalink=(result or {}).get("permalink"),
        published_at=datetime.now(timezone.utc),
    )


def record_from_task(db: Session, publish_task) -> int:
    """Re-run the write-back from a ``PublishTask`` row. The repair path.

    Reads the row's own record of what went out — its ``resolved_parts``
    snapshot and ``platform_post_ids`` — so a delivery whose write-back never
    ran (a worker that died between the platform call and the bookkeeping, a
    row the reaper finalised) gets its archive rows without a provider call.

    Insert-only, so running it any number of times against a row the provider
    has already upgraded changes nothing.
    """
    try:
        if publish_task is None:
            return 0
        snapshot = list(publish_task.resolved_parts or [])
        tweet_ids = [str(value) for value in (publish_task.platform_post_ids or [])]
        if not snapshot or not tweet_ids:
            return 0
        # With each part's reply target, so a first comment keeps part 1 as
        # its parent (`_record`).
        parts = plan_from_snapshot(
            {**item, "text": item.get("text") or "", "media_ids": [str(v) for v in item.get("media_ids") or []]}
            for item in snapshot
        )
        connection = _connection_for(db, publish_task.social_connection_id)
    except Exception:
        logger.error(
            "x_data: could not read the write-back snapshot off publish task %s",
            getattr(publish_task, "id", None),
            exc_info=True,
        )
        return 0
    return record_published_post(
        db,
        connection,
        post_id=publish_task.post_id,
        parts=parts,
        tweet_ids=tweet_ids,
        permalink=publish_task.platform_post_url,
        published_at=publish_task.completed_at,
    )


# --------------------------------------------------------------------------- #
# The write itself
# --------------------------------------------------------------------------- #
def _record(
    db: Session,
    connection,
    *,
    post_id,
    parts: Sequence[tuple[str, Optional[Sequence]]],
    tweet_ids: Sequence[str],
    permalink: Optional[str],
    published_at: Optional[datetime],
) -> int:
    platform = getattr(connection, "platform", None)
    from app.services.networks.registry import supports

    if connection is None or not supports(platform, "archive"):
        return 0
    plan = list(parts or [])
    ids = [str(value or "") for value in (tweet_ids or [])]
    if platform != "x":
        # Off X only an answer to a received reply is written here: the mark
        # (or the reply reads unanswered) and the answer itself, since a refresh
        # never walks the user's own replies — "Your answer" shows its text.
        when = published_at or datetime.now(timezone.utc)
        answer_id = ids[0] if ids else ""
        answer = (
            _item(answer_id, plan[0][0], when=when, permalink=permalink, media=_media_fields([]))
            if plan and answer_id else None
        )
        return writeback_reply.mark_received_answered(
            db, connection, post_id=post_id, answer_id=answer_id, at=when, answer=answer,
        )
    # A partial thread is left to the next import — see the module docstring.
    if not plan or len(ids) != len(plan) or not all(ids):
        return 0
    handle = getattr(connection, "platform_username", None)
    when = published_at or datetime.now(timezone.utc)
    media = _media_for_parts(db, connection, post_id=post_id, parts=plan)

    written = 0
    first_item = _item(
        ids[0],
        plan[0][0],
        when=when,
        permalink=permalink or _permalink(ids[0], handle),
        media=media[0],
    )
    reply_rows = []
    # Part 1 goes to ONE of the two streams: `replies` when the post answers a
    # received reply (`writeback_reply`), `posts` otherwise. Which tweet it
    # answers and what that row looks like live there; the choice lives here.
    answer_row = writeback_reply.answer_reply_row(
        db,
        connection,
        post_id=post_id,
        item=first_item,
        tweet_id=ids[0],
        handle=handle,
    )
    if answer_row is None:
        written += ingest._insert_batch(
            db,
            connection,
            stream="posts",
            batch=[
                {
                    "platform_post_id": ids[0],
                    **content_fields(first_item),
                    "provisional": True,
                }
            ],
            run_id=None,
            rewrite=False,
            source="writeback",
            observed_at=published_at,
        ).new
    else:
        reply_rows.append(answer_row)

    for index in range(1, len(plan)):
        # The part this one answered, as the publisher sent it
        # (`post_plan.reply_target`): part 1 for a root reply (the first
        # comment), else the previous part.
        up = 0 if getattr(plan[index], "reply_to", None) == REPLY_ROOT else index - 1
        parent = _item(
            ids[up],
            plan[up][0],
            when=when,
            permalink=(permalink or _permalink(ids[0], handle)) if up == 0 else _permalink(ids[up], handle),
            media=media[up],
        )
        # The connection's own handle on the parent is what makes
        # `classify.reply_flags` read this as a self-thread continuation, and
        # `conversation_id` = part 1's id is what makes part 3 (whose parent is
        # not the conversation root) nested while part 2 and a comment on
        # part 1 are not. Same two facts the importer derives from the
        # provider payload.
        parent["author_username"] = handle
        item = _item(
            ids[index],
            plan[index][0],
            when=when,
            permalink=_permalink(ids[index], handle),
            media=media[index],
        )
        item["parent"] = parent
        item["conversation_id"] = ids[0]
        reply_rows.append(
            {
                "platform_post_id": ids[index],
                **reply_fields(item, handle),
                "provisional": True,
            }
        )
    if reply_rows:
        written += ingest._insert_batch(
            db,
            connection,
            stream="replies",
            batch=reply_rows,
            run_id=None,
            rewrite=False,
            source="writeback",
            observed_at=published_at,
        ).new
    return written


def _item(
    tweet_id: str,
    text: str,
    *,
    when: datetime,
    permalink: Optional[str],
    media: dict,
) -> dict:
    """One part, shaped like the tweet parser's dicts.

    Zero metrics on purpose: nothing has read this post yet, and a placeholder
    that guessed would be indistinguishable from a real zero. ``provisional``
    on the row is what tells a reader the difference.
    """
    return {
        "id": tweet_id,
        "text": text,
        "timestamp": when,
        "likes": 0,
        "reposts": 0,
        "replies": 0,
        "quotes": 0,
        "views": 0,
        "is_repost": False,
        "is_quote_post": False,
        "permalink": permalink,
        **media,
    }


def _permalink(tweet_id: str, handle: Optional[str]) -> str:
    """The part's own URL. The publish result only carries part 1's."""
    if handle:
        return f"https://x.com/{handle}/status/{tweet_id}"
    return f"https://x.com/i/web/status/{tweet_id}"


# --------------------------------------------------------------------------- #
# Media
# --------------------------------------------------------------------------- #
def _media_for_parts(
    db: Session, connection, *, post_id, parts: Sequence[tuple[str, Optional[Sequence]]]
) -> list[dict]:
    """``{media_type, media_urls, video_urls}`` per part, from ``post_media``.

    The URLs are OUR R2 ``public_url``s, read off the rows the publish used —
    never fetched, and never X's CDN links, which only a provider import can
    supply. They die with the 30-day media retention unless the account is
    re-imported; ``provisional`` says as much on the row.

    ``media_ids is None`` on a part means the connector loaded the post's whole
    media set by ``post_id`` (single-post behaviour), so this mirrors that query
    rather than guessing.
    """
    from app.models.post_media import PostMedia

    out: list[dict] = []
    post_media: Optional[list] = None
    for _text, media_ids in parts:
        rows: list = []
        if media_ids is None:
            if post_id is not None:
                if post_media is None:
                    post_media = (
                        db.query(PostMedia)
                        .filter(
                            PostMedia.post_id == post_id,
                            PostMedia.user_id == connection.user_id,
                            PostMedia.status == _MEDIA_STATUS,
                            PostMedia.unplaced.is_(False),
                        )
                        .order_by(PostMedia.position)
                        .all()
                    )
                rows = list(post_media)
        elif media_ids:
            wanted = [UUID(str(value)) for value in media_ids]
            found = (
                db.query(PostMedia)
                .filter(
                    PostMedia.id.in_(wanted),
                    PostMedia.user_id == connection.user_id,
                    PostMedia.status == _MEDIA_STATUS,
                )
                .all()
            )
            by_id = {row.id: row for row in found}
            rows = [by_id[value] for value in wanted if value in by_id]
        out.append(_media_fields(rows))
    return out


def _media_fields(rows: list) -> dict:
    """The archive's three media columns for one part's attachments.

    ``media_type`` follows the tweet parser's own ladder
    (``x_connector_tweet_parser``): a video wins, then several images is a
    carousel, then one image, else TEXT. ``video_urls`` stays separate from
    ``media_urls`` because every consumer renders the latter in an ``<img>``.
    """
    images = [row.public_url for row in rows if row.media_type != "video" and row.public_url]
    videos = [row.public_url for row in rows if row.media_type == "video" and row.public_url]
    if videos:
        media_type = "VIDEO"
    elif len(images) > 1:
        media_type = "CAROUSEL"
    elif images:
        media_type = "IMAGE"
    else:
        media_type = "TEXT"
    return {
        "media_type": media_type,
        "media_urls": images,
        "video_urls": videos,
    }


# --------------------------------------------------------------------------- #
# Vectors
# --------------------------------------------------------------------------- #
def _connection_for(db: Session, connection_id):
    if connection_id is None:
        return None
    from app.models.social_connection import SocialConnection

    return (
        db.query(SocialConnection)
        .filter(SocialConnection.id == connection_id)
        .one_or_none()
    )
