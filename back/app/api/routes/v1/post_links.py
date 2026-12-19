"""``/api/v1/drafts/{post_id}/preview-link`` and ``…/review-request`` — a post's
two no-login links, as the app's "Share preview" and "Request approval" make
them: the MCP tools ``create_preview_link``, ``revoke_preview_link``,
``request_review`` and ``revoke_review_link`` (
``mcp/review_link_ops.py``). ``GET /drafts/{post_id}`` reads
``preview_url`` and ``client_review`` (status, expiry, the client's comments);
only ``POST …/review-request`` answers the review URL, which approves.
"""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from fastapi import Path, Response
from pydantic import Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import invoke
from app.mcp import tools_review_links  # noqa: F401 — registers the operations

router = public_router("Drafts")

PostId = Annotated[str, Path(max_length=36)]


class PreviewLinkAnswer(Answer):
    post_id: str
    #: ``/p/<token>``: anyone with it reads the post as each account would send it.
    preview_url: str
    created_at: str
    already_existed: bool = Field(..., examples=[False])
    message: str


class RevokedLinkAnswer(Answer):
    post_id: str
    #: ``false``: the post had no live link; nothing changed.
    revoked: bool
    message: str


class ReviewRequestAnswer(Answer):
    post_id: str
    #: ``/r/<token>``: whoever holds it comments and approves; give it only to the client.
    url: str
    status: Literal["waiting", "approved", "changes_requested", "expired", "revoked"]
    expires_at: str
    created_at: str
    already_existed: bool = Field(..., examples=[False])
    #: ``true`` only when a link that still opened was replaced.
    replaced_live_link: Optional[bool] = None
    message: str


@router.post(
    "/drafts/{post_id}/preview-link", response_model=PreviewLinkAnswer,
    openapi_extra=op("create_preview_link", errors=(404,)),
)
async def post_preview_link(caller: ApiCaller, post_id: PostId) -> Response:
    """Make a post's read-only preview link (`preview_url`, opened with no
    login): what each account would send, edits included, until revoked. A
    post has one live link: one it already has is answered again
    (`already_existed: true`)."""
    return await invoke("create_preview_link", caller, post_id=post_id)


@router.delete(
    "/drafts/{post_id}/preview-link", response_model=RevokedLinkAnswer,
    openapi_extra=op("revoke_preview_link", errors=(404,)),
)
async def delete_preview_link(caller: ApiCaller, post_id: PostId) -> Response:
    """Revoke a post's preview link: its URL answers 404 from now on; the post
    stays. None live: `200`, `revoked: false`."""
    return await invoke("revoke_preview_link", caller, post_id=post_id)


@router.post(
    "/drafts/{post_id}/review-request", response_model=ReviewRequestAnswer,
    openapi_extra=op("request_review", errors=(404, 409)),
)
async def post_review_request(caller: ApiCaller, post_id: PostId) -> Response:
    """Send a draft or scheduled post for a client's approval: a no-login
    review link (`url`, 14 days) to a frozen copy, where the client comments
    and approves or asks for changes. Approval is a mark, not needed to
    publish. Safe to retry: a live link on a draft unchanged since is answered
    again (`already_existed: true`); a changed draft or an expired link gets a
    new one (`replaced_live_link: true` when the old one still opened, and it
    stops). Archived or published: `409 review_not_a_draft`; no account:
    `409 review_no_accounts`."""
    return await invoke("request_review", caller, post_id=post_id)


@router.delete(
    "/drafts/{post_id}/review-request", response_model=RevokedLinkAnswer,
    openapi_extra=op("revoke_review_link", errors=(404,)),
)
async def delete_review_request(caller: ApiCaller, post_id: PostId) -> Response:
    """Revoke a post's review link: it answers 404 from now on; the post, the
    client's decision and comments stay. None live: `200`, `revoked: false`."""
    return await invoke("revoke_review_link", caller, post_id=post_id)
