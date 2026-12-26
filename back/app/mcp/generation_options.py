"""What ``generate_post`` can be told to write and draw with, and what each choice costs:
``list_generation_options`` / ``GET /api/v1/generation-options``.

The catalogue is the app's own: the text models, post types and languages of ``/api/references``
(:func:`catalogue`), the lengths a chat takes (``schemas.session``), the image settings and prices the
composer's (``services/images/models``), the text prices the chat's (``plans.credit_costs``) and the
default text model the composer's (``reference.references_with_default``); each default is the user's own choice
where they made one (``mcp/model_defaults``). ``generate_post`` checks its
fields against the same catalogue (:func:`pick`, :func:`checked_image`).

Claude's own connector gets no ``image``: AI images are not offered there (``claude_catalog``).
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from app.mcp.errors import McpFailure

#: The lines of ``plans.credit_costs`` one written request is priced by (``plans.turn_price``).
TEXT_PRICE_LINES = (
    "chat", "first_post", "more_post", "link", "web_search", "photo_read", "youtube_bands", "video_bands", "network_version",
)


# ``generate_post`` / ``POST /generations`` ``image``: the composer's image icon, checked against what it
# offers by :func:`checked_image`. No docstring or field descriptions: they would ride every MCP session's
# schemas; the tool says it in its own words, the REST document in ``SHARED_FIELD_DOCS``.
class GenerationImage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: Optional[str] = Field(default=None, max_length=80)
    aspect: Optional[str] = Field(default=None, max_length=8)
    resolution: Optional[str] = Field(default=None, max_length=8)


def _pair(row: dict) -> dict:
    return {"slug": row["slug"], "name": row["name"]}


def catalogue(db) -> dict:
    """The text choices the composer offers (``/api/references``, its own source): the post formats
    (``post_formats``' cards), languages and the models a user may pick (the front's ``isPickableModel``:
    an enabled one)."""
    from app.services.reference import get_all_references

    refs = get_all_references(db)
    return {
        "post_types": [_pair(t) for t in refs["post_types"]],
        "languages": [_pair(lang) for lang in refs["translations"]],
        "models": [_pair(m) for m in refs["ai_models"] if not m.get("is_disabled")],
    }


def image_options() -> dict:
    """The image models, shapes and tiers the composer's image icon offers."""
    from app.services.images.models import ASPECTS, IMAGE_MODELS, default_model_id

    def subscription(m) -> dict:
        """A local subscription's model (only while the mode is on): its state, as the web shows it."""
        if not m.subscription:
            return {}
        from app.services.llm.local_ai import image_state

        state = image_state(m.subscription) or {}
        return {"subscription": {"provider": m.subscription, "state": state.get("state"),
                                 "message": state.get("message")}}

    return {
        "models": [
            {"id": m.id, "name": m.label, "resolutions": [r.id for r in m.resolutions],
             "default_resolution": m.default_resolution, **subscription(m)}
            for m in IMAGE_MODELS.values()
        ],
        "default_model": default_model_id(),
        "aspects": list(ASPECTS),
    }


#: How many allowed values a refusal's ``message`` names before "…" (all are in ``allowed``): a client that shows
#: only the message (n8n puts the body under Error details) still sees what to send.
NAMED_MAX = 10


def named(values: list[str]) -> str:
    """``values`` for a refusal's message: the first :data:`NAMED_MAX`, then "…"."""
    shown = ", ".join(values[:NAMED_MAX])
    return shown + ", …" if len(values) > NAMED_MAX else shown


def pick(choices: list[dict], value: str, field: str) -> dict:
    """The catalogue entry ``value`` names (its slug or name, any case), or
    ``invalid_argument`` naming ``field`` and listing the allowed values."""
    wanted = value.strip().casefold()
    if field == "model":
        from app.services.llm.local_ai import validate_model
        validate_model(wanted)
    for choice in choices:
        if wanted in (choice["slug"].casefold(), choice["name"].casefold()):
            return dict(choice)
    raise McpFailure(
        f"{field} is not one Postory offers; use one of: {named([c['slug'] for c in choices])} (all in `allowed`).",
        code="invalid_argument", field=field, allowed=choices,
    )


def _offered(given: dict, preferred: Optional[str] = None) -> bool:
    """Only what the composer's image icon offers (``GET /api/images/models``): a model of the catalogue
    (a subscription model only while this user enabled its provider), one of its shapes, and a tier that
    model draws (with no model: ``preferred``'s, the user's chosen one, or the default model's)."""
    from app.services.images.models import ASPECTS, DEFAULT_MODEL, IMAGE_MODELS
    from app.services.llm.local_ai import validate_model

    try:
        validate_model(given.get("model"))
    except ValueError:
        return False
    if given.get("model") is not None and given["model"] not in IMAGE_MODELS:
        return False
    if given.get("aspect") is not None and given["aspect"] not in ASPECTS:
        return False
    resolution = given.get("resolution")
    if resolution is None:
        return True
    names = [given["model"]] if given.get("model") else [preferred, DEFAULT_MODEL]
    models = [IMAGE_MODELS[name] for name in names if name in IMAGE_MODELS]
    return any(model.resolution(resolution) is not None for model in models)


def checked_image(value, preferred: Optional[str] = None) -> Optional[dict]:
    """The image settings asked for, unset fields left out (None: none); a value the composer does not
    offer is ``invalid_argument`` listing what it offers."""
    given = value.model_dump(exclude_none=True) if hasattr(value, "model_dump") else dict(value or {})
    if not given:
        return None
    if not _offered(given, preferred):
        options = image_options()
        raise McpFailure(
            f"image is not one Postory offers: model one of {named([m['id'] for m in options['models']])}; "
            f"aspect one of {named(options['aspects'])}; a resolution that model draws (all in `allowed`).",
            code="invalid_argument", field="image", allowed=options,
        )
    return given


def catalogue_options(db) -> dict:
    """Every value ``generate_post`` takes: post types, languages, models, lengths and image settings."""
    from app.schemas.session import MAX_CHAR_LIMIT, MIN_CHAR_LIMIT

    cat = catalogue(db)
    return {
        "post_types": cat["post_types"],
        "languages": cat["languages"],
        "models": cat["models"],
        "max_chars": {"min": MIN_CHAR_LIMIT, "max": MAX_CHAR_LIMIT},
        "image": image_options(),
    }


def _image(options: dict) -> dict:
    """The image options, each model with its price per resolution."""
    from app.services.images.models import DEFAULT_ASPECT, IMAGE_MODELS

    def prices(model) -> dict:
        return {tier.id: {"no_photos": model.tier_price(tier, 0), "with_photos": model.tier_price(tier, 1)}
                for tier in model.resolutions}

    return {
        **options,
        "default_aspect": DEFAULT_ASPECT,
        "models": [{**row, "credits": prices(IMAGE_MODELS[row["id"]])} for row in options["models"]],
    }


def _text_prices(slug: Optional[str]) -> dict[str, float]:
    """What a request and each post it writes cost on a text model; nothing on a local subscription's."""
    from app.services.chat_prices import message_credits, post_credits
    from app.services.llm.local_ai import PROVIDER_OF

    if slug in PROVIDER_OF:
        return {"request": 0.0, "post": 0.0}
    return {"request": message_credits(slug), "post": post_credits(slug)}


def run_list(caller) -> dict:
    """``list_generation_options``. Worker thread."""
    from app.database import SessionLocal
    from app.mcp import model_defaults
    from app.models.user import User
    from app.plans import credit_costs

    db = SessionLocal()
    try:
        options = catalogue_options(db)
        row = db.query(User.agent_preferences).filter(User.id == caller.user_id).one_or_none()
        mine = model_defaults.current(db, row[0] if row else None)
    finally:
        db.close()
    image = options.pop("image")
    options["models"] = [{**model, "credits": _text_prices(model["slug"])} for model in options["models"]]
    writes = _text_prices(mine["text"]["id"])
    costs = {**credit_costs(), "chat": writes["request"], "first_post": writes["post"], "more_post": writes["post"]}
    out = {**options, "default_model": mine["text"]["id"], "text_credits": {k: costs[k] for k in TEXT_PRICE_LINES}}
    if not getattr(caller, "claude_host", False):
        out["image"] = {**_image(image), "default_model": mine["image"]["id"]}
        out["video"] = {"default_model": mine["video"]["id"]}
    return out


__all__ = [
    "GenerationImage", "NAMED_MAX", "catalogue", "catalogue_options", "checked_image", "image_options", "named",
    "pick", "run_list",
]
