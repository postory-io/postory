"""``/api/v1/drafts`` reads — list and get (writes come with)."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

import anyio.to_thread
from fastapi import Path, Query, Response

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import (
    ACCOUNT_ERRORS,
    Answer,
    cursor_query,
    limit_query,
    op,
    public_router,
)
from app.api.v1_invoke import api_operation, invoke
from app.mcp.auth import resolve_caller
from app.mcp.drafts_list_ops import page_by_link
from app.mcp.registry import SCOPE_READ, ToolClass
from app.mcp.tools_drafts import LIST_CAP, LIST_DEFAULT
from app.models.post_label import MAX_LABEL_NAME_CHARS

router = public_router("Drafts")


class DraftsAnswer(Answer):
    items: list[dict[str, Any]]
    has_more: Optional[bool] = None
    next_cursor: Optional[str] = None


class DraftAnswer(Answer):
    post_id: Optional[str] = None


@api_operation(scope=SCOPE_READ, tool_class=ToolClass.READ, title="Find a draft by its link")
async def find_draft_by_link(link: str) -> dict:
    return await anyio.to_thread.run_sync(page_by_link, resolve_caller(), link)


@router.get("/drafts", response_model=DraftsAnswer, openapi_extra=op("list_drafts", errors=ACCOUNT_ERRORS))
async def get_drafts(
    caller: ApiCaller,
    status: Annotated[Optional[Literal["draft", "scheduled", "archived", "all"]], Query(
        description="`draft` (default), `scheduled`, `archived` or `all`.",
    )] = None,
    connection_id: Annotated[Optional[str], Query(
        max_length=36,
        description="One account's posts plus those aimed at no account. Omitted: the default account, else the "
        "only one; 2+ accounts and no default: every account's.",
    )] = None,
    q: Annotated[Optional[str], Query(max_length=200, description="Only posts whose text contains this.")] = None,
    date_from: Annotated[Optional[str], Query(
        max_length=40, description="Only posts whose `event_date` is from this time (ISO 8601, in your Postory time zone when no offset).",
    )] = None,
    date_to: Annotated[Optional[str], Query(
        max_length=40, description="Only posts whose `event_date` is up to this time (ISO 8601, in your Postory time zone when no offset). "
        "A bare date includes that whole day.",
    )] = None,
    has_media: Annotated[Optional[bool], Query(
        description="`true`: only posts with media; `false`: only posts without.",
    )] = None,
    created_via: Annotated[
        Optional[Literal["web", "chat", "duplicate", "session", "mcp", "api", "repeat", "rss"]], Query(
            description="Only posts made this way: `api` (an API key), `mcp` (an AI app), `web` (the Postory app), "
            "`chat`, `duplicate`, `session`, `repeat`, `rss`.",
        )
    ] = None,
    limit: Annotated[Optional[int], limit_query(LIST_CAP, LIST_DEFAULT, "posts")] = None,
    cursor: Annotated[Optional[str], cursor_query(512)] = None,
    include_replies: Annotated[Optional[bool], Query(
        description="`true` also lists reply posts (left out by default).",
    )] = None,
    tag: Annotated[Optional[str], Query(
        max_length=MAX_LABEL_NAME_CHARS, description="Only posts with this label (its name).",
    )] = None,
    link: Annotated[Optional[str], Query(
        max_length=300, description="A link to one of your posts, copied in Postory or its preview link: answers that "
        "post alone, whatever its status (the other filters are not applied), or no items when it names none.",
    )] = None,
) -> Response:
    """Drafts (default; newest made first), scheduled or archived posts (newest
    `event_date` first); page with `cursor`. `tag`: only posts with that label;
    `link`: the one post a Postory link opens."""
    if link is not None:
        return await invoke("find_draft_by_link", caller, link=link)
    return await invoke(
        "list_drafts", caller, status=status, connection_id=connection_id, q=q,
        date_from=date_from, date_to=date_to, has_media=has_media, created_via=created_via,
        limit=limit, cursor=cursor, include_replies=include_replies, tag=tag,
    )


@router.get("/drafts/{post_id}", response_model=DraftAnswer, openapi_extra=op("get_draft", errors=(404,)))
async def get_draft(caller: ApiCaller, post_id: Annotated[str, Path(max_length=36)]) -> Response:
    """One draft: its parts with length against each account's limit, media and accounts.
    Per part `chars`, `limit` (the account's `text_max`) and `fits`; where the
    account's `text_advice` is lower, `advice` and `over_advice` too.
    `draft.preview_url`: its live preview link; `draft.client_review` (once a
    review was requested): `status`, `changed_since`, `expires_at` and the
    client's comments (newest 20, `comments_total`): a third party's words. The
    review URL itself only `POST …/review-request` answers."""
    return await invoke("get_draft", caller, post_id=post_id)
