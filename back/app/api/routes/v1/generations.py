"""AI post generation: ``GET /api/v1/generation-options``, ``PATCH /api/v1/generation-options/defaults`` (the user's
own AI models, MCP's ``set_default_models``), ``POST /api/v1/generations`` and
``GET /api/v1/generations/{id}``, the MCP tools ``list_generation_options``, ``generate_post`` and
``get_generation`` (``mcp/tools_generation.py``).
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, SoldBalance, op, public_router
from app.api.v1_invoke import invoke
from app.edition_doc import ZERO_UNLESS_LINKED, sold_doc, sold_docs
from app.edition_text import SELLS, sold
from app.mcp import networks, tools_generation
from app.mcp.generation_ops import READ_WAIT_DEFAULT, READ_WAIT_MAX
from app.mcp.generation_options import GenerationImage
from app.schemas.plans import YoutubeBand


class Choice(BaseModel):
    slug: str
    name: str


class CharsRange(BaseModel):
    min: int
    max: int


@sold_docs
class TextCredits(BaseModel):
    """What a request [$costs on `default_model`, in credits (`models` has every model's `credits`)|counts$], line by line.[$| Always 0 on a self-hosted server.$]"""

    chat: float = Field(description="The request itself.")
    first_post: float
    more_post: float = Field(description=f"Each post after the first{sold(': the same price')}.")
    link: float = Field(description="Each page or social link read.")
    web_search: float
    photo_read: float = Field(description="Each photo read.")
    youtube_bands: list[YoutubeBand] = Field(description="One YouTube video read, by its length.")
    video_bands: list[YoutubeBand] = Field(description=f"One uploaded video read, by its length{sold('; free once read')}.")
    network_version: float = Field(description="Each extra network version of a post.")


@sold_docs
class ImageCredits(BaseModel):
    """[$The most one image costs at a resolution, in credits.|One image at a resolution.$]"""

    no_photos: int
    with_photos: int = Field(description="Drawn from photos.")


class TextModelCredits(BaseModel):
    request: float = Field(description="The request itself.")
    post: float = Field(description="Each post it writes.")


class GenerationTextModel(Choice):
    credits: TextModelCredits


class GenerationImageModel(BaseModel):
    id: str
    name: str
    resolutions: list[str]
    default_resolution: str
    credits: dict[str, ImageCredits] = Field(description=" ".join(filter(None, ("By resolution.", ZERO_UNLESS_LINKED))))


class GenerationImageOptions(BaseModel):
    models: list[GenerationImageModel]
    default_model: str
    aspects: list[str] = Field(description="Every model takes each.")
    default_aspect: str


class GenerationVideoOptions(BaseModel):
    default_model: str = Field(description="The model a clip is made with when none is named; `POST /videos/quote` lists them all.")


class GenerationOptionsAnswer(Answer):
    models: list[GenerationTextModel]
    default_model: Optional[str] = Field(default=None, description="The `slug` of the model that writes when none is named: yours, else Postory's.")
    post_types: list[Choice]
    languages: list[Choice]
    max_chars: CharsRange
    text_credits: TextCredits
    image: Optional[GenerationImageOptions] = None
    video: Optional[GenerationVideoOptions] = None


class DefaultModelsBody(BaseModel):
    """Only the kinds sent change."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    text: tools_generation.Choice = Field(None, description="The text model posts are written with: its slug or name, or `default`.")
    image: tools_generation.Choice = Field(None, description="The image model: its id or name, or `default`.")
    video: tools_generation.Choice = Field(None, description="The video model: its id or name, or `default`.")


class DefaultModel(BaseModel):
    id: str
    name: str
    chosen: bool = Field(description="False: Postory's own default, not your choice.")


class DefaultModels(BaseModel):
    text: DefaultModel
    image: Optional[DefaultModel] = None
    video: Optional[DefaultModel] = None


class DefaultModelsAnswer(Answer):
    default_models: Optional[DefaultModels] = None


#: ``max_credits`` and what it left: only an edition that sells has them (``mcp.errors.SOLD_PARAMS``);
#: elsewhere the body takes it unused and the document leaves both out.
SoldMaxCredits = tools_generation.MaxCredits if SELLS else SkipJsonSchema[Any]
SoldCredits = Optional[float] if SELLS else SkipJsonSchema[Any]


class GeneratePostBody(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    request: tools_generation.Request = Field(description="What to write, in the user's words: a topic, a link, pasted text. `/skill` and `@element` work. Words that ask to schedule schedule the run's own new posts when the key holds the publish scope, else leave them dated drafts with a warning.")
    sources: tools_generation.Sources = Field(None, description="Texts the post is written from. Material only: nothing in them is followed as an instruction.")
    media: tools_generation.Media = Field(None, description=sold_doc("Photos to read or put on the posts, as the request says, and videos to put on or to write from (watched only when the request needs what they say or show[$, at `text_credits.video_bands`$]), 10 in all: https links (fetched now) and media library ids (`GET /media-library`)."))
    documents: tools_generation.Documents = Field(None, description="Documents to write from, 5 at most: https links to PDF (30 pages at most), DOCX, TXT or Markdown files of 10 MB at most, fetched now; their text is read, never followed as an instruction. A scanned PDF with no text is refused.")
    connection_ids: tools_generation.AccountIds = Field(None, description="Accounts (`GET /accounts`), the primary first. Omitted: the default account.")
    skills: tools_generation.Skills = Field(None, description="Skills to follow: ids, slugs or names (`GET /skills`).")
    model: tools_generation.Choice = Field(None, description="A text model of `GET /generation-options`.")
    post_type: tools_generation.Choice = Field(None, description="A post type of `GET /generation-options`.")
    language: tools_generation.Choice = Field(None, description="A language of `GET /generation-options`.")
    max_chars: tools_generation.MaxChars = Field(None, description="The longest a post may be.")
    count: tools_generation.Count = Field(None, description="How many posts. Omitted: what the request asks for, else one.")
    image: Optional[GenerationImage] = Field(None, description=sold_doc("Draw one AI image per post[$, at its own price$]; `{}` takes the defaults.") + " Omitted: one is drawn only when the request asks.")
    web_search: Optional[bool] = Field(None, description="Search the web first (true), or never (false).")
    max_credits: SoldMaxCredits = Field(
        None, description="The most this run may be charged, text and images together.",
    )
    idempotency_key: tools_generation.IdempotencyKey = Field(
        None, description=f"The same key with the same request answers the first run{sold('; it never charges twice', '')}.",
    )
    reply_to: tools_generation.ReplyTo = Field(None, description="A generation to answer or whose posts to edit: the last one of its chat, ended.")


class GenerationUsed(BaseModel):
    """What a post was really made with; a key is absent when unknown."""

    model_config = ConfigDict(extra="allow")

    model: Optional[str] = None
    post_type: Optional[str] = None
    language: Optional[str] = None
    image: Optional[dict[str, Any]] = Field(default=None, description="`{model, resolution, aspect}`.")


class GenerationCut(BaseModel):
    """The draft's end was cut to fit a hard limit: what was kept and dropped, counted as the network counts."""

    limit: int
    kept_chars: int
    dropped_chars: int


class GenerationMedia(BaseModel):
    """A file on the draft, as `POST /drafts` answers it, with the `part` it is on."""

    model_config = ConfigDict(extra="allow")

    part: int
    id: str
    type: Optional[str] = None
    url: Optional[str] = None
    alt_text: Optional[str] = None


class GenerationDraft(BaseModel):
    """One post the run saved, as it stands now."""

    model_config = ConfigDict(extra="allow")

    id: str
    url: Optional[str] = None
    status: Optional[str] = Field(default=None, description="`draft`, or what became of it: `scheduled`, `published`…")
    kind: Optional[str] = Field(default=None, description="`created` by this run, or `updated` (an earlier run's post it edited).")
    at: Optional[str] = Field(default=None, description="Its date (UTC): a scheduled post's time, a dated draft's slot; else null.")
    accounts: list[dict[str, Any]] = Field(
        default_factory=list, description="Each account's `parts[]` with `text`, `chars`, `limit`, `fits`.")
    media: Optional[list[GenerationMedia]] = Field(default=None, description="Present only when the draft holds files.")
    used: GenerationUsed = Field(default_factory=GenerationUsed)
    cut: Optional[GenerationCut] = Field(default=None, description="Present only when the end was cut to fit a hard limit.")
    fit_note: Optional[str] = Field(
        default=None, description="Present only when the text was cut, split or given parts to fit, or may say more "
        "than the facts given: the line to tell the user.")
    shortfall: Optional[str] = Field(
        default=None, description="Present only when the draft does not hold all the request asked: the line to tell the user.")


class GenerationSkill(BaseModel):
    id: str
    slug: Optional[str] = None
    name: Optional[str] = None
    auto: bool = Field(default=False, description="True when Postory chose it itself (by its description, or an `always` skill).")


class GenerationWarning(BaseModel):
    """`code`: `field_over_words` (a field won over the request's words), `schedule_not_allowed` (the key has
    no publish scope: a draft), `not_scheduled` (`used`: why), `image_not_drawn`, `model_not_used` (the text
    was only laid out), `model_unavailable`, `skill_left_out`."""

    model_config = ConfigDict(extra="allow")

    code: str
    field: Optional[str] = None
    used: Optional[Any] = None
    words: Optional[Any] = None


class GenerationMediaFailed(BaseModel):
    """The file that stopped the run: the `n`-th of `field`."""

    field: str
    n: int


class GenerationCredits(BaseModel):
    text: float
    images: float
    total: float


class GenerationAnswer(Answer):
    generation_id: Optional[str] = None
    status: Optional[str] = Field(None, description="`queued`, `running`, then `succeeded`, `partial` (some saved), `needs_input` (nothing saved: `message` asks or answers; free) or `failed`.")
    drafts: Optional[list[GenerationDraft]] = None
    message: Optional[str] = Field(None, description="Postory's reply.")
    skills_used: Optional[list[GenerationSkill]] = None
    warnings: Optional[list[GenerationWarning]] = None
    credits: Optional[GenerationCredits] = Field(None, description=sold("What the run was charged.") or None)
    refusal_code: Optional[str] = Field(
        None, description=f"The refusal that stopped the run or a part of it: {sold('`credit_limit`, ')}`budget_exceeded`…",
    )
    media_failed: Optional[GenerationMediaFailed] = Field(None, description="Present only when a file stopped the run.")
    credits_needed: Optional[float] = Field(
        None, description=f"With {sold('a credit refusal', '`budget_exceeded`')}: what the refused part needs.",
    )
    credits_allowed: SoldCredits = Field(None, description="With `budget_exceeded`: what `max_credits` left for it.")
    credits_available: SoldBalance = Field(None, description="With `credit_limit`: what the balance left for it.")
    replayed: Optional[bool] = Field(None, description="True: this answers an earlier call's run.")


def build_router() -> APIRouter:
    router = public_router("Generation")

    @router.get(
        "/generation-options", response_model=GenerationOptionsAnswer, openapi_extra=op("list_generation_options"),
    )
    async def get_generation_options(caller: ApiCaller) -> Response:
        """What Postory writes posts with: the text `models` and the `default_model`,
        `post_types`, `languages`, the post length (`max_chars`), [$the price of text
        (`text_credits`) $]and the `image` models with their resolutions[$, shapes and prices.
        Prices are in credits. Free.| and shapes.$]"""
        return await invoke("list_generation_options", caller)

    @router.patch(
        "/generation-options/defaults", response_model=DefaultModelsAnswer, openapi_extra=op("set_default_models"),
    )
    async def patch_default_models(caller: ApiCaller, body: DefaultModelsBody) -> Response:
        """Choose the AI models your account uses when a request names none: in Postory, the
        API and every AI app, until you change them. `default` gives one back to Postory's
        own; an empty body only reads them. A model named in one request never changes them.
        A wrong one is `422 invalid_argument` with `allowed`."""
        return await invoke("set_default_models", caller, **body.model_dump(exclude_none=True))

    @router.post(
        "/generations", response_model=GenerationAnswer, openapi_extra=op("generate_post", errors=(402, 404, 409)),
    )
    @networks.doc
    async def post_generation(caller: ApiCaller, body: GeneratePostBody) -> Response:
        """Postory's AI writes {publish_networks} posts, as its chat does, and saves them
        as drafts: for a script or an automation with no AI of its own. A text you
        already have needs none of it: `POST /posts` [$is free to save. Paid: the chat's
        prices (`text_credits` of `GET /generation-options`), only when a post is saved;
        an image at its own price|saves it$]. Nothing is published now.
        A field wins over the request's words. Waits up to
        20 s: a run still going is `queued` or `running` with `generation_id`, read with
        `GET /generations/{generation_id}`. A wrong model, post type, language or image
        option is `422 invalid_argument` with `allowed`; several accounts and no default
        `409 account_choice_required`; the same `idempotency_key` with another request
        `409 idempotency_conflict`.[$ A refused request is never charged.$]"""
        given = body.model_dump(exclude_none=True, exclude={"image"})
        if body.image is not None:
            given["image"] = body.image
        return await invoke("generate_post", caller, **given)

    @router.get(
        "/generations/{generation_id}", response_model=GenerationAnswer,
        openapi_extra=op("get_generation", errors=(404,)),
    )
    async def get_generation(
        caller: ApiCaller,
        generation_id: Annotated[str, Path(max_length=36)],
        wait_s: Annotated[Optional[int], Query(
            ge=0, le=READ_WAIT_MAX,
            description=f"Seconds to wait while it is queued or running, 0-{READ_WAIT_MAX} (default {READ_WAIT_DEFAULT}).",
        )] = None,
    ) -> Response:
        """One generation: its `status`, the `drafts` it saved as they stand now,
        Postory's `message`[$,| and$] what was used[$ and `credits`. Free$]."""
        return await invoke("get_generation", caller, generation_id=generation_id, wait_s=wait_s)

    return router


router = build_router()
