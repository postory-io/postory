"""``/api/v1/images`` — AI images: the MCP ``generate_image`` and
``get_image_generation``, the same quote → yes → start as imports.

* ``POST /images/quote`` prices one image and checks it can start (the draft
  part's media rule, the folder, the balance); its single-use
  ``confirmation_token`` (10 minutes) is for ``POST /images`` after the user's
  yes. Nothing is made or charged.
* ``POST /images`` starts it with that token and waits up to ~20 s; one still
  drawing answers ``pending``, and ``GET /images/{generation_id}`` follows it.

* ``POST /images/background`` puts an image on a background: drawn by code, free, at once
  (``put_image_on_background``).

The charge is what the model cost plus 50%, never more than the quoted
``price_credits``, and only for an image that was stored
(``services/images/jobs.run_generation``). Answers carry ids, a URL and the
size, never the image's bytes.
"""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.api_key_auth import ApiCaller
from app.api.routes.v1._common import Answer, SoldBalance, op, public_router
from app.api.v1_invoke import invoke, problem_response
from app.edition_doc import ZERO_UNLESS_LINKED, sold_doc
from app.edition_text import sold
from app.mcp.errors import McpFailure
from app.mcp.skill_ops import require_ref
from app.mcp.tools_media import MAX_PARTS
from app.mcp.tools_images import READ_WAIT_MAX, Aspect, ImageModelId, Resolution
from app.schemas.backdrop import BackdropSettings
from app.services.images.models import PROMPT_MAX

router = public_router("Images")


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ImageQuoteBody(_Body):
    prompt: str = Field(..., min_length=1, max_length=PROMPT_MAX, description="What the image shows. `@slug` of an element (`GET /elements`) puts its text in and draws from its images" + sold("; the price counts them") + ".")
    model: Optional[ImageModelId] = Field(None, description="The image model (default: yours, `PATCH /generation-options/defaults`, else Nano Banana 3); `models` in the quote lists each" + sold(" with its prices") + ".")
    aspect_ratio: Optional[Aspect] = Field(None, description="Default 4:5, or the shape `skill` draws in (Create character: 16:9).")
    resolution: Optional[Resolution] = Field(None, description="Default the model's own; not every model draws every tier.")
    post_id: Optional[str] = Field(None, max_length=36, description="Put the image on this draft (`part`, default 1). Omitted: the media library.")
    part: Optional[int] = Field(None, ge=1, le=MAX_PARTS, description="The draft's 1-based thread part, with `post_id`.")
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name), without `post_id`. Omitted: no folder.")
    skill: Optional[str] = Field(None, max_length=65, description="A general or image skill's id or slug (`GET /skills`): the image follows its instructions." + sold(" Same price."))
    write_prompt: Optional[bool] = Field(None, description="With `post_id`: Postory writes the image prompt from `prompt` and the draft's text (\"a fitting image for this post\" works). Default: `prompt` is drawn as sent." + sold(" Same price."))
    variants: Optional[int] = Field(None, ge=1, le=4, description=sold_doc("Takes of this prompt to compare (default 1): each its own image[$ at the same price, `price_credits` all of them$]; the start answers `variant_ids`.") + " On a draft they are all added to the part.")
    images: Optional[list[Annotated[str, Field(max_length=36)]]] = Field(None, max_length=3, description="Ids of the user's images to change (a library `asset_id` or a draft's `media_id`): \"make it darker\", \"put them on a beach\". Up to 3 with the elements' images" + sold("; priced with them") + ".")
    example_images: Optional[list[Annotated[str, Field(max_length=36)]]] = Field(None, max_length=3, description="Ids of images whose look and layout it copies, keeping none of their subject.")


class StartImageBody(_Body):
    confirmation_token: str = Field(..., max_length=128, description="The quote's single-use token, after the user's yes.")


class ImageAnswer(Answer):
    status: Optional[str] = Field(None, description="`quote`, then `succeeded`, `pending` or `failed`.")
    generation_id: Optional[str] = None
    price_credits: Optional[float] = Field(None, description=sold("The quoted price: the most the image can be charged.", ZERO_UNLESS_LINKED))
    balance_credits: SoldBalance = Field(None, description="Spendable credits (quote only; absent = unlimited).")
    credits_charged: Optional[float] = Field(None, description=ZERO_UNLESS_LINKED)
    confirmation_token: Optional[str] = None
    destination: Optional[dict[str, Any]] = Field(None, description="`{type: draft, post_id, part, url}` or `{type: library, folder?, url}`.")
    image: Optional[dict[str, Any]] = Field(None, description="On success: `media_id` (a draft's), `asset_id` (library file), `url`, `width`, `height`.")
    error_code: Optional[str] = None
    save_as: Optional[str] = Field(None, description="`character` or `location`: drawn by the Create character or Create location skill; offer to save it as that Element (`POST /elements`).")
    saved_element: Optional[dict[str, Any]] = Field(None, description="`{id, slug, name}`: the Element a sheet (`save_as`) is saved as already; absent = not saved.")
    reference_images: Optional[int] = Field(None, description="Elements images the picture is drawn from (quote only; absent = none).")
    unavailable_elements: Optional[list[str]] = Field(None, description="Slugs the prompt names whose image is gone: only their words count (quote only).")
    variants: Optional[int] = Field(None, description="Takes quoted, when more than one (quote only).")
    price_each_credits: Optional[float] = Field(None, description=sold("One take's price, when `variants` (quote only).") or None)
    variant_ids: Optional[list[str]] = Field(None, description="Every take's `generation_id`, this one first, when more than one (the start): follow each with `GET /images/{generation_id}`.")


@router.post(
    "/images/quote", response_model=ImageAnswer,
    openapi_extra=op("generate_image", errors=(402, 404, 409)),
)
async def post_image_quote(caller: ApiCaller, body: ImageQuoteBody) -> Response:
    """[$Price an AI image and check|Check an AI image and see$] it can start; the answer's single-use
    `confirmation_token` is for `POST /images` after the user's yes. Nothing is
    made[$ or charged. `credit_limit` (402) carries `buy_url`$]."""
    try:
        require_ref(body.skill)
    except McpFailure as exc:
        return problem_response(exc, caller)
    return await invoke("generate_image", caller, **body.model_dump(exclude_none=True))


@router.post(
    "/images", response_model=ImageAnswer,
    openapi_extra=op("generate_image", errors=(402, 404, 409)),
)
async def post_image(caller: ApiCaller, body: StartImageBody) -> Response:
    """Start the quoted image with its `confirmation_token`; waits up to ~20 s.
    `pending`: follow it with `GET /images/{generation_id}`.[$ Charged only for an
    image that was stored, never more than the quote.$]"""
    return await invoke("generate_image", caller, confirmation_token=body.confirmation_token)


class BackgroundBody(BackdropSettings, _Body):
    image_id: str = Field(..., max_length=36, description="A library `asset_id` (`GET /media-library`), a draft `media_id` or a chat photo's id. One already on a background is changed from its original.")
    replace: bool = Field(False, description="Put the result in the place of `image_id`, a draft's `media_id`, on that draft (its text, place and alt text stay). Drafts only.")
    folder: Optional[str] = Field(None, max_length=100, description="A media library folder (id or name, or `root`). Omitted: the image's own folder.")


class BackgroundAnswer(Answer):
    asset: Optional[dict[str, Any]] = Field(None, description="The new library file (a JPEG), as `GET /media-library` lists it; with `background` \"none\", the original.")
    duplicate: Optional[bool] = Field(None, description="The same image was put on the same background before: that file.")
    original_id: Optional[str] = Field(None, description="The library file it was made from, never changed.")
    backdrop: Optional[dict[str, Any]] = Field(None, description="What it was made with: `background`, `shape`, `padding`, `corners`, `shadow`; null when the background was taken off.")
    draft: Optional[dict[str, Any]] = Field(None, description="With `replace`: `{post_id, media_id, url}` of the draft that shows it now.")


@router.post(
    "/images/background", response_model=BackgroundAnswer,
    openapi_extra=op("put_image_on_background", errors=(404, 409), responses={"429": {
        "description": "No room in the media library (`media_library_full`: `metric`, `current`, `limit`), "
        "or rate limit spent; see Retry-After",
        "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
    }}),
)
async def post_image_background(caller: ApiCaller, body: BackgroundBody) -> Response:
    """Put a screenshot or picture on a background with margins, round corners and a shadow: a new image in the media
    library, the original stays. Free, at once, no AI. `background` is an element of yours (`GET /elements`, category
    `brand`), a library image or a ready-made `preset:` (dusk, ocean, sunset, mint, lilac, peach, candy, aurora, forest, midnight, graphite, paper). On an image
    already on a background send only what changes; `background` "none" takes it off."""
    return await invoke("put_image_on_background", caller, **body.model_dump(exclude_none=True))


@router.get(
    "/images/{generation_id}", response_model=ImageAnswer,
    openapi_extra=op("get_image_generation", errors=(404,)),
)
async def get_image(
    caller: ApiCaller,
    generation_id: Annotated[str, Path(max_length=36)],
    wait_s: Annotated[Optional[int], Query(
        ge=0, le=READ_WAIT_MAX,
        description=f"Seconds to wait while it is pending, 0-{READ_WAIT_MAX} (default 15).",
    )] = None,
) -> Response:
    """One AI image's result: `status`, [$`credits_charged`, $]`destination` and,
    on success, `image`."""
    return await invoke("get_image_generation", caller, generation_id=generation_id, wait_s=wait_s)
