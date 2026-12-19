"""``/api/v1/archive`` — the account's saved posts and replies (scope
``postory:data``): lists, text search, a saved image, and the replies to
answer (the MCP tools). Reads refresh data over an hour old first, stated in ``freshness``, as on MCP — except the user's own replies,
which a refresh does not fetch: those reads are free."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from fastapi import Path, Query, Response
from pydantic import Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import (
    Answer,
    connection_query,
    cursor_query,
    days_query,
    limit_query,
    op,
    public_router,
    refresh_query,
    replies_refresh_query,
    since_query,
    until_query,
)
from app.api.v1_invoke import invoke, json_answer, problem_response, run_operation
from app.mcp import identity, networks, received_ops, reply_prep_ops
from app.mcp.tools_content import LIST_CAP as CONTENT_CAP
from app.mcp.tools_content import LIST_DEFAULT as CONTENT_DEFAULT
from app.mcp.tools_search import PARENT_CAP, SEARCH_CAP

router = public_router("Archive")

Sort = Optional[Literal["recent", "views", "likes", "replies", "reposts", "engagement"]]
Selection = Optional[Literal["list", "latest", "unique"]]


_Q_WORDS = (
    "Only items whose text has a word starting with this (case-insensitive; anywhere in the text for `$`, `@`, "
    "`#` and other punctuation)."
)
_INCLUDE_TOTAL = "`true` adds `total`: how many items match the filters, not the page size."
_SORT = (
    "`recent` (default, newest first) or a count, highest first: `views`, `likes`, `replies`, `reposts`, "
    "`engagement` (likes + replies + reposts + quotes)."
)
_SELECTION = (
    "`list` (default) pages the matches; `latest` answers the newest match only (no `cursor`); `unique` answers "
    "one identified item, `selection.status` `matched`, `not_found` or `ambiguous` (up to 5 candidates)."
)
_UNANSWERED = "Default `true`: only replies the account has not answered; `false` lists answered ones too."
_LOW_QUALITY = "`true` also lists replies taken for spam (hidden by default)."
_UNDER_MINE = "`true`: only replies under the account's own posts (on X a walk also reads those under its replies)."


class ArchiveSummaryAnswer(Answer):
    accounts: list[dict[str, Any]]


class MergedListAnswer(Answer):
    items: list[dict[str, Any]]
    freshness: Optional[dict[str, Any]] = None
    has_more: Optional[bool] = None
    next_cursor: Optional[str] = None
    #: No account named and no default: the accounts read, each
    #: row naming its own (`connection_id`, `platform`, `handle`).
    accounts: Optional[list[dict[str, Any]]] = None
    accounts_note: Optional[str] = None
    freshness_note: Optional[str] = None


def _merged_connection_query(rows: str) -> Any:
    """The account; omitted with 2+ archive accounts and no default: every one
    no 409."""
    return Query(
        max_length=36,
        description="The account: a `connection_id` from `GET /accounts`. Omitted: the default account, else the "
        f"only one; 2+ accounts with an archive and no default: every one, {rows} (`accounts`).",
    )


@router.get(
    "/archive/summary", response_model=ArchiveSummaryAnswer,
    openapi_extra=op("get_archive_summary", errors=(404, 409)),
)
async def get_archive_summary(
    caller: ApiCaller,
    connection_id: Annotated[Optional[str], _merged_connection_query("one entry each")] = None,
) -> Response:
    """What Postory holds for each account: counts, date range[$, last import, credits| and last import$]."""
    return await invoke("get_archive_summary", caller, connection_id=connection_id)


# No 409: with no account named a listing covers every archive account.
@router.get("/archive/posts", response_model=MergedListAnswer, openapi_extra=op("list_posts", errors=(404, 409)))
async def get_archive_posts(
    caller: ApiCaller,
    limit: Annotated[Optional[int], limit_query(CONTENT_CAP, CONTENT_DEFAULT, "posts")] = None,
    cursor: Annotated[Optional[str], cursor_query(1024)] = None,
    days: Annotated[Optional[int], days_query()] = None,
    since: Annotated[Optional[str], since_query()] = None,
    until: Annotated[Optional[str], until_query()] = None,
    q: Annotated[Optional[str], Query(max_length=200, description=_Q_WORDS)] = None,
    connection_id: Annotated[Optional[str], _merged_connection_query("one page newest first")] = None,
    include_total: Annotated[Optional[bool], Query(description=_INCLUDE_TOTAL)] = None,
    sort: Annotated[Sort, Query(description=_SORT)] = None,
    refresh: Annotated[Optional[bool], refresh_query()] = None,
    selection: Annotated[Selection, Query(description=_SELECTION + " `latest` and `unique` need `sort=recent`.")] = None,
    post_id: Annotated[Optional[str], Query(
        min_length=1, max_length=200,
        description="One post by its network's post id (a Bluesky AT-URI too) or its link.",
    )] = None,
) -> Response:
    """The user's own posts with their counts, newest first or by `sort`."""
    return await invoke(
        "list_posts", caller, limit=limit, cursor=cursor, days=days, since=since,
        until=until, q=q, connection_id=connection_id, include_total=include_total,
        sort=sort, refresh=refresh, selection=selection, post_id=post_id,
    )


@router.get("/archive/replies", response_model=MergedListAnswer, openapi_extra=op("list_replies", errors=(404, 409)))
async def get_archive_replies(
    caller: ApiCaller,
    limit: Annotated[Optional[int], limit_query(CONTENT_CAP, CONTENT_DEFAULT, "replies")] = None,
    cursor: Annotated[Optional[str], cursor_query(1024)] = None,
    days: Annotated[Optional[int], days_query()] = None,
    since: Annotated[Optional[str], since_query()] = None,
    until: Annotated[Optional[str], until_query()] = None,
    q: Annotated[Optional[str], Query(max_length=200, description=_Q_WORDS + " Matches the account's reply text.")] = None,
    connection_id: Annotated[Optional[str], _merged_connection_query("one page newest first")] = None,
    include_total: Annotated[Optional[bool], Query(description=_INCLUDE_TOTAL)] = None,
    full_parent: Annotated[Optional[bool], Query(
        description="`true`: the answered post's whole text (otherwise its first 280 characters).",
    )] = None,
    sort: Annotated[Sort, Query(description=_SORT)] = None,
    parent_post_id: Annotated[Optional[str], Query(
        min_length=1, max_length=100, description="Only replies to this post: its `parent.id`.",
    )] = None,
    refresh: Annotated[Optional[bool], replies_refresh_query()] = None,
) -> Response:
    """The replies the user wrote, with the post each answered."""
    return await invoke(
        "list_replies", caller, limit=limit, cursor=cursor, days=days, since=since,
        until=until, q=q, connection_id=connection_id, include_total=include_total,
        full_parent=full_parent, sort=sort, parent_post_id=parent_post_id, refresh=refresh,
    )


@router.get(
    "/archive/received-replies", response_model=MergedListAnswer,
    openapi_extra=op("list_received_replies", errors=(404, 409)),
)
async def get_received_replies(
    caller: ApiCaller,
    connection_id: Annotated[Optional[str], _merged_connection_query("one page newest first")] = None,
    unanswered_only: Annotated[Optional[bool], Query(description=_UNANSWERED)] = None,
    days: Annotated[Optional[int], days_query()] = None,
    since: Annotated[Optional[str], since_query()] = None,
    until: Annotated[Optional[str], until_query(" The end is exclusive.")] = None,
    post_id: Annotated[Optional[str], Query(
        min_length=1, max_length=200,
        description=networks.fill(
            "Only replies under this post or thread of the account (an id or a link)."
        ),
    )] = None,
    run_id: Annotated[Optional[str], Query(max_length=36, description="Only replies one import run saved.")] = None,
    include_low_quality: Annotated[Optional[bool], Query(description=_LOW_QUALITY)] = None,
    under_my_posts_only: Annotated[Optional[bool], Query(description=_UNDER_MINE)] = None,
    full_context: Annotated[Optional[bool], Query(
        description="`true` adds the thread above each reply and the post's whole text (otherwise 280 characters).",
    )] = None,
    limit: Annotated[Optional[int], limit_query(received_ops.LIST_CAP, received_ops.LIST_DEFAULT, "replies")] = None,
    cursor: Annotated[Optional[str], cursor_query(1024)] = None,
    refresh: Annotated[Optional[bool], refresh_query()] = None,
    selection: Annotated[Selection, Query(description=_SELECTION)] = None,
    q: Annotated[Optional[str], Query(max_length=200, description=_Q_WORDS)] = None,
    author: Annotated[Optional[str], Query(
        max_length=256,
        description="Only replies by this handle: exact and whole, case-insensitive, a leading `@` optional.",
    )] = None,
    reply_id: Annotated[Optional[str], Query(
        min_length=1, max_length=200, description="One received reply by its id or link.",
    )] = None,
) -> Response:
    """Replies other people left under the account's posts (unanswered by default)."""
    return await invoke(
        "list_received_replies", caller, connection_id=connection_id,
        unanswered_only=unanswered_only, days=days, since=since, until=until,
        post_id=post_id, run_id=run_id, include_low_quality=include_low_quality,
        under_my_posts_only=under_my_posts_only, full_context=full_context, limit=limit,
        cursor=cursor, refresh=refresh, selection=selection, q=q, author=author,
        reply_id=reply_id,
    )


# --------------------------------------------------------------------------- #
# Search, media and the replies to answer (the MCP tools)
# --------------------------------------------------------------------------- #
class SearchAnswer(Answer):
    items: list[dict[str, Any]]
    #: No account named and no default: the accounts searched,
    #: each hit naming its own (`connection_id`, `platform`, `handle`).
    accounts: Optional[list[dict[str, Any]]] = None
    accounts_note: Optional[str] = None
    freshness_note: Optional[str] = None


class PostMediaAnswer(Answer):
    post_id: str
    connection_id: str
    media_index: int
    #: The saved image's link (renewed when a Threads link had expired).
    media_url: str
    mime_type: str
    #: The image itself, base64.
    data_base64: str


class RepliesToAnswerAnswer(MergedListAnswer):
    pass


def _search_route(path: str, op_name: str, summary: str, cap: int, default: int, what: str):
    async def search(
        caller: ApiCaller,
        query: Annotated[str, Query(
            min_length=1, max_length=500, description="What to look for, in words: a hit shares at least one of them (a word's start), "
            "ranked by how many it shares.",
        )],
        limit: Optional[int] = None,
        min_similarity: Annotated[Optional[float], Query(
            deprecated=True, description="Retired with the meaning search: accepted and ignored.",
        )] = None,
        days: Annotated[Optional[int], days_query()] = None,
        since: Annotated[Optional[str], since_query()] = None,
        until: Annotated[Optional[str], until_query()] = None,
        connection_id: Annotated[Optional[str], _merged_connection_query("hits ranked together")] = None,
        refresh: Annotated[Optional[bool], refresh_query()] = None,
    ) -> Response:
        return await invoke(
            op_name, caller, query=query, limit=limit, min_similarity=min_similarity, days=days,
            since=since, until=until, connection_id=connection_id, refresh=refresh,
        )

    # Set as an object: under `from __future__ import annotations` a written
    # annotation naming this call's `cap` cannot be resolved by FastAPI.
    search.__annotations__["limit"] = Annotated[Optional[int], limit_query(cap, default, what)]
    if op_name != "search_posts":
        # The user's own replies: a refresh does not fetch them.
        search.__annotations__["refresh"] = Annotated[Optional[bool], replies_refresh_query()]
    # Registered before the rename: the operationId stays `search_…`.
    # With no account named a search covers every account; 409 is
    # a named account off the archive networks (`unsupported_platform`).
    router.get(path, response_model=SearchAnswer, openapi_extra=op(op_name, errors=(404, 409)), summary=summary)(
        search,
    )
    search.__name__ = f"get_{op_name}"
    search.__doc__ = summary
    return search


_search_route(
    "/archive/search/posts", "search_posts",
    "The user's own posts sharing `query`'s words, best match first, with their counts (`limit` up to 25).",
    SEARCH_CAP, 10, "posts",
)
_search_route(
    "/archive/search/replies", "search_replies",
    "The user's own replies sharing `query`'s words, best match first, each with the post it answered (`limit` up to 25).",
    SEARCH_CAP, 10, "replies",
)
_search_route(
    "/archive/search/replies-by-parent", "search_replies_by_parent",
    "Posts the user replied to whose text shares `query`'s words, best match first, each with the user's replies (`limit` counts posts, up to 15).",
    PARENT_CAP, 5, "answered posts",
)


@router.get(
    # `:path`: a Bluesky post id is an at:// URI and a post link has slashes;
    # sent percent-encoded they decode to `/`, which `{post_id}` never matches.
    "/archive/media/{post_id:path}", response_model=PostMediaAnswer,
    openapi_extra=op("get_post_media", errors=(404, 410, 413, 415)),
)
async def get_archive_media(
    caller: ApiCaller,
    post_id: Annotated[str, Path(min_length=1, max_length=100)],
    connection_id: Annotated[Optional[str], connection_query()] = None,
    media_index: Annotated[Optional[int], Query(
        ge=0, description="Which image of the item's `media_urls`, from 0 (default 0).",
    )] = None,
) -> Response:
    """One image of a saved post, reply or received reply (`post_id`: its
    platform id; `media_index` selects `media_urls`, from 0): the verified
    `media_url` and the image itself (`data_base64`, at most 8 MB). Videos are
    refused `415 unsupported_media_type`."""
    try:
        result = await run_operation(
            "get_post_media", caller, post_id=post_id, connection_id=connection_id, media_index=media_index,
        )
    except Exception as exc:  # noqa: BLE001 — the guard audited it
        return problem_response(exc, caller)
    body = dict(result.structured_content or {})
    body.pop("display_hint", None)  # words for a chat model, not for REST
    image = next((block for block in result.content if getattr(block, "type", None) == "image"), None)
    if image is not None:
        body.update(mime_type=image.mimeType, data_base64=image.data)
    return json_answer({**body, **identity.block(caller)})


@router.get(
    "/replies-to-answer", response_model=RepliesToAnswerAnswer,
    openapi_extra=op("get_replies_to_answer", errors=(404, 409)),
)
async def get_replies_to_answer(
    caller: ApiCaller,
    reply_ids: Annotated[Optional[list[Annotated[str, Field(min_length=1, max_length=100)]]], Query(
        max_length=10,
        description="Up to 10 received replies by id (from `GET /archive/received-replies`); repeat the parameter "
        "for each. Give `reply_ids`, `post_id` or neither (the newest replies).",
    )] = None,
    post_id: Annotated[Optional[str], Query(
        min_length=1, max_length=200,
        description="Only replies under this post of the account (an id or its link).",
    )] = None,
    connection_id: Annotated[Optional[str], _merged_connection_query("one page newest first")] = None,
    unanswered_only: Annotated[Optional[bool], Query(description=_UNANSWERED)] = None,
    days: Annotated[Optional[int], days_query()] = None,
    since: Annotated[Optional[str], since_query()] = None,
    until: Annotated[Optional[str], until_query(" The end is exclusive.")] = None,
    include_low_quality: Annotated[Optional[bool], Query(description=_LOW_QUALITY)] = None,
    under_my_posts_only: Annotated[Optional[bool], Query(description=_UNDER_MINE)] = None,
    limit: Annotated[Optional[int], limit_query(reply_prep_ops.LIST_CAP, reply_prep_ops.LIST_DEFAULT, "replies")] = None,
    examples_per_reply: Annotated[Optional[int], Query(
        description=f"How many of the user's own past replies each item carries as style examples, 0-"
        f"{reply_prep_ops.EXAMPLES_CAP} (default {reply_prep_ops.EXAMPLES_CAP}; 0 = none).",
    )] = None,
    cursor: Annotated[Optional[str], cursor_query(1024)] = None,
    refresh: Annotated[Optional[bool], refresh_query()] = None,
) -> Response:
    """Received replies worth answering, each with the user's own past replies
    closest to it as style examples, ready to draft answers for
    `POST /api/v1/replies`."""
    return await invoke(
        "get_replies_to_answer", caller, reply_ids=reply_ids, post_id=post_id, connection_id=connection_id,
        unanswered_only=unanswered_only, days=days, since=since, until=until,
        include_low_quality=include_low_quality, under_my_posts_only=under_my_posts_only, limit=limit,
        examples_per_reply=examples_per_reply, cursor=cursor, refresh=refresh,
    )
