"""``/api/v1/sets`` — the user's Sets, saved starting points for a new post:
the MCP tools ``list_sets``, ``save_set`` and ``delete_set`` (``mcp/set_ops.py``
over ``services/post_sets.py``). The path's ``{set}``
is the tools' ``set``: an id, or a name (any case). ``POST /drafts`` and
``POST /posts`` start a draft from one with ``set``.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import idempotent, invoke
from app.api.routes.v1.drafts_write import FirstComment, LabelNames, NetworkSettings
from app.mcp import tools_sets  # noqa: F401 — registers the operations
from app.mcp.draft_inputs import MAX_DRAFT_ACCOUNTS, PART_TEXT_CAP, AccountId, PartDelay
from app.models.post_label import MAX_LABELS_PER_POST
from app.models.post_set import MAX_SET_NAME_CHARS
from app.services.post_delivery_validation import MAX_PARTS

router = public_router("Sets")

SetPath = Annotated[str, Path(
    max_length=max(36, MAX_SET_NAME_CHARS), description="A set's `id` from `GET /sets`, or its name (any case).",
)]

_NAME = f"1 to {MAX_SET_NAME_CHARS} characters, unique among the user's sets (any case)."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class _SetFields(_Body):
    """A set's own fields, for one made or changed without a draft."""

    connection_ids: Annotated[
        Optional[list[AccountId]], Field(default=None, min_length=1, max_length=MAX_DRAFT_ACCOUNTS)
    ] = Field(None, description=f"The set's accounts (`GET /accounts`), the first primary; at most {MAX_DRAFT_ACCOUNTS}. "
              "Replaces the whole list.")
    network_settings: NetworkSettings = Field(
        None, description="Each account's post settings, `{connection_id: {field: value}}` (`GET /platform-rules`); "
        "only the fields sent change, `null` clears one.",
    )
    parts: Annotated[
        Optional[list[Annotated[str, Field(max_length=PART_TEXT_CAP)]]], Field(default=None, max_length=MAX_PARTS)
    ] = Field(None, description="The starter text, one string a part; `[]` clears it.")
    first_comment: FirstComment = Field(None, description='The first comment; `""` clears it.')
    first_comment_delay_seconds: PartDelay = Field(None, description="Its wait after the post: 0, or 60 to 7200.")
    labels: LabelNames = Field(None, description=f"Label names, at most {MAX_LABELS_PER_POST}; `[]` clears them.")


class CreateSetBody(_SetFields):
    post_id: Optional[str] = Field(
        None, max_length=36,
        description="The draft whose setup the set saves (`post_id`), alone with `name`. Or leave it out and send "
        "`connection_ids` and any other field.",
    )
    name: str = Field(..., min_length=1, max_length=MAX_SET_NAME_CHARS, description=_NAME)
    replace: Optional[bool] = Field(
        None, description="`true` overwrites your set of this name; otherwise `409 set_name_taken` with its `set_id`.",
    )


class UpdateSetBody(_SetFields):
    name: Optional[str] = Field(None, min_length=1, max_length=MAX_SET_NAME_CHARS, description=_NAME)


class SetsAnswer(Answer):
    #: Each set: ``id``, ``name``, ``accounts`` and its setup, by name.
    sets: list[dict]
    count: int
    #: How many sets one user may keep.
    limit: int


class SetAnswer(Answer):
    #: ``id``, ``name``, ``accounts`` and its setup.
    set: dict
    #: True when this call made it.
    created: bool


class SetRemovedAnswer(Answer):
    id: str
    name: str
    deleted: bool = True


@router.get("/sets", response_model=SetsAnswer, openapi_extra=op("list_sets"))
async def get_sets(caller: ApiCaller) -> Response:
    """Your sets by name: `id`, `name`, `accounts` (`connected: false`: left
    out when the set is used) and the setup each starts a post with. Free."""
    return await invoke("list_sets", caller)


@router.post("/sets", response_model=SetAnswer, status_code=201, openapi_extra=op(
    "save_set", errors=(404, 409, 422), idempotent=True,
))
async def post_set(request: Request, caller: ApiCaller, body: CreateSetBody) -> Response:
    """Make a set: from a draft (`post_id`: its accounts in order, each
    account's post settings, its text, first comment, labels and Auto-plug),
    or from the fields you send, `connection_ids` first. Never media or a time. 50 at most (`409 set_limit_reached`); 10 accounts at most
    (`422 set_too_many_accounts`)."""
    async def answer() -> Response:
        return await invoke("save_set", caller, status_code=201, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.patch("/sets/{set}", response_model=SetAnswer, openapi_extra=op("save_set", errors=(404, 409, 422)))
async def patch_set(caller: ApiCaller, set: SetPath, body: UpdateSetBody) -> Response:
    """Rename a set or change its fields: only what you send changes. Unknown:
    `404 not_found` listing your `sets`."""
    return await invoke("save_set", caller, set=set, **body.model_dump(exclude_unset=True))


@router.delete("/sets/{set}", response_model=SetRemovedAnswer, openapi_extra=op("delete_set", errors=(404,)))
async def remove_set(caller: ApiCaller, set: SetPath) -> Response:
    """Delete a set; posts made from it stay."""
    return await invoke("delete_set", caller, set=set)
