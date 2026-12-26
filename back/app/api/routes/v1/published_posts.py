"""``/api/v1`` acts on a post that went out — the app's menu on a sent post,
one operation each (``mcp/published_post_ops``):

* ``POST /posts/{post_id}/edit-on-network`` — the MCP ``edit_published_post``:
  part 1's text of one live delivery, replaced on its network, then in Postory;
* ``POST /posts/{post_id}/comment-on-network`` — the MCP ``comment_on_published_post``:
  a comment under part 1, now or later;
* ``POST /posts/{post_id}/delete-from-network`` — the REST-only operation
  ``delete_published_post``: the named deliveries deleted from their networks,
  newest part first, for good. A permanent delete is the user's own act: the
  API may, MCP and the Postory Agent may not.

Removing a dead delivery from the calendar is ``deliveries_write``'s
``POST /deliveries/{scheduled_post_id}/remove``.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, Optional
from uuid import UUID

import anyio.to_thread
from fastapi import Path, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import api_operation, invoke
from app.mcp import networks
from app.mcp.auth import resolve_caller
from app.mcp.common import parse_uuid
from app.mcp.ratelimit import RateClass
from app.mcp.registry import SCOPE_PUBLISH, ToolClass
from app.mcp.tools_removal import post_target

router = public_router("Posts")

PostId = Annotated[str, Path(max_length=36)]
IdList = Annotated[list[UUID], Field(max_length=50)]


def _ids(values: Optional[list[str]], name: str) -> list[UUID]:
    return [parse_uuid(str(value), name) for value in values or []]


@api_operation(
    scope=SCOPE_PUBLISH, tool_class=ToolClass.PUBLISH, rate_class=RateClass.DELETE,
    title="Delete a published post from its network", destructive=True,
    # Newest part first, one network call each; every part is recorded as it goes.
    timeout_s=120.0, extract_targets=post_target,
)
async def delete_published_post(
    post_id: str, delivery_ids: Optional[list[str]] = None, connection_ids: Optional[list[str]] = None,
) -> dict:
    """The body of ``POST /api/v1/posts/{post_id}/delete-from-network``; never
    an MCP tool."""
    from app.mcp import published_post_ops

    caller = resolve_caller()
    return await anyio.to_thread.run_sync(
        published_post_ops.delete_from_network, caller, parse_uuid(post_id, "post_id"),
        _ids(delivery_ids, "delivery_ids"), _ids(connection_ids, "connection_ids"),
    )


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class EditOnNetworkBody(_Body):
    text: str = Field(
        ..., min_length=1, max_length=70000,
        description="Part 1's new text; the network's own length limit applies.",
    )
    delivery_id: Optional[UUID] = Field(
        None,
        description="The delivery to edit: an item's `id` from `GET /deliveries/published`. Omitted: the post's "
        "one delivery that takes an edit (`409 delivery_choice_required` lists them when there are several).",
    )


class CommentOnNetworkBody(_Body):
    text: str = Field(
        ..., min_length=1, max_length=70000, description="The comment; the network's own length limit applies.",
    )
    delay_seconds: Optional[int] = Field(
        None, ge=0, le=7200, description="Seconds from now until it goes out: 60 to 7200. Omitted or 0: at once.",
    )
    delivery_ids: IdList = Field(
        default_factory=list,
        description="The deliveries to comment on: items' `id` from `GET /deliveries/published`. Omitted: every "
        "account the post is live on.",
    )


class DeleteFromNetworkBody(_Body):
    delivery_ids: IdList = Field(
        default_factory=list,
        description="The deliveries to delete: items' `id` from `GET /deliveries/published`.",
    )
    connection_ids: IdList = Field(
        default_factory=list,
        description="Or whole accounts: every delivery of the post on these accounts. Ignored when "
        "`delivery_ids` is given.",
    )

    @model_validator(mode="after")
    def _names_something(self) -> "DeleteFromNetworkBody":
        if not self.delivery_ids and not self.connection_ids:
            raise ValueError("Name delivery_ids or connection_ids.")
        return self


class EditedAnswer(Answer):
    status: Optional[Literal["edited"]] = None
    post_id: Optional[str] = None
    delivery_id: Optional[str] = None
    connection_id: Optional[str] = None
    network: Optional[str] = None
    handle: Optional[str] = None
    permalink: Optional[str] = None
    post_url: Optional[str] = Field(None, description="Where the user opens the post in Postory.")


class AddedComment(BaseModel):
    model_config = ConfigDict(extra="allow")

    delivery_id: str
    connection_id: Optional[str] = None
    network: str
    handle: Optional[str] = None
    goes_out_at: str = Field(description="When the comment goes out.")


class SkippedComment(BaseModel):
    model_config = ConfigDict(extra="allow")

    delivery_id: str
    connection_id: Optional[str] = None
    network: str
    handle: Optional[str] = None
    code: str = Field(description="Why this account takes no comment now, as a code.")
    reason: str


class CommentedAnswer(Answer):
    status: Optional[Literal["queued"]] = None
    post_id: Optional[str] = None
    added: list[AddedComment] = Field(description="The accounts the comment is queued on.")
    skipped: list[SkippedComment] = Field(description="The accounts that take none now, each with its reason.")
    post_url: Optional[str] = Field(None, description="Where the user opens the post in Postory.")


class NetworkDelivery(BaseModel):
    """One delivery of the post, as the app's delete dialog reads it."""

    model_config = ConfigDict(extra="allow")

    delivery_kind: Literal["scheduled", "direct"]
    delivery_id: str
    connection_id: Optional[str] = None
    platform: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    capability: str = Field(
        description="Whether this account may delete there: `available`, or why not (`not_available_yet`, "
        "`reconnect_required`, `unsupported`).",
    )
    status: Literal["published", "partly_deleted", "deleted", "in_flight"]
    parts_total: int
    parts_deleted: int
    failure_code: Optional[str] = Field(
        None, description="Why the last attempt stopped (`auth`, `rate_limited`, `forbidden`, `not_deleted`, "
        "`platform_error`); the parts before it stay live and a retry resumes there.",
    )


class DeletedFromNetworkAnswer(Answer):
    post_id: Optional[str] = None
    deliveries: list[NetworkDelivery] = Field(description="Every delivery of the post after the attempt.")
    not_deleted: list[str] = Field(
        description="The named deliveries still not deleted (see each one's `capability`, `status` and "
        "`failure_code`).",
    )


@router.post(
    "/posts/{post_id}/edit-on-network", response_model=EditedAnswer,
    openapi_extra=op("edit_published_post", errors=(404, 409, 422)),
)
@networks.doc
async def post_edit_on_network(caller: ApiCaller, post_id: PostId, body: EditOnNetworkBody) -> Response:
    """Replace part 1's text of a post that went out, on its network, then
    Postory's copy. The live public post changes at once. Free. Networks that
    take it: {networks_with:edit_published}. `409 not_editable`: no delivery
    takes one now, each says why (`reason`)."""
    return await invoke(
        "edit_published_post", caller, post_id=post_id, text=body.text,
        delivery_id=str(body.delivery_id) if body.delivery_id else None,
    )


@router.post(
    "/posts/{post_id}/comment-on-network", response_model=CommentedAnswer,
    openapi_extra=op("comment_on_published_post", errors=(404, 409, 422)),
)
@networks.doc
async def post_comment_on_network(caller: ApiCaller, post_id: PostId, body: CommentOnNetworkBody) -> Response:
    """Add the account's own comment under a post that went out, now or up to two
    hours later. Networks that take it: {networks_with:first_comment}.[$ On X it
    counts as one post of the plan.$] `409 comment_not_possible`: no delivery takes
    one now, each says why (`reason`)."""
    return await invoke(
        "comment_on_published_post", caller, post_id=post_id, text=body.text, delay_seconds=body.delay_seconds,
        delivery_ids=[str(i) for i in body.delivery_ids] or None,
    )


@router.post(
    "/posts/{post_id}/delete-from-network", response_model=DeletedFromNetworkAnswer,
    openapi_extra=op("delete_published_post", errors=(404,)),
)
async def post_delete_from_network(caller: ApiCaller, post_id: PostId, body: DeleteFromNetworkBody) -> Response:
    """Delete a post that went out from its network, permanently: the named
    deliveries, newest part first. A delivery its account may not delete
    (`capability`), still sending, or already deleted is left as it is;
    `not_deleted` names those. Postory keeps its record of the post."""
    fields: dict[str, Any] = {"post_id": post_id}
    if body.delivery_ids:
        fields["delivery_ids"] = [str(i) for i in body.delivery_ids]
    else:
        fields["connection_ids"] = [str(i) for i in body.connection_ids]
    return await invoke("delete_published_post", caller, **fields)
