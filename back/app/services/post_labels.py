"""Post labels: the user's labels, and which posts carry them.

One owner for every label write — the web routes (``api/routes/post_labels.py``)
and the MCP draft tools (``labels`` on ``create_draft`` / ``update_draft``) —
and for the two reads every list needs: a post's labels (``labels_for_row``,
primed once per page by ``prime_labels``) and the filter clause
(``carries_label``) the posts list and ``list_scheduled`` apply.

A refusal is a ``CodedHTTPException``: its ``code`` is what the web and an AI
app branch on, never the sentence.
"""

from __future__ import annotations

from typing import Iterable, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.exc import UnmappedInstanceError

from app.models.post import Post
from app.models.post_label import (
    DEFAULT_LABEL_COLOR,
    LABEL_COLORS,
    MAX_LABEL_NAME_CHARS,
    MAX_LABELS_PER_POST,
    MAX_LABELS_PER_USER,
    PostLabel,
    PostLabelLink,
)
from app.services.coded_http_error import CodedHTTPException

#: The name is blank or longer than ``MAX_LABEL_NAME_CHARS``; fields: ``max``.
LABEL_NAME_INVALID = "label_name_invalid"
#: Another of the user's labels has this name (case-insensitive); fields:
#: ``label_id`` (that label's, when known).
LABEL_NAME_TAKEN = "label_name_taken"
#: The colour is not a palette token (``LABEL_COLORS``).
LABEL_COLOR_INVALID = "label_color_invalid"
#: The user has ``MAX_LABELS_PER_USER`` labels; fields: ``limit``.
LABEL_LIMIT_REACHED = "label_limit_reached"
#: The post would carry more than ``MAX_LABELS_PER_POST``; fields: ``limit``.
POST_LABEL_LIMIT_REACHED = "post_label_limit_reached"

_CACHE_KEY = "_post_labels_by_post"


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #
def clean_name(raw: Optional[str]) -> str:
    name = (raw or "").strip()
    if not name or len(name) > MAX_LABEL_NAME_CHARS:
        raise CodedHTTPException(
            422,
            "A label name is 1 to 40 characters.",
            code=LABEL_NAME_INVALID,
            fields={"max": MAX_LABEL_NAME_CHARS},
        )
    return name


def _check_color(color: str) -> str:
    if color not in LABEL_COLORS:
        raise CodedHTTPException(422, "Unknown label colour.", code=LABEL_COLOR_INVALID)
    return color


def _refuse_taken(other: Optional[PostLabel] = None) -> None:
    raise CodedHTTPException(
        409,
        "You already have a label with this name.",
        code=LABEL_NAME_TAKEN,
        fields={"label_id": str(other.id)} if other is not None else None,
    )


def _refuse_user_limit() -> None:
    raise CodedHTTPException(
        409,
        "You have the most labels allowed. Delete one to add another.",
        code=LABEL_LIMIT_REACHED,
        fields={"limit": MAX_LABELS_PER_USER},
    )


def _refuse_post_limit() -> None:
    raise CodedHTTPException(
        409,
        "A post can carry at most 10 labels.",
        code=POST_LABEL_LIMIT_REACHED,
        fields={"limit": MAX_LABELS_PER_POST},
    )


def _forget(db: Session) -> None:
    db.info.pop(_CACHE_KEY, None)


# --------------------------------------------------------------------------- #
# Labels
# --------------------------------------------------------------------------- #
def list_labels(db: Session, user_id) -> list[PostLabel]:
    return (
        db.query(PostLabel)
        .filter(PostLabel.user_id == user_id)
        .order_by(func.lower(PostLabel.name), PostLabel.id)
        .all()
    )


def get_label(db: Session, user_id, label_id: UUID) -> PostLabel:
    """The user's label, or 404 — another user's label is not found, never forbidden."""
    label = (
        db.query(PostLabel)
        .filter(PostLabel.id == label_id, PostLabel.user_id == user_id)
        .one_or_none()
    )
    if label is None:
        raise HTTPException(status_code=404, detail="Label not found")
    return label


def find_by_name(db: Session, user_id, name: str) -> Optional[PostLabel]:
    return (
        db.query(PostLabel)
        .filter(PostLabel.user_id == user_id, func.lower(PostLabel.name) == name.strip().lower())
        .one_or_none()
    )


def _insert(db: Session, user_id, name: str, color: str) -> PostLabel:
    label = PostLabel(user_id=user_id, name=name, color=color)
    try:
        with db.begin_nested():
            db.add(label)
            db.flush()
    except IntegrityError:  # the same name, made at the same moment
        _refuse_taken()
    return label


def create_label(db: Session, user_id, name: str, color: Optional[str] = None) -> PostLabel:
    name = clean_name(name)
    color = _check_color(color or DEFAULT_LABEL_COLOR)
    if (other := find_by_name(db, user_id, name)) is not None:
        _refuse_taken(other)
    if db.query(PostLabel.id).filter(PostLabel.user_id == user_id).count() >= MAX_LABELS_PER_USER:
        _refuse_user_limit()
    label = _insert(db, user_id, name, color)
    db.commit()
    return label


def update_label(
    db: Session, user_id, label_id: UUID, *, name: Optional[str] = None, color: Optional[str] = None
) -> PostLabel:
    label = get_label(db, user_id, label_id)
    if name is not None:
        name = clean_name(name)
        other = find_by_name(db, user_id, name)
        if other is not None and other.id != label.id:
            _refuse_taken(other)
        label.name = name
    if color is not None:
        label.color = _check_color(color)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        _refuse_taken()
    db.commit()
    _forget(db)
    return label


def delete_label(db: Session, user_id, label_id: UUID) -> None:
    """Delete the label; its links go with it (``ON DELETE CASCADE``), posts stay."""
    label = get_label(db, user_id, label_id)
    db.delete(label)
    db.commit()
    _forget(db)


# --------------------------------------------------------------------------- #
# A post's labels
# --------------------------------------------------------------------------- #
def owned_post(db: Session, user_id, post_id: UUID) -> Post:
    post = (
        db.query(Post)
        .filter(Post.id == post_id, Post.user_id == user_id, Post.status != "session_shadow")
        .one_or_none()
    )
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found")
    return post


def labels_of(db: Session, post_ids: Iterable) -> dict:
    """``{post_id: [PostLabel, …]}`` by name, every id present — one query."""
    ids = list(dict.fromkeys(post_ids))
    out: dict = {pid: [] for pid in ids}
    if not ids:
        return out
    rows = (
        db.query(PostLabelLink.post_id, PostLabel)
        .join(PostLabel, PostLabel.id == PostLabelLink.label_id)
        .filter(PostLabelLink.post_id.in_(ids))
        .order_by(func.lower(PostLabel.name), PostLabel.id)
        .all()
    )
    for post_id, label in rows:
        out.setdefault(post_id, []).append(label)
    return out


def prime_labels(db: Session, post_ids: Iterable) -> None:
    """Load a page's labels into the session cache ``labels_for_row`` reads."""
    db.info.setdefault(_CACHE_KEY, {}).update(labels_of(db, post_ids))


def labels_for_row(post) -> list[PostLabel]:
    """The post's labels: from the page's primed cache, else one query; ``[]``
    for a stand-in with no session (the serializer's unit tests)."""
    try:
        db = object_session(post)
    except UnmappedInstanceError:
        return []
    if db is None or getattr(post, "id", None) is None:
        return []
    cache = db.info.setdefault(_CACHE_KEY, {})
    if post.id not in cache:
        cache.update(labels_of(db, [post.id]))
    return cache[post.id]


def _replace_links(db: Session, post_id, label_ids: list) -> None:
    db.query(PostLabelLink).filter(
        PostLabelLink.post_id == post_id, PostLabelLink.label_id.notin_(label_ids)
    ).delete(synchronize_session=False)
    if label_ids:
        db.execute(
            insert(PostLabelLink)
            .values([{"post_id": post_id, "label_id": lid} for lid in label_ids])
            .on_conflict_do_nothing()
        )


def attach(db: Session, user_id, post_id: UUID, label_id: UUID) -> list[PostLabel]:
    post = owned_post(db, user_id, post_id)
    label = get_label(db, user_id, label_id)
    current = [lab.id for lab in labels_of(db, [post.id])[post.id]]
    if label.id not in current:
        if len(current) >= MAX_LABELS_PER_POST:
            _refuse_post_limit()
        _replace_links(db, post.id, current + [label.id])
        db.commit()
    _forget(db)
    return labels_of(db, [post.id])[post.id]


def detach(db: Session, user_id, post_id: UUID, label_id: UUID) -> list[PostLabel]:
    post = owned_post(db, user_id, post_id)
    get_label(db, user_id, label_id)
    db.query(PostLabelLink).filter(
        PostLabelLink.post_id == post.id, PostLabelLink.label_id == label_id
    ).delete(synchronize_session=False)
    db.commit()
    _forget(db)
    return labels_of(db, [post.id])[post.id]


def copy_labels(db: Session, source_post_id, post_id) -> None:
    """Give a copy of a post (a duplicate) the source's labels. No commit: the
    caller's transaction holds it. The source's labels are the same user's, and
    within the per-post cap, so no check repeats here."""
    ids = [lab.id for lab in labels_of(db, [source_post_id])[source_post_id]]
    if ids:
        _replace_links(db, post_id, ids)
    _forget(db)


def set_labels(db: Session, user_id, post_id: UUID, label_ids: list[UUID]) -> list[PostLabel]:
    """Replace the post's labels with these (each the user's own, else 404)."""
    post = owned_post(db, user_id, post_id)
    ids = list(dict.fromkeys(label_ids))
    if len(ids) > MAX_LABELS_PER_POST:
        _refuse_post_limit()
    for lid in ids:
        get_label(db, user_id, lid)
    _replace_links(db, post.id, ids)
    db.commit()
    _forget(db)
    return labels_of(db, [post.id])[post.id]


# --------------------------------------------------------------------------- #
# By name (the MCP draft tools)
# --------------------------------------------------------------------------- #
def check_names(db: Session, user_id, names: list[str]) -> list[str]:
    """The cleaned, de-duplicated names (case-insensitive, first spelling wins),
    refused before anything is written: a bad name, more than
    ``MAX_LABELS_PER_POST``, or more new labels than the user has room for."""
    cleaned: dict[str, str] = {}
    for raw in names:
        name = clean_name(raw)
        cleaned.setdefault(name.lower(), name)
    if len(cleaned) > MAX_LABELS_PER_POST:
        _refuse_post_limit()
    if cleaned:
        existing = {
            n for (n,) in db.query(func.lower(PostLabel.name)).filter(PostLabel.user_id == user_id)
        }
        new = [k for k in cleaned if k not in existing]
        if new and len(existing) + len(new) > MAX_LABELS_PER_USER:
            _refuse_user_limit()
    return list(cleaned.values())


def set_labels_by_name(
    db: Session, user_id, post, names: list[str], *, commit: bool = True
) -> list[PostLabel]:
    """Replace the post's labels with these names; a name the user has no label
    for becomes one in ``DEFAULT_LABEL_COLOR``. Commits, unless ``commit=False``
    (a draft made from a Set: the post and its labels are one commit)."""
    labels = []
    for name in check_names(db, user_id, names):
        label = find_by_name(db, user_id, name) or _insert(db, user_id, name, DEFAULT_LABEL_COLOR)
        labels.append(label)
    _replace_links(db, post.id, [lab.id for lab in labels])
    if commit:
        db.commit()
    else:
        db.flush()
    _forget(db)
    return labels_of(db, [post.id])[post.id]


def label_id_for_name(db: Session, user_id, name: str) -> Optional[UUID]:
    label = find_by_name(db, user_id, name)
    return label.id if label is not None else None


# --------------------------------------------------------------------------- #
# Filter
# --------------------------------------------------------------------------- #
def carries_label(post_id_column, label_id: UUID):
    """``post_id_column``'s post carries this label (``Post.id`` for the posts
    list, ``ScheduledPost.post_id`` for the delivery list)."""
    return (
        select(PostLabelLink.post_id)
        .where(PostLabelLink.post_id == post_id_column, PostLabelLink.label_id == label_id)
        .exists()
    )

