"""The client's side of a draft review: ``/api/public/review/{token}``.

No login: the token (192 random bits, ``services/post_review``) is the
capability — it opens one frozen snapshot, its comments and its decision.
Unknown, revoked, expired or hidden all answer one 404. The response models are
declared field by field so nothing private rides along: no user, post,
connection or media id, email, schedule or delivery state.

Every answer under the prefix — a 404, 405, 307, 422, 429 and 500 too —
carries ``no-store``, ``noindex`` and ``no-referrer``
(``middleware/security_headers.PRIVATE_HEADERS``). Writes are bounded per
token and per IP.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.middleware.rate_limit import limiter
from app.schemas.public_post import PublicPostLook
from app.schemas.storable_text import StorableTextModel
from app.services import post_review as service

router = APIRouter(prefix="/public/review", tags=["Public review"])

DbSession = Annotated[Session, Depends(get_db)]


def _token_key(request: Request) -> str:
    """The per-token bucket: a digest, so the token itself never reaches a
    limiter log line or a Redis key."""
    token = request.path_params.get("token") or ""
    return "review:" + hashlib.sha256(token.encode("utf-8", "backslashreplace")).hexdigest()[:24]


class ReviewMedia(BaseModel):
    #: False when the file was deleted since the request: show a placeholder,
    #: ``url`` is null.
    available: bool
    url: Optional[str] = None
    media_type: str
    mime_type: str
    width: Optional[int] = None
    height: Optional[int] = None
    duration_seconds: Optional[float] = None


class ReviewPart(BaseModel):
    kind: Literal["thread", "finisher", "comment"]
    text: str
    media: list[ReviewMedia]


class ReviewAccount(PublicPostLook):
    #: This snapshot's own account key (``a1``…): what a comment names.
    key: str
    platform: Optional[str] = None
    handle: Optional[str] = None
    display_name: Optional[str] = None
    avatar_url: Optional[str] = None
    verified_type: Optional[str] = None
    parts: list[ReviewPart]


class ReviewComment(BaseModel):
    account_key: Optional[str] = None
    author_name: Optional[str] = None
    #: Plain text, as written: render it as text, never as markup.
    body: str
    created_at: datetime


class PublicReview(BaseModel):
    accounts: list[ReviewAccount]
    status: Literal["waiting", "approved", "changes_requested"]
    decided_at: Optional[datetime] = None
    expires_at: datetime
    comments: list[ReviewComment]


# A NUL or a lone surrogate anywhere is a 422 ``unstorable_text`` (StorableTextModel).
class ReviewCommentBody(StorableTextModel):
    body: str = Field(..., min_length=1, max_length=service.COMMENT_MAX_CHARS)
    author_name: Optional[str] = Field(None, max_length=service.AUTHOR_MAX_CHARS)
    #: An account of the snapshot (``ReviewAccount.key``); omitted: the whole post.
    account_key: Optional[str] = Field(None, max_length=16)


class ReviewDecisionBody(StorableTextModel):
    decision: Literal["approve", "request_changes"]


def _found(view) -> PublicReview:
    if view is None:
        raise HTTPException(status_code=404, detail="Not found")
    return PublicReview(**view)


@router.get("/{token}", response_model=PublicReview)
# A fixed scope: slowapi keys a plain limit on the path, so each token had its own bucket.
@limiter.shared_limit("60/minute", scope="public_review_view")
def get_review(request: Request, response: Response, token: str, db: DbSession) -> PublicReview:
    """The draft as sent for approval: each account's version, the comments and the decision."""
    return _found(service.resolve_public(db, token))


@router.post("/{token}/comments", response_model=PublicReview)
@limiter.shared_limit("10/minute", scope="public_review_write_token", key_func=_token_key)
@limiter.shared_limit("30/minute", scope="public_review_write_ip")
def post_review_comment(
    request: Request, response: Response, token: str, body: ReviewCommentBody, db: DbSession
) -> PublicReview:
    """Comment on the draft, or on one account's version of it."""
    return _found(
        service.add_comment(db, token, body=body.body, author_name=body.author_name, account_key=body.account_key)
    )


@router.post("/{token}/decision", response_model=PublicReview)
@limiter.shared_limit("10/minute", scope="public_review_write_token", key_func=_token_key)
@limiter.shared_limit("30/minute", scope="public_review_write_ip")
def post_review_decision(
    request: Request, response: Response, token: str, body: ReviewDecisionBody, db: DbSession
) -> PublicReview:
    """Approve the draft or ask for changes; changeable while the link is live."""
    return _found(service.decide(db, token, body.decision))
