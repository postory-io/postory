"""``/api/v1/labels`` — the user's post labels (the app's tags): the MCP tools
``list_labels``, ``save_label`` and ``delete_label`` (
``mcp/label_ops.py`` over ``services/post_labels.py``).
The path's ``{label}`` is the tools' ``label``: an id, or a name
(any case). ``POST /drafts`` and ``PATCH /drafts/{post_id}`` put labels on a post
by name.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import idempotent, invoke
from app.mcp import tools_labels  # noqa: F401 — registers the operations
from app.mcp.label_ops import LabelColor
from app.models.post_label import MAX_LABEL_NAME_CHARS

router = public_router("Labels")

LabelPath = Annotated[str, Path(
    max_length=max(36, MAX_LABEL_NAME_CHARS), description="A label's `id` from `GET /labels`, or its name (any case).",
)]

_NAME = f"1 to {MAX_LABEL_NAME_CHARS} characters, unique among the user's labels (any case)."
_COLOR = (
    "A palette token: `idle` gray (the default), `ink` black, `spot` lime, `spot-2` teal, `run` green, `wait` "
    "amber, `block` red, `surface-lavender` purple, `surface-mint` dark green, `surface-sage` gray-green, "
    "`surface-blush` brick."
)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class CreateLabelBody(_Body):
    name: str = Field(..., min_length=1, max_length=MAX_LABEL_NAME_CHARS, description=_NAME)
    color: Optional[LabelColor] = Field(None, description=_COLOR)


class UpdateLabelBody(_Body):
    """Only what is sent changes."""

    name: Optional[str] = Field(None, min_length=1, max_length=MAX_LABEL_NAME_CHARS, description=_NAME)
    color: Optional[LabelColor] = Field(None, description=_COLOR)


class LabelsAnswer(Answer):
    #: Each label: ``id``, ``name``, ``color``, by name.
    labels: list[dict]
    count: int
    #: The palette tokens a label takes.
    colors: list[str]
    default_color: str
    #: How many labels one user may keep.
    limit: int


class LabelAnswer(Answer):
    #: ``id``, ``name``, ``color``.
    label: dict
    #: True when this call made it.
    created: bool


class LabelRemovedAnswer(Answer):
    id: str
    name: str
    color: str
    deleted: bool = True
    #: How many posts carried it (they stay; the label left them).
    removed_from_posts: int


@router.get("/labels", response_model=LabelsAnswer, openapi_extra=op("list_labels"))
async def get_labels(caller: ApiCaller) -> Response:
    """The user's post labels (the app's tags), by name: `id`, `name`, `color`,
    with the palette (`colors`, `default_color`) and `limit`. Free."""
    return await invoke("list_labels", caller)


@router.post(
    "/labels", response_model=LabelAnswer, status_code=201,
    openapi_extra=op("save_label", errors=(409,), idempotent=True),
)
async def post_label(request: Request, caller: ApiCaller, body: CreateLabelBody) -> Response:
    """Create a label (50 at most: `409 label_limit_reached`; a name the user
    already has: `409 label_name_taken` with that label's `label_id`).
    `Idempotency-Key` replays the first answer for 24 hours."""
    async def answer() -> Response:
        return await invoke("save_label", caller, status_code=201, **body.model_dump(exclude_none=True))

    return await idempotent(request, caller, answer)


@router.patch(
    "/labels/{label}", response_model=LabelAnswer, openapi_extra=op("save_label", errors=(404, 409)),
)
async def patch_label(caller: ApiCaller, label: LabelPath, body: UpdateLabelBody) -> Response:
    """Rename and/or recolour a label; only what is sent changes. Unknown:
    `404 not_found` listing the user's `labels`."""
    return await invoke("save_label", caller, label=label, **body.model_dump(exclude_none=True))


@router.delete(
    "/labels/{label}", response_model=LabelRemovedAnswer, openapi_extra=op("delete_label", errors=(404,)),
)
async def remove_label(caller: ApiCaller, label: LabelPath) -> Response:
    """Delete a label: it leaves every post that carried it (`removed_from_posts`
    counts them); the posts stay."""
    return await invoke("delete_label", caller, label=label)
