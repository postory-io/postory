"""``/api/v1/instructions`` — the user's AI instructions (Settings → AI instructions
and each account's page): the MCP tools ``get_instructions`` and
``update_instructions`` (``mcp/instructions_ops.py``).
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import invoke
from app.edition_text import sold
from app.schemas.connectors import MAX_VOICE_PROFILE_CHARS
from app.schemas.creator_settings import MAX_INSTRUCTIONS_CHARS

router = public_router("Instructions")

Text = Annotated[Optional[str], Field(default=None, max_length=MAX_INSTRUCTIONS_CHARS)]
_TEXT = f"REPLACES that whole text (`\"\"` clears it), up to {MAX_INSTRUCTIONS_CHARS:,} characters; turns nothing on or off."


class UpdateInstructionsBody(BaseModel):
    """Only what is sent changes."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    writer: Text = Field(None, description="How Postory writes posts. " + _TEXT)
    writer_enabled: Optional[bool] = Field(None, description="Whether the writer instructions apply.")
    assistant: Text = Field(None, description="How Postory's chat answers. " + _TEXT)
    assistant_enabled: Optional[bool] = Field(None, description="Whether the assistant instructions apply.")
    connection_id: Annotated[Optional[str], Field(max_length=36)] = Field(
        None, description="The account the account fields below change (`GET /accounts`).",
    )
    account_instructions: Text = Field(None, description="That account's own writer instructions. " + _TEXT)
    use_writing_profile: Optional[bool] = Field(
        None,
        description=f"Fit that account's drafts to its writing profile (its page's switch). On needs "
        f"{sold('a plan with it (`403 plan_required`) and ')}a ready profile (`409 writing_profile_not_ready`, with `settings_url`).",
    )
    bio: Text = Field(
        None, description="That account's About you, private context for drafts (up to "
        f"{MAX_INSTRUCTIONS_CHARS:,} characters): the user's own; `\"\"` returns it to the bio Postory reads.",
    )
    writing_profile: Annotated[Optional[str], Field(default=None, max_length=MAX_VOICE_PROFILE_CHARS)] = Field(
        None, description=f"That account's writing profile text (up to {MAX_VOICE_PROFILE_CHARS:,} characters): "
        "the user's own; `\"\"` returns it to the profile Postory builds from the posts.",
    )
    posting_language: Annotated[Optional[str], Field(default=None, max_length=64)] = Field(
        None, description="The language that account's new posts are written in (`Spanish`); `\"\"` reads it "
        "from the posts again.",
    )


class InstructionsAnswer(Answer):
    #: ``{text, enabled}``: how Postory writes posts.
    writer: dict[str, Any]
    #: ``{text, enabled}``: how Postory's chat answers.
    assistant: dict[str, Any]
    #: Per account: ``connection_id``, ``platform``, ``handle``, ``label``,
    #: ``instructions``, ``use_writing_profile``, ``writing_profile_ready``,
    #: ``bio`` and ``writing_profile`` (``{text, source}``: ``user`` or ``auto``),
    #: ``posting_language`` (``{language, source}``: ``user``, ``posts`` or null,
    #: not read yet; ``reading: true`` when this call started reading it).
    accounts: list[dict[str, Any]]
    #: Settings → AI instructions in Postory.
    settings_url: Optional[str] = None
    #: ``PATCH``: the fields this call changed (none: everything was already so).
    changed: Optional[list[str]] = None


@router.get("/instructions", response_model=InstructionsAnswer, openapi_extra=op("get_instructions"))
async def get_instructions(caller: ApiCaller) -> Response:
    """The user's saved AI instructions, as Settings → AI instructions and each
    account's page hold them: `writer` and `assistant` (`{text, enabled}`) and per
    account its own `instructions`, `use_writing_profile`,
    `writing_profile_ready`, `bio`, `writing_profile` and `posting_language`. Free."""
    return await invoke("get_instructions", caller)


@router.patch(
    "/instructions", response_model=InstructionsAnswer,
    openapi_extra=op("update_instructions", errors=(404, 409, 422)),
)
async def patch_instructions(caller: ApiCaller, body: UpdateInstructionsBody) -> Response:
    """Change the AI instructions; only what is sent changes. Every check runs
    first: a refused request changes nothing, and a value already so is a
    success. Answers the settings, with `changed`."""
    return await invoke("update_instructions", caller, **body.model_dump(exclude_none=True))
