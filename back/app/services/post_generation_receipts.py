"""What a post generation saved: one receipt a committed change of a draft.

Every service that writes a saved post calls this at its write, in its own transaction:

* a create: :func:`created`, before its commit;
* a change of an existing post: :func:`begin` under the post's lock, before anything is
  changed, and :func:`end` before the commit.

Outside a generation's run (``generation_scope``) they do nothing. Inside one,
:func:`begin` refuses, nothing changed, a post that neither the run nor its ``reply_to``
chain made (no receipt of theirs, :func:`chain_posts`; 409 ``post_not_in_generation``) and
one that is no longer a draft (409 ``post_status_changed``): the run may be minutes old and
the post scheduled, published or archived elsewhere meanwhile. A Studio session's own shadow (``session_shadow``) is
no saved post: it is neither refused nor receipted.

A receipt's ``save_key`` makes it one per change: a create's is its draft's
idempotency key (a replayed save makes neither a second draft nor a second receipt), a
change's is the post and its version — one that left the post as it was has none.
``acts`` is what the turn had done by then (``turn_credits.snapshot``), so a run that
dies after the commit is billed for that (:func:`done`).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Optional
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_generation import RECEIPT_CREATED, RECEIPT_UPDATED, PostGeneration, PostGenerationPost
from app.models.post_media import PostMedia
from app.models.post_segment import PostSegment
from app.services import generation_scope

SHADOW, DRAFT = "session_shadow", "draft"
#: ``reply_to`` chains longer than this are not walked.
CHAIN_MAX = 50


@dataclass(frozen=True)
class Change:
    """A change of one draft under way: the post as it was when it began."""

    generation_id: UUID
    post_id: UUID
    version: str


@dataclass(frozen=True)
class Done:
    """What the run had done by its last save, as ``plans.turn_price`` takes it."""

    parts: dict[str, Any] = field(default_factory=dict)
    versions: int = 0
    billed: bool = False


_POST_FIELDS = (
    Post.content, Post.event_date, Post.per_connection_settings, Post.first_comment, Post.first_comment_delay_seconds,
    Post.social_connection_id, Post.topic_tag, Post.community_id, Post.share_with_followers, Post.is_ghost,
)


def post_version(db: Session, post_id: UUID) -> str:
    """A fingerprint of the whole saved post as this transaction sees it: its text, parts, date,
    accounts and settings (``posts.guards.edit_version``'s fields) and its media, their order and alt."""
    db.flush()
    row = db.execute(select(*_POST_FIELDS).where(Post.id == post_id)).first()
    parts = db.execute(
        select(PostSegment.id, PostSegment.position, PostSegment.content, PostSegment.delay_seconds)
        .where(PostSegment.post_id == post_id).order_by(PostSegment.position, PostSegment.id)
    ).all()
    media = db.execute(
        select(PostMedia.id, PostMedia.segment_id, PostMedia.position, PostMedia.unplaced, PostMedia.alt_text)
        .where(PostMedia.post_id == post_id, PostMedia.status == "uploaded").order_by(PostMedia.position, PostMedia.id)
    ).all()
    payload = [list(row) if row else None, [list(r) for r in parts], [list(r) for r in media]]
    raw = json.dumps(payload, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:40]


def _write(db: Session, generation_id: UUID, post_id: UUID, kind: str, key: str, version: str) -> None:
    from app.services.turn_credits import snapshot

    db.execute(
        insert(PostGenerationPost)
        .values(id=uuid4(), generation_id=generation_id, post_id=post_id, kind=kind, save_key=key,
                post_version=version, acts=snapshot())
        .on_conflict_do_nothing(constraint="uq_post_generation_posts_save_key")
    )


def chain(db: Session, generation_id: Optional[UUID]) -> list[UUID]:
    """The run and those its ``reply_to`` answers, each of the same user."""
    ids: list[UUID] = []
    owner = None
    while generation_id is not None and generation_id not in ids and len(ids) < CHAIN_MAX:
        row = db.execute(
            select(PostGeneration.user_id, PostGeneration.parent_id).where(PostGeneration.id == generation_id)
        ).first()
        if row is None or (ids and row.user_id != owner):
            break
        ids.append(generation_id)
        owner, generation_id = row.user_id, row.parent_id
    return ids


def chain_posts(db: Session, generation_id: Optional[UUID]) -> set[UUID]:
    """The posts :func:`chain`'s receipts name, whatever their status now: what the run may change."""
    return set(db.execute(
        select(PostGenerationPost.post_id)
        .where(PostGenerationPost.generation_id.in_(chain(db, generation_id)), PostGenerationPost.post_id.is_not(None))
    ).scalars())


def before_create(db: Session) -> None:
    """Before a new draft is added: its run's own credit limit covers a save."""
    if generation_scope.current() is not None:
        from app.services.post_generations import require_message_room

        require_message_room(db)


def created(db: Session, post: Post, idempotency_key: Optional[UUID] = None) -> None:
    """A new draft's receipt, in its create's transaction."""
    generation_id = generation_scope.current()
    if generation_id is None or post.status != DRAFT:
        return
    db.flush()
    _write(db, generation_id, post.id, RECEIPT_CREATED, f"{generation_id}:created:{idempotency_key or post.id}",
           post_version(db, post.id))


def begin(db: Session, post_id: UUID) -> Optional[Change]:
    """The start of a change of ``post_id`` (module docstring); None when there is nothing to
    receipt. Call it under the post's lock; it takes the lock itself otherwise."""
    generation_id = generation_scope.current()
    if generation_id is None or post_id is None:
        return None
    from app.services.posts.locking import lock_post

    owner = db.execute(select(Post.user_id).where(Post.id == post_id)).scalar()
    if owner is None or not lock_post(db, owner, post_id):
        return None
    now = db.execute(select(Post.status).where(Post.id == post_id)).scalar()
    if now == SHADOW:
        return None
    from app.services.coded_http_error import POST_NOT_IN_GENERATION, POST_STATUS_CHANGED, CodedHTTPException

    if generation_scope.parse(post_id) not in chain_posts(db, generation_id):
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "This request didn't make this post, so it was left as it is.",
            code=POST_NOT_IN_GENERATION,
        )
    if now != DRAFT:
        raise CodedHTTPException(
            status.HTTP_409_CONFLICT, "This post is no longer a draft, so it was left as it is.",
            code=POST_STATUS_CHANGED, fields={"status": now},
        )
    before_create(db)
    return Change(generation_id, post_id, post_version(db, post_id))


def end(db: Session, change: Optional[Change]) -> None:
    """The change's receipt, in its transaction; none when it left the post as it was."""
    if change is None:
        return
    version = post_version(db, change.post_id)
    if version == change.version:
        return
    _write(db, change.generation_id, change.post_id, RECEIPT_UPDATED,
           f"{change.generation_id}:{change.post_id}:{version}", version)


def discard(db: Session, post_id: UUID) -> None:
    """A draft this run saved and took back before it was told (a save that failed its check):
    no receipt of it stays. The caller commits."""
    generation_id = generation_scope.current()
    if generation_id is not None:
        db.query(PostGenerationPost).filter(
            PostGenerationPost.generation_id == generation_id, PostGenerationPost.post_id == post_id,
        ).delete(synchronize_session=False)


def exists(db: Session, generation_id: UUID) -> bool:
    return db.execute(
        select(PostGenerationPost.id).where(PostGenerationPost.generation_id == generation_id).limit(1)
    ).first() is not None


def saved_any(generation_id: Any) -> bool:
    """:func:`exists` in a session of its own (the runner's merge, off the loop)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return exists(db, generation_scope.parse(generation_id))
    finally:
        db.close()


def made(generation_id: Any) -> dict[str, str]:
    """:func:`posts` as ``{post id: kind}``, in a session of its own (the runner's merge, off the loop)."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return {str(p["post_id"]): p["kind"] for p in posts(db, generation_scope.parse(generation_id))}
    finally:
        db.close()


def done(db: Session, generation_id: UUID) -> Done:
    """What the run had done by its last save (``acts``), no more posts than it created: a
    batch of three whose first was saved before the worker died is billed for that one, by its own model."""
    from app.services.turn_credits import SUB, acted, parts_of

    rows = db.execute(
        select(PostGenerationPost.kind, PostGenerationPost.acts, Post.model)
        .outerjoin(Post, Post.id == PostGenerationPost.post_id)
        .where(PostGenerationPost.generation_id == generation_id).order_by(PostGenerationPost.created_at)
    ).all()
    charges: dict[str, Any] = {}
    versions, chat, free_versions, sub, model = 0, False, 0, None, None  # sub: the local subscription its message ran on
    for row in rows:
        acts = row.acts or {}
        charges.update(acts.get("charges") or {})
        versions = max(versions, int(acts.get("versions") or 0))
        free_versions = max(free_versions, int(acts.get("free_versions") or 0))
        # Each receipt holds the meter as it stood: the last one's, the message paid once an API edit reserved it.
        chat, sub = chat or bool(acts.get("chat")), acts.get(SUB)
        model = acts.get("model") or model
    parts = parts_of(charges, free_versions=free_versions, chat_sub=sub, model=model)
    written = int(parts.get("posts") or 0)
    saved = [row for row in rows if row.kind == RECEIPT_CREATED]
    created_posts = len(saved)
    if written > created_posts:
        parts["posts"] = created_posts
        versions = versions * created_posts // written
        writers = parts.pop("post_models", None) or []
        # One writer for all is theirs; of several (an act may name none), each saved post names its own.
        one = len(writers) == written and len(set(writers)) == 1
        writers = writers[:created_posts] if one else [row.model for row in saved if row.model]
        if writers and created_posts:
            parts["post_models"] = writers
        if not created_posts:
            del parts["posts"]
    # Every version, as a merged turn bills them: the row prices those not written on a subscription.
    return Done(parts, versions + free_versions,
                bool(rows and (acted(parts) or versions or chat or not formatted_only(db, generation_id))))


def formatted_only(db: Session, generation_id: UUID) -> bool:
    """Whether the run paid for its saves by the format price (``assistant_requests``)."""
    from app.models.assistant_request import AssistantRequest

    return db.query(AssistantRequest.id).filter(
        AssistantRequest.generation_id == generation_id, AssistantRequest.kind == "post_assistant",
        AssistantRequest.status.in_(("pending", "success")),
    ).first() is not None


def posts(db: Session, generation_id: UUID) -> list[dict[str, Any]]:
    """``post_generations.drafts_of``."""
    out: dict[UUID, dict[str, Any]] = {}
    for row in db.execute(
        select(PostGenerationPost.post_id, PostGenerationPost.kind)
        .where(PostGenerationPost.generation_id == generation_id, PostGenerationPost.post_id.is_not(None))
        .order_by(PostGenerationPost.created_at, PostGenerationPost.id)
    ).all():
        kept = out.setdefault(row.post_id, {"post_id": row.post_id, "kind": row.kind})
        if row.kind == RECEIPT_CREATED:
            kept["kind"] = RECEIPT_CREATED
    return list(out.values())


__all__ = [
    "Change", "Done", "before_create", "begin", "chain", "chain_posts", "created", "discard", "done", "end", "exists", "formatted_only",
    "made", "post_version", "posts", "saved_any",
]
