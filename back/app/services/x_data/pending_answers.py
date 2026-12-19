"""The answer a received reply is still WAITING on — a draft or a queued reply.

A reply the user (or an AI app, through ``answer_replies``) wrote to someone's
reply is a ``Post`` carrying ``reply_to_platform_post_id``. It is not content to
plan, so the web's Drafts tabs and calendar leave it out
(``services.posts.not_a_reply``) and it is shown HERE instead, under the
received reply it answers, until it goes out. Once it is published the archive
row takes over (``received_read.answers_for`` → ``my_answer``, with its chip
from ``provenance.py``), and this module stops seeing it: only ``draft`` and
``scheduled`` posts are pending.

Same rule as ``provenance.py``: a **read-time join on the platform id**, no
column on the archive and nothing to backfill (settled 2026-09-20). Scoped by
``user_id`` — the connection's owner — for the reason that module gives.

A **draft** under a reply the archive already shows as answered is not waiting
on anything — the answer went out another way (by hand on X, or a legacy
``create_draft(reply_to=…)`` leftover) — so it is dropped here, at read time,
with no change to the post. A **queued** answer still shows there: it is about
to send a second reply, and the user must see it.

One query for the posts and one for their delivery rows, whatever the page size.
"""

from __future__ import annotations

from typing import Any, Collection, Optional
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session, lazyload

from app.models.post import Post
from app.models.scheduled_post import ScheduledPost
from app.services.mcp_client_names import client_identity_for_grant, identity_fields, prime_client_names
from app.services.posts.provenance import is_agent_write

#: A post in one of these states has not reached X yet.
PENDING_POST_STATUSES = ("draft", "scheduled")

#: Delivery rows that will still send on their own.
WILL_SEND = ("pending", "reminded", "publishing")


def _iso(value) -> Optional[str]:
    return value.isoformat() if value else None


def _pick(current: Optional[Post], candidate: Post) -> Post:
    """One answer per received reply: a queued one beats a draft, then newest.

    Two answers to one reply is a leftover (a legacy draft beside a newer
    ``answer_replies`` one); the one about to send is what the user must see,
    and discarding it brings the other into view on the next read.
    """
    if current is None:
        return candidate

    def rank(post: Post) -> tuple[bool, float]:
        made = post.created_at.timestamp() if post.created_at else 0.0
        return (post.status == "scheduled", made)

    return candidate if rank(candidate) > rank(current) else current


def pending_answers(
    db: Session,
    user_id: UUID,
    received_ids: list[str],
    answered_ids: Collection[str] = (),
) -> dict[str, dict]:
    """``{received platform_post_id: pending_answer}`` for one page.

    ``answered_ids`` are the received replies the archive shows as answered: a
    draft to one of them is skipped BEFORE ``_pick``, so it neither shows nor
    masks a queued answer to the same reply.
    """
    if not received_ids:
        return {}
    posts = (
        db.query(Post)
        .options(lazyload(Post.media))
        .filter(
            Post.user_id == user_id,
            Post.reply_to_platform_post_id.in_(received_ids),
            Post.status.in_(PENDING_POST_STATUSES),
        )
        .all()
    )
    if not posts:
        return {}
    answered = set(answered_ids)
    chosen: dict[str, Post] = {}
    for post in posts:
        key = post.reply_to_platform_post_id
        if post.status == "draft" and key in answered:
            continue
        chosen[key] = _pick(chosen.get(key), post)
    if not chosen:
        return {}

    post_ids = [post.id for post in chosen.values()]
    deliveries: dict[UUID, dict[str, Any]] = {}
    for post_id, status, earliest in (
        db.query(
            ScheduledPost.post_id,
            ScheduledPost.status,
            func.min(ScheduledPost.scheduled_at),
        )
        .filter(ScheduledPost.user_id == user_id, ScheduledPost.post_id.in_(post_ids))
        .group_by(ScheduledPost.post_id, ScheduledPost.status)
        .all()
    ):
        deliveries.setdefault(post_id, {})[status] = earliest

    prime_client_names(db, [p.mcp_grant_id for p in chosen.values()])
    out: dict[str, dict] = {}
    for target, post in chosen.items():
        rows = deliveries.get(post.id, {})
        will_send = [rows[s] for s in WILL_SEND if rows.get(s) is not None]
        out[target] = {
            "post_id": str(post.id),
            "text": post.content or "",
            "status": post.status,
            # The earliest row that will still go out on its own. A scheduled
            # post with none left and a failed row reads as `failed`.
            "scheduled_at": _iso(min(will_send)) if will_send else None,
            "failed": post.status == "scheduled" and not will_send and "failed" in rows,
            "created_via": post.created_via,
            **identity_fields(
                client_identity_for_grant(db, post.mcp_grant_id)
                if is_agent_write(post.created_via)
                else None,
                prefix="mcp_",
            ),
        }
    return out


def stamp_pending_answers(db: Session, connection: Any, page: dict) -> dict:
    """Add ``pending_answer`` (or ``None``) to every received-reply item.

    Mutates the ``received_replies`` page ``x_data.read.list_content`` returned
    and returns it, like ``provenance.stamp_content_page``. Every item gets the
    key, so the frontend reads one shape. An item whose ``answered`` is true
    gets only a queued answer, never a draft (module docstring).
    """
    items = [i for i in page.get("items") or [] if isinstance(i, dict) and i.get("id")]
    found = pending_answers(
        db,
        connection.user_id,
        [str(i["id"]) for i in items],
        answered_ids=[str(i["id"]) for i in items if i.get("answered")],
    )
    for item in items:
        item["pending_answer"] = found.get(str(item["id"]))
    return page
