"""``/api/v1`` post formatting — the MCP ``format_post``.

* ``POST /posts/{post_id}/format`` fixes and formats every text of a draft or scheduled post (each thread
  part, each account's own version) and saves it; a save made meanwhile wins
  (``409 draft_changed``, nothing written or charged).
* ``POST /format`` formats a text and returns it; nothing is saved.

One operation (``mcp/format_ops.py``): the chat card's Format, its rules (the user's
"Fix & Format" skill), its price (the post assistant's 3 credits when something
changed, free when nothing did) and its refusals. ``Idempotency-Key`` replays the first
answer for 24 hours, so a retry is never charged twice.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, op, public_router
from app.api.v1_invoke import idempotent, invoke
from app.edition_text import sold
from app.mcp.draft_inputs import PART_TEXT_CAP
from app.mcp.tools_format import FormatAction
from app.schemas.post_delivery import PublicationPriceResponse
from app.services.llm.local_ai_contracts import AiSource
from app.services.llm.local_ai_access import advertised_source_type, available

router = public_router("Posts")

PostId = Annotated[str, Path(max_length=36)]
_ACTION = (
    "`fix-format` (default: fix typos and grammar and lay the post out), `format` (layout only, every word "
    "kept) or `grammar` (fixes only, layout kept)."
)
_ERRORS = (402, 404, 409, 422)


# Keep held explicit choices valid for the typed disabled refusal without advertising
# an installation-only control to cloud clients.
FormatSource = advertised_source_type() if available() else SkipJsonSchema[AiSource]


class _Body(BaseModel):
    ai_source: FormatSource = Field(
        "api", description="Which AI formats it: `api` (default) or one of this server's local AI sources, such as "
        "`ollama_subscription` for the Ollama models its owner turned on.",
    )
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class FormatDraftBody(_Body):
    action: FormatAction = Field("fix-format", description=_ACTION)


class FormatTextBody(_Body):
    text: str = Field(..., min_length=1, max_length=PART_TEXT_CAP, description="The text to format.")
    action: FormatAction = Field("fix-format", description=_ACTION)


class FormatAnswer(Answer):
    publication_prices: list[PublicationPriceResponse] = Field([], description=sold("", "Always empty on a self-hosted server.") or None)
    action: Optional[str] = None
    changed: Optional[bool] = Field(None, description=f"Whether any text changed{sold(' (false: nothing charged)')}.")
    credits_charged: Optional[float] = Field(None, description=sold("3 when something changed, else 0.", "Always 0 on a self-hosted server."))
    text: Optional[str] = Field(None, description="`POST /format`: the formatted text.")
    post_id: Optional[str] = None
    parts: Optional[list[str]] = Field(None, description="The draft's text, part by part, as saved.")
    versions: Optional[list[dict]] = Field(
        None, description="Each account's own version as saved: `{connection_id, parts}`.",
    )
    url: Optional[str] = Field(None, description="Where the user opens the draft in Postory.")
    kept_over_limit: Optional[int] = Field(
        None, description="Texts left as they were: formatted, they would pass their network's limit.",
    )


@router.post(
    "/posts/{post_id}/format", response_model=FormatAnswer,
    openapi_extra=op("format_post", errors=_ERRORS, idempotent=True),
)
async def format_draft(
    request: Request, caller: ApiCaller, post_id: PostId, body: Optional[FormatDraftBody] = None,
) -> Response:
    """Fix and format a draft or a scheduled post by the user's format rules and save it, as the web
    editor saves it (a scheduled post keeps its time): each thread part (media and waits kept) and each
    account's own version, within the limit of every account that sends it. An archived post is
    `409 conflict`, one being published right now `409 already_publishing`. A save made meanwhile wins:
    `409 draft_changed`[$, nothing charged. `402 credit_limit` carries `buy_url`$]."""

    async def answer() -> Response:
        return await invoke("format_post", caller, post_id=post_id, action=(body or FormatDraftBody()).action, ai_source=(body or FormatDraftBody()).ai_source)

    return await idempotent(request, caller, answer)


@router.post(
    "/format", response_model=FormatAnswer,
    openapi_extra=op("format_post", errors=_ERRORS, idempotent=True),
)
async def format_text(request: Request, caller: ApiCaller, body: FormatTextBody) -> Response:
    """Fix and format a text by the user's format rules and return it; nothing is saved.[$
    `402 credit_limit` carries `buy_url`.$]"""

    async def answer() -> Response:
        return await invoke("format_post", caller, text=body.text, action=body.action, ai_source=body.ai_source)

    return await idempotent(request, caller, answer)
