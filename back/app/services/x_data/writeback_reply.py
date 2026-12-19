"""What a published post ANSWERS — the reply half of the archive write-back.

``writeback.py`` decides *that* a published delivery is archived; this module
answers the one question that makes a published REPLY different from a post:
which tweet does it answer, and what does its ``replies`` row look like.

A published reply is not a post. It belongs in the ``replies`` stream with
``parent_post_id`` = the tweet it answers, because that is exactly what
``received_read._answered_in_archive`` reads to mark the received reply ANSWERED
— with no paid re-import. Filing it under ``posts`` would leave the user's own
answer invisible to the feature that asks "what still needs a reply?".

Nothing here raises on its own behalf beyond what the DB session raises: the
caller (``writeback._record``) is inside the never-raise contract described in
``writeback``'s module docstring, and this module is only ever reached from
there.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from .classify import reply_fields


def answer_reply_row(
    db: Session,
    connection,
    *,
    post_id,
    item: dict,
    tweet_id: str,
    handle: Optional[str],
) -> Optional[dict]:
    """The ``replies`` row for part 1 when the post answers a received reply.

    ``None`` when the post answers nothing — the ordinary case, and the caller's
    signal to file part 1 in ``posts`` instead.

    ``item`` is part 1 shaped by ``writeback._item``; it is mutated in place with
    the parent (and the conversation, when we know it) before being turned into a
    row, the same way a thread continuation is shaped in ``writeback._record``.

    The parent carries the TARGET's author handle, never ours, so
    ``classify.reply_flags`` reads ``is_self_thread=False``: this is how we
    answer other people, not thread part 2.
    """
    target = _reply_target(db, connection, post_id)
    if target is None:
        return None
    item["parent"] = target["parent"]
    if target["conversation_id"]:
        item["conversation_id"] = target["conversation_id"]
    return {
        "platform_post_id": tweet_id,
        **reply_fields(item, handle),
        "provisional": True,
    }


def mark_received_answered(
    db: Session, connection, *, post_id, answer_id: str, at, answer: Optional[dict] = None,
) -> int:
    """Off X: stamp the answered reply with the answer just sent, and keep its text.

    X files the answer itself (``answer_reply_row``), which is what marks the
    reply answered there. Off X no refresh walks the user's own replies (and
    Instagram and Facebook have no such timeline), so the mark is written
    directly — the same two columns the walk sets (``received_store.mark_answered``)
    — and the reply stops reading unanswered now. ``answer`` (part 1 shaped by
    ``writeback._item``) is filed as the provisional ``replies`` row X gets, so
    ``received_read.answers_for`` shows the text that was sent; insert-only, so
    a later import of the same reply keeps its own row. Returns rows marked
    (0 for an ordinary post).
    """
    if post_id is None or not answer_id:
        return 0
    from app.models.post import Post
    from app.models.x_received_reply import XReceivedReply

    target = db.query(Post.reply_to_platform_post_id).filter(Post.id == post_id).scalar()
    if not target:
        return 0
    marked = (
        db.query(XReceivedReply)
        .filter(
            XReceivedReply.social_connection_id == connection.id,
            XReceivedReply.platform_post_id == str(target),
            XReceivedReply.answered_reply_id.is_(None),
        )
        .update(
            {"answered_reply_id": str(answer_id)[:100], "answered_at": at},
            synchronize_session=False,
        )
    )
    db.commit()
    if answer is not None:
        row = answer_reply_row(
            db, connection, post_id=post_id, item=answer, tweet_id=str(answer_id),
            handle=getattr(connection, "platform_username", None),
        )
        if row is not None:
            from . import ingest

            ingest._insert_batch(
                db, connection, stream="replies", batch=[row], run_id=None,
                rewrite=False, source="writeback", observed_at=at,
            )
    return int(marked or 0)


def mark_received_gone(db: Session, connection, reply_id: str) -> int:
    """Threads and Bluesky: the received reply an answer was going to is gone.

    The platform said the record no longer exists when the answer was sent
    (Bluesky ``getRecord`` ``RecordNotFound``, ``bluesky/reply_parent``). Off X
    a walk never prunes a reply it did not reach, so the row is stamped
    ``unavailable_at`` here — the column X's tombstones set
    (``received_store.mark_unavailable``) — and the unanswered lists stop
    offering it. A later walk that sees it again clears the stamp. Returns
    rows marked (0 when the target is no received reply).
    """
    from datetime import datetime, timezone

    from app.models.x_received_reply import XReceivedReply

    marked = (
        db.query(XReceivedReply)
        .filter(
            XReceivedReply.social_connection_id == connection.id,
            XReceivedReply.platform_post_id == str(reply_id),
            XReceivedReply.unavailable_at.is_(None),
        )
        .update({"unavailable_at": datetime.now(timezone.utc)}, synchronize_session=False)
    )
    db.commit()
    return int(marked or 0)


def _reply_target(db: Session, connection, post_id) -> Optional[dict]:
    """What this post ANSWERS, shaped like a parsed tweet's ``parent``.

    ``None`` for an ordinary post, which is nearly all of them — one indexed
    lookup by primary key.

    The handle and the text come off the post's own snapshot columns,
    so a reply still files correctly after the received row has
    been re-imported or aged out. When that row IS still there it adds the two
    facts the snapshot does not carry — the conversation and the tweet the
    target itself answered — which is what makes ``classify.reply_flags`` mark
    this row nested, exactly as a provider import of the same tweet would.
    """
    if post_id is None:
        return None
    from app.models.post import Post

    row = (
        db.query(
            Post.reply_to_platform_post_id,
            Post.reply_to_author_username,
            Post.reply_to_text,
        )
        .filter(Post.id == post_id)
        .first()
    )
    if row is None or not row[0]:
        return None
    parent = {"id": str(row[0]), "author_username": row[1], "text": row[2]}
    conversation_id = None
    from app.models.x_received_reply import XReceivedReply

    received = (
        db.query(
            XReceivedReply.parent_post_id,
            XReceivedReply.conversation_id,
            XReceivedReply.posted_at,
        )
        .filter(
            XReceivedReply.social_connection_id == connection.id,
            XReceivedReply.platform_post_id == str(row[0]),
        )
        .first()
    )
    if received is not None:
        parent["in_reply_to_id"] = received[0]
        parent["timestamp"] = received[2]
        conversation_id = received[1]
    return {"parent": parent, "conversation_id": conversation_id}
