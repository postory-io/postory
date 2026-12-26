"""One post written out again: what makes up a post, in one place.

The web's and an agent's Duplicate (``duplicate.py``) and a repeating series'
copies (``repeat.py``) both build theirs here, so a field a post gains is copied
by both or by neither (``tests/unit/services/posts/test_copy_post.py`` fails for a
column it does not know). Media is the caller's: the two differ on what a file that
does not copy means.
"""

import copy as _copy
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_segment import PostSegment
from app.services.post_labels import copy_labels

from .ownership import load_connection
from .parts import apply_thread_parts


def copy_post(db: Session, src: Post, *, with_plug: bool = True, **own: Any) -> tuple[Post, dict[UUID, UUID]]:
    """``src``'s content as a fresh draft of the same user, with its labels
    (flushed, never committed), and its parts 2..N as ``{source id: copy id}``.

    ``own``: the copy's own columns (provenance, dates, series). ``with_plug``
    False: no Auto-plug — the app that set it may no longer publish. The reply
    target is never copied: a reply answers one post once, so a copy carrying it
    would be refused at publish time (``publish/reply_target.py``); the copy of a
    reply is its words as a top-level draft."""
    from app.schemas.post import PartInput

    # The source's account only if it still belongs to the user.
    connection = load_connection(db, src.user_id, src.social_connection_id)
    segments = sorted(src.segments, key=lambda s: s.position)
    post = Post(
        id=uuid4(),
        user_id=src.user_id,
        content=src.content or "",
        status="draft",
        model=src.model,
        social_connection_id=connection.id if connection else None,
        main_account_gone=src.main_account_gone,
        topic_tag=src.topic_tag,
        community_id=src.community_id,
        share_with_followers=src.share_with_followers,
        is_ghost=bool(src.is_ghost),
        per_connection_settings=_copy.deepcopy(src.per_connection_settings or {}),
        first_comment=src.first_comment,
        first_comment_delay_seconds=src.first_comment_delay_seconds,
        plug_min_likes=src.plug_min_likes if with_plug else None,
        plug_window_minutes=src.plug_window_minutes if with_plug else None,
        plug_reply=src.plug_reply if with_plug else None,
        plug_repost=bool(src.plug_repost) if with_plug else False,
        # The plug's owner rides with the plug: an app's plug stays that app's.
        plug_mcp_grant_id=src.plug_mcp_grant_id if with_plug else None,
        **own,
    )
    db.add(post)
    parts = [PartInput(content=src.content or "")] + [PartInput(content=s.content or "") for s in segments]
    apply_thread_parts(db, post, parts, src.user_id)
    db.flush()
    copies = db.query(PostSegment).filter(PostSegment.post_id == post.id).order_by(PostSegment.position).all()
    for segment, copied in zip(segments, copies):
        copied.delay_seconds = segment.delay_seconds
    # Its labels too: a copy is filed where its source is.
    copy_labels(db, src.id, post.id)
    return post, {segment.id: copied.id for segment, copied in zip(segments, copies)}
