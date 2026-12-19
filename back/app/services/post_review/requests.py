"""Client review requests: create, revoke, the public read, comments, the
decision, and the owner's status.

The token is the whole capability, as ``/p/``'s (``post_share_links``): it
opens one frozen snapshot, its comments and its decision — never the account.
Unknown, revoked, expired, a hidden post or a blocked owner are one 404.
A decision is a mark the owner sees (``client_review``); no delivery path
reads it.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.post import Post
from app.models.post_review import PostReviewComment, PostReviewRequest
from app.services.coded_http_error import CodedHTTPException
from app.services.post_review import snapshot as snapshots

#: How long a request answers.
TTL = timedelta(days=14)
MAX_COMMENTS = 50
COMMENT_MAX_CHARS = 2000
AUTHOR_MAX_CHARS = 80

#: Posts a request may be made for: an owner's saved draft, also once it is
#: scheduled (the draft is still edited, and a review is a mark, not a gate).
REVIEWABLE_STATUSES = frozenset({"draft", "scheduled"})
#: The chat composer's internal artifact (``post_share_links._HIDDEN_STATUSES``).
_HIDDEN_STATUSES = frozenset({"session_shadow"})

#: Refusal codes (``coded_http_error``: ``code`` beside ``detail``).
NOT_A_DRAFT = "review_not_a_draft"
NO_ACCOUNTS = "review_no_accounts"
COMMENT_LIMIT = "review_comment_limit"
UNKNOWN_ACCOUNT = "review_unknown_account"
EMPTY_COMMENT = "review_empty_comment"

#: ``secrets.token_urlsafe``'s alphabet.
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")
DECISIONS = {"approve": "approved", "request_changes": "changes_requested"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def review_url(token: str) -> str:
    from app.config import settings

    return f"{settings.frontend_url.rstrip('/')}/r/{token}"


def live_request(db: Session, post_id) -> Optional[PostReviewRequest]:
    return (
        db.query(PostReviewRequest)
        .filter(PostReviewRequest.post_id == post_id, PostReviewRequest.revoked_at.is_(None))
        .one_or_none()
    )


def latest_requests(db: Session, post_ids: list) -> dict:
    """Per post, its live request, else its last revoked one."""
    if not post_ids:
        return {}
    rows = (
        db.query(PostReviewRequest)
        .filter(PostReviewRequest.post_id.in_(set(post_ids)))
        .order_by(
            PostReviewRequest.post_id,
            PostReviewRequest.revoked_at.desc().nulls_first(),
            PostReviewRequest.created_at.desc(),
        )
        .all()
    )
    out: dict = {}
    for row in rows:
        out.setdefault(row.post_id, row)
    return out


def status_of(request: PostReviewRequest, now: Optional[datetime] = None) -> str:
    """What the owner reads: revoked; else the client's decision (kept after
    the link expires); else expired or waiting."""
    now = now or _now()
    if request.revoked_at is not None:
        return "revoked"
    if request.status != "waiting":
        return request.status
    return "expired" if request.expires_at <= now else "waiting"


def create_request(db: Session, post: Post, user_id) -> PostReviewRequest:
    """A new request for the owner's draft; the previous live one is revoked.
    Commits. Two at once: one is made, both answer it."""
    from app.models.user import User
    from app.plans import FEATURE_CLIENT_APPROVAL
    from app.services.plan_limits import plan_features

    plan_features.require(db.get(User, user_id), FEATURE_CLIENT_APPROVAL)
    if post.status not in REVIEWABLE_STATUSES:
        raise CodedHTTPException(409, "Only a draft can be sent for approval", code=NOT_A_DRAFT)
    snap, digest = snapshots.build(db, post)
    if not snap["accounts"]:
        raise CodedHTTPException(409, "Choose an account for this draft first", code=NO_ACCOUNTS)
    from app.services.post_share_links import new_token

    now = _now()
    previous = live_request(db, post.id)
    if previous is not None:
        previous.revoked_at = now
        db.flush()
    request = PostReviewRequest(
        post_id=post.id,
        created_by=user_id,
        token=new_token(),
        snapshot=snap,
        fingerprint=digest,
        status="waiting",
        expires_at=now + TTL,
    )
    db.add(request)
    try:
        db.commit()
    except IntegrityError:
        # Another request was made at once (the partial unique index).
        db.rollback()
        existing = live_request(db, post.id)
        if existing is None:
            raise
        return existing
    db.refresh(request)
    return request


def revoke_request(db: Session, post_id) -> bool:
    """Revoke the post's live request. False when it had none. Commits."""
    request = live_request(db, post_id)
    if request is None:
        return False
    request.revoked_at = _now()
    db.commit()
    return True


# --------------------------------------------------------------------------- #
# Public: token -> the frozen snapshot, its comments and decision
# --------------------------------------------------------------------------- #
def _live_by_token(db: Session, token: str, *, lock: bool = False) -> Optional[PostReviewRequest]:
    from app.models.user import BLOCKED_STATUSES, User

    # Only a token's own alphabet reaches the query: a NUL or a lone surrogate
    # in the path would fail in the driver as a 500.
    if not token or len(token) > 64 or not _TOKEN_RE.fullmatch(token):
        return None
    query = db.query(PostReviewRequest).filter(
        PostReviewRequest.token == token,
        PostReviewRequest.revoked_at.is_(None),
        PostReviewRequest.expires_at > _now(),
    )
    request = (query.with_for_update() if lock else query).one_or_none()
    if request is None:
        return None
    post = db.query(Post.status, Post.user_id).filter(Post.id == request.post_id).one_or_none()
    if post is None or post.status in _HIDDEN_STATUSES:
        return None
    owner_status = db.query(User.status).filter(User.id == post.user_id).scalar()
    if owner_status is None or owner_status in BLOCKED_STATUSES:
        return None
    return request


def _comments(db: Session, request_id) -> list[PostReviewComment]:
    return (
        db.query(PostReviewComment)
        .filter(PostReviewComment.request_id == request_id)
        .order_by(PostReviewComment.created_at, PostReviewComment.id)
        .all()
    )


def _public_comment(row: PostReviewComment) -> dict[str, Any]:
    return {
        "account_key": row.account_ref,
        "author_name": row.author_name,
        "body": row.body,
        "created_at": row.created_at,
    }


def _public_body(db: Session, request: PostReviewRequest) -> dict[str, Any]:
    return {
        "accounts": snapshots.public_snapshot(db, request.created_by, request.snapshot),
        "status": request.status,
        "decided_at": request.decided_at,
        "expires_at": request.expires_at,
        "comments": [_public_comment(row) for row in _comments(db, request.id)],
    }


def resolve_public(db: Session, token: str) -> Optional[dict[str, Any]]:
    """The client's view behind a live token, or None (one 404)."""
    request = _live_by_token(db, token)
    return _public_body(db, request) if request is not None else None


def add_comment(
    db: Session, token: str, *, body: str, author_name: Optional[str] = None, account_key: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """Add the client's plain-text comment; the view after it, or None (404).
    Stored as written (trimmed), never as markup; text Postgres cannot hold is
    the route model's 422 (``StorableTextModel``). Commits."""
    request = _live_by_token(db, token, lock=True)
    if request is None:
        return None
    text = (body or "").strip()
    if not text:
        raise CodedHTTPException(422, "Write a comment first", code=EMPTY_COMMENT)
    keys = {account.get("key") for account in request.snapshot.get("accounts") or []}
    if account_key is not None and account_key not in keys:
        raise CodedHTTPException(422, "That account is not in this draft", code=UNKNOWN_ACCOUNT)
    count = db.query(PostReviewComment).filter(PostReviewComment.request_id == request.id).count()
    if count >= MAX_COMMENTS:
        raise CodedHTTPException(
            409, "This draft has the most comments it can take", code=COMMENT_LIMIT, fields={"limit": MAX_COMMENTS}
        )
    name = (author_name or "").strip() or None
    # Stamped here, not by now(): the transaction's time would tie two comments.
    db.add(
        PostReviewComment(
            request_id=request.id, account_ref=account_key, author_name=name, body=text, created_at=_now()
        )
    )
    db.commit()
    return _public_body(db, request)


def decide(db: Session, token: str, decision: str) -> Optional[dict[str, Any]]:
    """Approve or ask for changes; changeable while the request is live.
    The view after it, or None (404). Commits."""
    request = _live_by_token(db, token, lock=True)
    if request is None:
        return None
    request.status = DECISIONS[decision]
    request.decided_at = _now()
    db.commit()
    return _public_body(db, request)


# --------------------------------------------------------------------------- #
# Owner: the request's state beside the post
# --------------------------------------------------------------------------- #
def summary(db: Session, post: Post, request: PostReviewRequest) -> dict[str, Any]:
    """``client_review`` on a draft answer: no comments, no token."""
    return {
        "status": status_of(request),
        "changed_since": snapshots.fingerprint(db, post) != request.fingerprint,
        "decided_at": request.decided_at,
    }


def client_review_for(db: Session, post: Post) -> Optional[dict[str, Any]]:
    """The post's ``client_review``, or None when no review was ever asked."""
    request = latest_requests(db, [post.id]).get(post.id)
    return summary(db, post, request) if request is not None else None


def client_reviews_for(db: Session, posts: list) -> dict:
    """``client_review`` per post id, for a list page (one query; the
    fingerprint only for the posts that have a request)."""
    requests = latest_requests(db, [post.id for post in posts])
    return {post.id: summary(db, post, requests[post.id]) for post in posts if post.id in requests}


def status_for_owner(db: Session, post: Post) -> Optional[dict[str, Any]]:
    """The owner's full view of the post's latest request, or None."""
    request = latest_requests(db, [post.id]).get(post.id)
    if request is None:
        return None
    accounts = {account.get("key"): account for account in snapshots.accounts(db, request.created_by, request.snapshot)}

    def comment(row: PostReviewComment) -> dict[str, Any]:
        account = accounts.get(row.account_ref) or {}
        return {
            **_public_comment(row),
            "account_platform": account.get("platform"),
            "account_handle": account.get("handle"),
            "account_display_name": account.get("display_name"),
        }

    status = status_of(request)
    return {
        **summary(db, post, request),
        "status": status,
        # The link to copy again, while it still answers.
        "url": review_url(request.token) if request.revoked_at is None and request.expires_at > _now() else None,
        "created_at": request.created_at,
        "expires_at": request.expires_at,
        "revoked_at": request.revoked_at,
        "comments": [comment(row) for row in _comments(db, request.id)],
    }


__all__ = [
    "AUTHOR_MAX_CHARS",
    "COMMENT_MAX_CHARS",
    "DECISIONS",
    "MAX_COMMENTS",
    "REVIEWABLE_STATUSES",
    "TTL",
    "add_comment",
    "client_review_for",
    "client_reviews_for",
    "create_request",
    "decide",
    "latest_requests",
    "live_request",
    "resolve_public",
    "review_url",
    "revoke_request",
    "status_for_owner",
    "status_of",
]
