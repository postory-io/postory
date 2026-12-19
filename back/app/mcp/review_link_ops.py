"""What the post-link tools DO — a post's public preview link and its client
review link (the app's "Share preview" and
"Request approval" over MCP and ``/api/v1``).

The DB half of ``tools_review_links.py``. Both run the web's own services:
``services/post_share_links`` (``/p/``: one live link per post, made only on
purpose) and ``services/post_review`` (``/r/``: a frozen snapshot a client
comments on and approves; a new request revokes the previous one). A review is
the owner's mark, never a delivery gate: nothing here touches
a delivery.

What differs from the web, on purpose: ``request_review`` is safe to retry. An
AI app that lost an answer and calls again must never kill the link the user
already sent, so a live, unexpired link on a draft unchanged since it is
answered again; a changed draft, an expired link or none makes a new one (the
service revokes the old). The web's button always makes a new one.

Revoking disables a URL and keeps the post, its request and its comments, so
it is no permanent delete.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from app.mcp import identity
from app.mcp.drafts_ops import require_visible
from app.mcp.errors import McpFailure
from app.mcp.gates import require_writer

#: The client review's comments a draft answer carries, newest first; the
#: rest are counted (``comments_total``), so a full thread cannot flood it.
COMMENTS_SHOWN = 20


def _iso(value):
    return value.isoformat() if isinstance(value, datetime) else value


def _owned(db, user, post_id: UUID, *, lock: bool = False):
    """The caller's post, as every draft tool reads it: another user's, a
    missing or a hidden one is the same ``not_found``."""
    from fastapi import HTTPException

    from app.mcp.id_kinds import raise_post_not_found
    from app.services import posts as posts_service

    try:
        post, connection = posts_service.get_post(db, user, post_id, for_update=lock)
    except HTTPException as exc:  # a delivery id? say so (id_kinds)
        raise_post_not_found(db, user.id, post_id, exc)
    identity.noted(connection)
    require_visible(post)
    return post


def _run(caller, post_id: UUID, act, *, lock: bool = False) -> dict:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        user = require_writer(db, caller)
        return act(db, user, _owned(db, user, post_id, lock=lock))
    finally:
        db.close()


# --------------------------------------------------------------------------- #
# Preview link (/p/)
# --------------------------------------------------------------------------- #
def create_preview_link(caller, post_id: UUID) -> dict:
    from app.services import post_share_links as share

    def act(db, user, post) -> dict:
        existed = share.live_link(db, post.id) is not None
        link = share.create_link(db, post, user.id)
        return {
            "post_id": str(post.id),
            "preview_url": share.share_url(link.token),
            "created_at": _iso(link.created_at),
            "already_existed": existed,
            "message": "The post's preview link already existed: the same link."
            if existed else "Preview link made.",
        }

    return _run(caller, post_id, act)


def revoke_preview_link(caller, post_id: UUID) -> dict:
    from app.services import post_share_links as share

    def act(db, user, post) -> dict:
        revoked = share.revoke_link(db, post.id)
        return {
            "post_id": str(post.id),
            "revoked": revoked,
            "message": "Preview link revoked: it no longer opens."
            if revoked else "The post had no live preview link; nothing was revoked.",
        }

    return _run(caller, post_id, act)


# --------------------------------------------------------------------------- #
# Client review link (/r/)
# --------------------------------------------------------------------------- #
def _not_reviewable(db, post) -> McpFailure:
    """``review_not_a_draft`` with the step that makes one."""
    from app.mcp.restore_ops import restorable
    from app.services.post_review.requests import NOT_A_DRAFT

    fields: dict = {"post_id": str(post.id), "post_status": post.status}
    if post.status == "archived" and restorable(db, post):
        fields.update(hint="restore_draft makes it a draft again; then request the review.",
                      hint_id="restore_then_review")
    else:
        fields.update(hint="duplicate_draft copies it into a new draft; request the review on the copy.",
                      hint_id="duplicate_then_review")
    return McpFailure(
        f"Only a draft or a scheduled post can be sent for approval; this post is {post.status}.",
        code=NOT_A_DRAFT, **fields,
    )


def _review_answer(db, post, request, *, existed: bool, replaced: bool) -> dict:
    from app.services.post_review import requests as reviews

    if existed:
        message = "A live review link already existed and the draft is unchanged since: the same link."
    elif replaced:
        message = "New review link made; the previous one no longer opens."
    else:
        message = "Review link made."
    body = {
        "post_id": str(post.id),
        "url": reviews.review_url(request.token),
        "status": reviews.status_of(request),
        "expires_at": _iso(request.expires_at),
        "created_at": _iso(request.created_at),
        "already_existed": existed,
        "message": message,
    }
    if replaced:
        body["replaced_live_link"] = True
    return body


def request_review(caller, post_id: UUID) -> dict:
    from app.services.coded_http_error import CodedHTTPException
    from app.services.post_review import requests as reviews
    from app.services.post_review import snapshot as snapshots

    def act(db, user, post) -> dict:
        if post.status not in reviews.REVIEWABLE_STATUSES:
            raise _not_reviewable(db, post)
        live = reviews.live_request(db, post.id)
        answering = live is not None and live.expires_at > datetime.now(timezone.utc)
        if answering and snapshots.fingerprint(db, post) == live.fingerprint:
            # A retry, or a second ask on the same draft: the link the user may
            # already have sent stays the one that opens.
            return _review_answer(db, post, live, existed=True, replaced=False)
        try:
            request = reviews.create_request(db, post, user.id)
        except CodedHTTPException as exc:
            db.rollback()
            if exc.code == reviews.NOT_A_DRAFT:
                raise _not_reviewable(db, post) from None
            if exc.code == reviews.NO_ACCOUNTS:
                raise McpFailure(
                    "This draft has no account yet, so there is nothing to show the client.",
                    code=reviews.NO_ACCOUNTS, post_id=str(post.id),
                    hint="update_draft with connection_ids gives the draft its accounts; then request the review.",
                    hint_id="accounts_then_review",
                ) from None
            raise
        return _review_answer(db, post, request, existed=False, replaced=answering)

    # The post row is held while the live link is read and replaced: two
    # retries at once answer one link.
    return _run(caller, post_id, act, lock=True)


def revoke_review_link(caller, post_id: UUID) -> dict:
    from app.services.post_review import requests as reviews

    def act(db, user, post) -> dict:
        revoked = reviews.revoke_request(db, post.id)
        return {
            "post_id": str(post.id),
            "revoked": revoked,
            "message": "Review link revoked: it no longer opens; the client's comments stay."
            if revoked else "The post had no live review link; nothing was revoked.",
        }

    return _run(caller, post_id, act)


def review_status(caller, post_id: UUID) -> dict:
    """``get_draft``'s review panel alone, for the Home chat: the
    post's status, ``client_review`` (absent: none asked) with its expiry and
    the client's comments, and ``preview_url`` while one is live — the same
    facts :func:`add_panel_facts` puts on ``get_draft``, read the same way."""
    from app.mcp import draft_extras

    def act(db, user, post) -> dict:
        draft: dict = {"post_id": str(post.id), "status": post.status}
        draft_extras.add_client_review(db, post, draft)
        add_preview_url(db, post, draft)
        add_panel_facts(db, post, draft)
        return draft

    return _run(caller, post_id, act)


# --------------------------------------------------------------------------- #
# get_draft: what the panels show
# --------------------------------------------------------------------------- #
def add_preview_url(db, post, draft: dict) -> None:
    """``preview_url`` when the post has a live preview link (absent otherwise):
    read, never made. Every single-draft answer carries it (``drafts_ops.draft_body``,
    lean write echoes too); lists do not (one query a row)."""
    from app.services.post_share_links import live_link, share_url

    if (link := live_link(db, post.id)) is not None:
        draft["preview_url"] = share_url(link.token)


def add_panel_facts(db, post, draft: dict) -> None:
    """``get_draft``'s full answer: ``client_review`` (set by ``draft_extras``) with
    ``expires_at`` and the client's comments (newest :data:`COMMENTS_SHOWN`,
    ``comments_total``); its ``preview_url`` is :func:`add_preview_url`'s. Never
    the review URL: whoever holds it can approve,
    and a read-only connection reads this (only ``request_review`` answers it).
    Lists and lean write echoes keep the summary."""
    from app.models.post_review import PostReviewComment
    from app.services.post_review import requests as reviews
    from app.services.post_review import snapshot as snapshots

    review = draft.get("client_review")
    request = reviews.latest_requests(db, [post.id]).get(post.id) if review is not None else None
    if request is None:
        return
    accounts = {a.get("key"): a for a in snapshots.accounts(db, request.created_by, request.snapshot or {})}
    query = db.query(PostReviewComment).filter(PostReviewComment.request_id == request.id)
    total = query.count()
    rows = query.order_by(PostReviewComment.created_at.desc(), PostReviewComment.id.desc()).limit(COMMENTS_SHOWN)

    def comment(row) -> dict:
        account = accounts.get(row.account_ref)
        out = {"author_name": row.author_name, "text": row.body, "created_at": _iso(row.created_at)}
        if account:  # absent: on the whole post
            out["account"] = {"platform": account.get("platform"), "handle": account.get("handle")}
        return out

    review.update(
        expires_at=_iso(request.expires_at),
        comments=[comment(row) for row in rows],
        comments_total=total,
    )


__all__ = [
    "COMMENTS_SHOWN",
    "add_panel_facts",
    "add_preview_url",
    "create_preview_link",
    "request_review",
    "review_status",
    "revoke_preview_link",
    "revoke_review_link",
]
