"""What ``generate_image`` and ``get_image_generation`` DO — the DB half of
``mcp/tools_images.py``.

The images are the web's (``services/images``): the same models and prices,
the same request (``jobs.request_generation``: the credit check against the
shown price under the credits lock, the hourly limit), the same worker task
(``tasks/images.generate_image``) and the same charge — at the price the server gives
(``services/ai_prices``), never more than the price shown, only for an image that was stored
(``jobs.run_generation``). This module adds the paid-start handshake every MCP
spend takes (product decisions 3.6, 3.8; ``import_ops`` is the precedent):

* :func:`quote` checks what a start would check, prices it and mints a
  single-use, chat-approved confirmation (``confirm_store``, kind ``image``)
  bound to the user, the grant and the whole request;
* :func:`start` spends it. A retry of the same token
  from the same grant answers the generation it already made (its
  ``idempotency_key`` is derived from the token and the grant) BEFORE the token
  is consumed; another grant or another request beside it is a mismatch; a token
  of another kind is refused without burning it;
* :func:`read` is the answer for one generation — what the model needs to go
  on: the image's ids, its URL and size, what it cost, and where it is.

An ``@slug`` of the prompt (an element) is put in at the quote: its words
in the prompt, its images the bases the picture is drawn from (``element_photos.for_library_image``;
priced by their count). The confirmation holds that prompt and those files, so a start draws
what was quoted: a file gone since is ``quote_changed``, an item edited since changes nothing.
``request_prompt`` keeps the words as sent, what a replay is compared with.

Where the image goes: a draft's part (``post_id``), stored by the web's media
rules and copied into the library as every attached image is; or, with no
post, the media library itself (``folder`` optional; ``store.in_library``).
"""

from __future__ import annotations

import hashlib
import logging
import math
from typing import Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from app.mcp import confirm_store, model_defaults, paid_quote
from app.mcp.errors import McpFailure, Unavailable
from app.mcp.gates import require_writer
from app.services import model_choice
from app.services.plan_limits import trial_caps
from app.edition_text import sold

logger = logging.getLogger(__name__)

#: The namespace a token's generation key is derived in.
NAMESPACE_IMAGE = uuid5(NAMESPACE_URL, "https://postory.io/mcp/generate_image")
#: The tool's answer states, by the row's status.
STATES = {"queued": "pending", "running": "pending", "succeeded": "succeeded", "failed": "failed"}


def _session():
    from app.database import SessionLocal

    return SessionLocal()


def _credits(value) -> Optional[float]:
    if value is None:
        return None
    value = float(value)
    return round(value, 2) if math.isfinite(value) else None


def key_for(token: str, grant_id=None) -> UUID:
    """The generation key one confirmation token maps to FOR ONE GRANT: a replay
    finds its generation only from the grant that spent the token (
    the same hole as the voice rebuild's). The row carries no grant, so
    the key holds the binding past the record's 10 minutes."""
    material = f"{hashlib.sha256(token.encode()).hexdigest()}:{grant_id or ''}"
    return uuid5(NAMESPACE_IMAGE, material)


def _row_request(db, row) -> dict:
    """What a generation was made for, in the record's words (``quote``), for a
    replay whose record has expired: only what the row stored. The skill is not
    kept on the row, so it is absent here and a skill sent beside the token is
    refused (``_same_request``), never taken from the request.
    ``part`` and ``folder_id`` only where the row tells them truthfully:
    a library image's folder (``to_library``, ``folder_id``; part none), a
    draft's part as the answer names it (``_part_of``) and no folder; a row
    whose post is gone holds neither."""
    out = {
        "prompt": row.prompt, "model": row.model, "aspect_ratio": row.aspect,
        "resolution": row.resolution, "post_id": str(row.post_id) if row.post_id else None,
    }
    if row.to_library:
        out.update(part=None, folder_id=str(row.folder_id) if row.folder_id else None)
    elif row.post_id is not None:
        out.update(part=_part_of(db, row), folder_id=None)
    return out


#: A sent ``folder`` that names no folder of the user's (or two): no quote was for it.
_NO_FOLDER = object()


def _sent_folder(db, user_id, request: dict):
    """A sent ``folder`` resolved as the quote resolves it: a folder's id, None for
    the root, :data:`_NO_FOLDER` for one that names none, or ``...`` when none was sent."""
    from app.mcp.media_library_ops import ROOT, resolve_folder

    if not (request.get("folder") or "").strip():
        return ...
    try:
        found = resolve_folder(db, user_id, request["folder"])
    except McpFailure:
        return _NO_FOLDER
    return None if found in (None, ROOT) else str(found.id)


# --------------------------------------------------------------------------- #
# the request, checked
# --------------------------------------------------------------------------- #
def _destination(db, user, request: dict, tier) -> dict:
    """The draft part or library folder the image goes to, checked as a start
    would check it (the library's room for an image of ``tier`` too, before any
    token is minted or spent); ``{post, segment_id, folder}``."""
    from app.mcp.drafts_ops import require_editable
    from app.mcp.media_library_ops import ROOT, resolve_folder
    from app.services import posts as posts_service
    from app.services.posts.media_from_url import _existing_part_media, _resolve_part
    from app.services.posts.media_url_rules import _Candidate, _check_x_rule, rule_targets

    post_id = request.get("post_id")
    if post_id is None:
        folder = resolve_folder(db, user.id, request.get("folder"))
        if request.get("part") not in (None, 1):
            raise McpFailure("part applies with a post_id only.", code="invalid_argument")
        from app.services.images.jobs import require_library_room

        require_library_room(db, user, tier)
        return {"post": None, "segment_id": None, "folder": None if folder in (None, ROOT) else folder}
    if request.get("folder"):
        raise McpFailure(
            "folder applies to an image saved to the library, not one put on a draft "
            "(a draft's image is saved to the library too).",
            code="invalid_argument",
        )
    post, _connection = posts_service.get_post(db, user, UUID(str(post_id)))
    require_editable(post)
    posts_service.refuse_if_mid_publish(db, [post.id], user.id)
    part = int(request.get("part") or 1)
    segment_id = _resolve_part(post, part)
    # The draft's networks' media rule with one more image on the part
    # (``attach_media_from_library``'s check, before any spend).
    _check_x_rule(
        [*_existing_part_media(db, post, part), _Candidate("image", "image/jpeg")],
        "" if part == 1 else f" (part {part})", part, rule_targets(db, post), post_id=post.id,
    )
    return {"post": post, "segment_id": segment_id, "folder": None}


def _model_and_price(request: dict, references: int = 0, within: Optional[float] = None,
                     preferred: Optional[str] = None):
    """``(model, tier, price)`` for the request drawn from ``references`` images; ``model``
    and ``aspect_ratio`` default to the app's (``DEFAULT_MODEL``, ``DEFAULT_ASPECT``; a tier the
    default model does not draw: the first model that draws it; ``within``, a trial's price an
    image: one that fits it; ``preferred``, the model the user chose, before the default)."""
    from app.services.images.models import ASPECTS, DEFAULT_ASPECT, PROMPT_MAX, default_model_for, get_model

    text = (request.get("prompt") or "").strip()
    if not text:
        raise McpFailure("prompt is required: what the image shows.", code="invalid_argument")
    if len(text) > PROMPT_MAX:
        raise McpFailure(f"prompt is at most {PROMPT_MAX} characters, the texts of its elements included.",
                         code="invalid_argument")
    from app.services.llm.local_ai import validate_model
    validate_model(request.get("model"))
    model = get_model(request["model"]) if request.get("model") else default_model_for(
        request.get("resolution"), references, within, preferred)
    if model is None:
        raise McpFailure("Unknown image model.", code="invalid_argument")
    if (request.get("aspect_ratio") or DEFAULT_ASPECT) not in ASPECTS:
        raise McpFailure("aspect_ratio is one of " + ", ".join(ASPECTS) + ".", code="invalid_argument")
    tier = model.resolution(request.get("resolution"))
    if tier is None:
        raise McpFailure(
            "This model draws at " + ", ".join(r.id for r in model.resolutions) + " only.",
            code="invalid_argument", resolutions=[r.id for r in model.resolutions],
        )
    if references > model.max_references:
        raise McpFailure(
            f"This model takes at most {model.max_references} images and the elements of this prompt have "
            f"{references}: name fewer items.",
            code="too_many_references", limit=model.max_references, count=references,
        )
    return model, tier, model.price_credits_for(references, tier.id)


def _balance(db, user) -> Optional[float]:
    """Spendable credits (open generations held out); None when unlimited."""
    from app.services.plan_limits import enforcement_active
    from app.services.publish_credits import publish_credits_available

    if not enforcement_active(user):
        return None
    return _credits(max(0.0, publish_credits_available(db, user)))


def _short(model, tier, price: int, balance: float, references: int = 0, *, user=None) -> McpFailure:
    """``credit_limit`` with the buy link, and the cheaper tier the balance covers."""
    from app.mcp.links import buy_url, credits_way, purchase_links_allowed

    cheaper = model.affordable_resolution(balance, references, tier.id)
    # What the link does for THIS account: a trial starts its plan, a pack is no way for it.
    way = f"It works once the user {credits_way(user)} at buy_url." if user is not None else "See plans and credits at buy_url."
    return McpFailure(
        "This image costs more credits than this Postory account has left. "
        + (way if purchase_links_allowed() else ""),
        code="credit_limit",
        credits_needed=price,
        credits_available=balance,
        affordable_resolution=cheaper.id if cheaper is not None else None,
        buy_url=buy_url(),
    )


def _models_offer(references: int = 0) -> list[dict]:
    from app.services.images.models import IMAGE_MODELS

    return [
        {"id": m.id, "label": m.label, "price_credits": m.price_credits_for(references),
         "resolutions": {r.id: m.tier_price(r, references) for r in m.resolutions}}
        for m in IMAGE_MODELS.values()
    ]


def _destination_body(dest: dict, part: int) -> dict:
    from app.mcp.links import draft_url, media_library_url

    if dest["post"] is not None:
        return {"type": "draft", "post_id": str(dest["post"].id), "part": part,
                "url": draft_url(dest["post"].id)}
    folder = dest["folder"]
    return {"type": "library", "folder": {"id": str(folder.id), "name": folder.name} if folder else None,
            "url": media_library_url()}


# --------------------------------------------------------------------------- #
# quote
# --------------------------------------------------------------------------- #
def quote(caller, request: dict) -> dict:
    """Price one image, check it can start, and mint the confirmation for it."""
    from app.mcp import skill_ops
    from app.services.images import jobs
    from app.services.images.models import DEFAULT_ASPECT
    from app.services.skills import ensure_seeded

    db = _session()
    try:
        user = require_writer(db, caller)
        if request.get("write_prompt") and request.get("post_id") is None:
            raise McpFailure("write_prompt applies with a post_id: the prompt is written from the draft's text.",
                             code="invalid_argument")
        if request.get("skill"):
            ensure_seeded(db, user.id)  # it commits: before the quote's rows are read
        found = _with_elements(db, user.id, request)
        images = len(found.references)
        model, tier, each = _model_and_price(
            {**request, "prompt": found.prompt}, images, trial_caps.image_cap(user),
            model_choice.image(user.agent_preferences))
        variants = int(request.get("variants") or 1)
        # Before the price: a yes to one that cannot start within the token's life is wasted.
        wait = jobs.hourly_wait(db, user.id, variants)
        if wait is not None:
            raise rate_limited(wait)
        price = each * variants  # every take at the same price ("Variants")
        dest = _destination(db, user, request, tier)
        # A skill guides the image (``skill_ops.image_guidance`` at the start); the price is the same.
        skill_ids = skill_ops.skill_ids(db, user.id, request.get("skill"), skill_ops.IMAGE_KINDS)
        # A sheet's own shape first (Create character and Create location lay out 16:9; ChatGPT sent 4:5 with it and the
        # sheet came out squeezed), then the one the call names, else the default.
        aspect = skill_ops.skill_aspect(db, user.id, skill_ids) or request.get("aspect_ratio") or DEFAULT_ASPECT
        trial_caps.require_image(db, user, each, variants)
        balance = _balance(db, user)
        if balance is not None and balance < price:
            raise _short(model, tier, price, balance, images, user=user)
        part = int(request.get("part") or 1)
        record = {
            "kind": confirm_store.KIND_IMAGE,
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
            "prompt": found.prompt.strip(),
            "request_prompt": request["prompt"].strip(),
            "references": found.references,
            "elements": found.items,
            "model": model.id,
            "aspect_ratio": aspect,
            "request_aspect_ratio": request.get("aspect_ratio") or aspect,
            # A model the user named is theirs from the start on (``services/model_choice``).
            "keep_model": model_defaults.keeps(caller, request),
            "resolution": tier.id,
            "post_id": str(dest["post"].id) if dest["post"] is not None else None,
            "part": part if dest["post"] is not None else None,
            "folder_id": str(dest["folder"].id) if dest["folder"] is not None else None,
            "price_credits": price,
            "variants": variants,
            "skill": request.get("skill"),
            "images": request.get("images"),
            "skill_ids": [str(i) for i in skill_ids],
            # The prompt is written from ``prompt`` and the draft's text at the draw.
            "write_prompt": True if request.get("write_prompt") else None,
        }
        return {
            "status": "quote",
            "price_credits": price,
            **({"variants": variants, "price_each_credits": each} if variants > 1 else {}),
            "balance_credits": balance,
            "model": {"id": model.id, "label": model.label},
            "aspect_ratio": aspect,
            "resolution": tier.id,
            "destination": _destination_body(dest, part),
            "models": _models_offer(images),
            **({"reference_images": images} if images else {}),
            **({"unavailable_elements": found.missing} if found.missing else {}),
            "confirmation_token": confirm_store.mint_chat_approved(record),
            "expires_in": confirm_store.CONFIRM_TTL_SECONDS,
            **paid_quote.approval(caller, show="the price", tool="generate_image", hint_id="image_quote"),
        }
    finally:
        db.close()


def _with_elements(db, user_id, request: dict):
    """The request's prompt with its elements put in (``element_photos.ForImage``), drawn
    from the user's own ``images`` first (bases, then examples)."""
    from app.services.chat_attachments.element_photos import for_library_image

    return for_library_image(db, user_id, (request.get("prompt") or "").strip(), _own_images(db, user_id, request))


def _own_images(db, user_id, request: dict) -> list[dict]:
    """``images`` / ``example_images`` as ``{kind, id, role?}`` references: the row of the
    user's that has the id says its kind, then the live-image check (``video_ops._frame``)."""
    from app.mcp import video_ops

    out = []
    for item in request.get("images") or ():
        try:
            ref = video_ops._frame(db, user_id, item["id"])
        except McpFailure as exc:
            raise McpFailure(
                f"Image {item['id']} is no live image of this user's (a library asset_id or a draft's media_id)."
                if exc.code == "reference_unavailable" else f"{item['id']} is not an image.",
                code=exc.code, image_id=item["id"],
            ) from None
        out.append({**ref, **({"role": item["role"]} if item.get("role") else {})})
    return out


# --------------------------------------------------------------------------- #
# start
# --------------------------------------------------------------------------- #
def _file_gone() -> McpFailure:
    return McpFailure(
        "An image of this quote was deleted since, so nothing was started or charged. Ask for a new quote.",
        code="quote_changed",
    )


def _expired() -> McpFailure:
    return McpFailure(
        "This confirmation is expired or already used. Call generate_image without "
        "a token for a new price, and show it to the user.",
        code="confirmation_expired", message_id="image_token_expired",
    )


def _mismatch() -> McpFailure:
    return McpFailure(
        "That confirmation was issued for a different request. Call generate_image "
        "without a token for this one.",
        code="confirmation_mismatch", message_id="image_token_mismatch",
    )


def _same_request(payload: dict, request: dict, folder=...) -> bool:
    """Whatever the call sent beside the token must be what the token priced:
    each sent field is compared only with what was spent (``payload``: the record,
    or the row once the record expired). A sent field the payload does not hold
    can no longer be verified and is refused; an unsent one is no check.
    ``part``: the quoted part; a library image's (none) matches part 1.
    ``folder``: :func:`_sent_folder`'s, against the quoted folder id (a draft's
    image has none, so any folder sent beside its token is another request).
    The prompt is compared as it was sent (``request_prompt``); a sheet's shape (:func:`quote`) is right as it was
    sent (``request_aspect_ratio``) and as the quote answered it."""
    payload = {**payload, "prompt": payload.get("request_prompt", payload.get("prompt"))}
    if request.get("aspect_ratio") == payload.get("request_aspect_ratio"):
        request = {**request, "aspect_ratio": None}
    sent = {
        "prompt": (request.get("prompt") or "").strip() or None,
        "model": request.get("model"),
        "aspect_ratio": request.get("aspect_ratio"),
        "resolution": request.get("resolution"),
        "post_id": str(request["post_id"]) if request.get("post_id") else None,
        "skill": request.get("skill"),
        "write_prompt": request.get("write_prompt"),
        "images": request.get("images"),
    }
    if request.get("variants") and request["variants"] != (payload.get("variants") or 1):
        return False
    if not all(value is None or (key in payload and payload[key] == value) for key, value in sent.items()):
        return False
    part = request.get("part")
    if part is not None and ("part" not in payload or (payload["part"] or 1) != int(part)):
        return False
    if folder is not ...:
        if "folder_id" not in payload or payload.get("post_id") or folder is _NO_FOLDER:
            return False
        if payload["folder_id"] != folder:
            return False
    return True


@confirm_store.one_spend_at_a_time
def start(caller, token: str, request: dict) -> dict:
    """Spend a confirmation: write the generation and enqueue it. Commits.

    Every refusal comes BEFORE the token is consumed, read from the record by
    ``peek`` — another user's or grant's token, another request, a moved price,
    a draft no longer editable, the hourly limit, a short balance — so a
    refused call never burns the token the user approved. Only a race between
    the checks and the start (two calls at once) can still refuse a spent one.
    """
    from app.services.images import jobs

    db = _session()
    try:
        key = key_for(token, caller.grant_id)
        # (1) A replay answers the generation it made, before the token is touched —
        # only to the grant that spent it (the key holds the grant) and for the
        # request it priced: the spent record while it lives, else the row.
        existing = jobs.by_key(db, caller.user_id, key)
        folder = _sent_folder(db, caller.user_id, request)
        if existing is not None:
            record = confirm_store.peek(token)
            if record is None:
                record = _row_request(db, existing)
                # The row holds the prompt with its elements put in.
                if request.get("prompt") and _with_elements(db, caller.user_id, request).prompt == existing.prompt:
                    record["request_prompt"] = request["prompt"].strip()
            if not _same_request(record, request, folder):
                raise _mismatch()
            return {**_with_variants(db, caller.user_id, read_row(db, existing), key, record.get("variants")),
                    "replayed": True}
        user = require_writer(db, caller)
        # (2) The record as minted: foreign or for another request is a mismatch,
        # also once spent (another grant's replay inside its 10 minutes); dead or
        # spent is refused without burning it.
        peeked = confirm_store.peek(token)
        if peeked is None:
            raise _expired()
        expected = {
            "kind": confirm_store.KIND_IMAGE,
            "user_id": str(user.id),
            "grant_id": str(caller.grant_id) if caller.grant_id else None,
            "grant_token_version": user.token_version or 0,
        }
        if any(peeked.get(k) != v for k, v in expected.items()) or not _same_request(peeked, request, folder):
            raise _mismatch()
        if peeked.get("state") != "approved":
            raise _expired()
        model, tier, dest = _checked(db, user, peeked)
        # The quoted skill as it reads now, before the token is spent: one deleted or
        # made a video skill since refuses the start (nothing written, nothing charged).
        guidance = _quoted_guidance(db, user, peeked)
        # (3) Spend it, then start.
        payload = confirm_store.consume(token)
        if payload is None:
            raise _expired()
        with confirm_store.given_back(db, token, lambda: jobs.by_key(db, caller.user_id, key)):
            row = _request(db, user, payload, dest, key, model, tier, guidance, source=caller.created_via)
        answer = _with_variants(db, user.id, read_row(db, row), key, payload.get("variants"))
    finally:
        db.close()
    if payload.get("keep_model"):
        answer.update(model_defaults.keep(caller.user_id, image=payload["model"]))
    return answer


def _checked(db, user, payload: dict):
    """What a start would refuse, checked against the minted record:
    ``(model, tier, destination)``."""
    from app.services.images import jobs

    priced = {
        "prompt": payload["prompt"], "model": payload["model"],
        "aspect_ratio": payload["aspect_ratio"], "resolution": payload["resolution"],
        "post_id": payload.get("post_id"), "part": payload.get("part"),
        "folder": payload.get("folder_id"),
    }
    _require_files(db, user, payload)
    references = len(payload.get("references") or [])
    model, tier, each = _model_and_price(priced, references)
    variants = int(payload.get("variants") or 1)
    price = each * variants
    if price != payload.get("price_credits"):
        raise McpFailure(
            "The price of this image changed after the quote, so nothing was started. "
            "Call generate_image without a token for the new price.",
            code="quote_changed", message_id="image_quote_changed",
        )
    dest = _destination(db, user, priced, tier)
    wait = jobs.hourly_wait(db, user.id, variants)
    if wait is not None:
        raise rate_limited(wait)
    balance = _balance(db, user)
    if balance is not None and balance < price:
        raise _short(model, tier, price, balance, references, user=user)
    return model, tier, dest


def _with_variants(db, user_id, body: dict, key: UUID, variants) -> dict:
    """The first take's answer and, with more than one, ``variant_ids``: every take's generation, in order
    (``get_image_generation`` reads each). ``None``: a replay past the price's 10 minutes, its count gone with the record,
    so the keys say how many there are."""
    from app.services.images import jobs

    count = jobs.MAX_VARIANTS if variants is None else int(variants)
    if count <= 1:
        return body
    ids = [str(r.id) for k in jobs.variant_keys(key, count) if (r := jobs.by_key(db, user_id, k)) is not None]
    return {**body, "variant_ids": ids} if len(ids) > 1 else body


def _require_files(db, user, payload: dict) -> None:
    """Every Elements image the quote was drawn from is still the user's live file."""
    from app.services.images import generate, references

    try:
        references.load(db, user.id, references.stored(payload.get("references")))
    except generate.ImageFailure as exc:
        raise _file_gone() from exc


def _quoted_guidance(db, user, payload: dict) -> str:
    """The image model's text for the skill the quote named (``skill_ops.image_guidance``),
    "" with none; ``quote_changed`` when it is gone or no longer a general or image skill."""
    from app.agents.shared.turn_skills import ACTIVE_SKILLS_KEY, image_guidance, user_entries
    from app.mcp.skill_ops import IMAGE_KINDS
    from app.services.skills import resolve_skills

    ids = [str(i) for i in payload.get("skill_ids") or [] if i]
    if not ids:
        return ""
    found = [s for s in resolve_skills(db, user.id, ids) if s.kind in IMAGE_KINDS]
    if len(found) < len(ids):
        raise McpFailure(
            "The skill this quote was for was deleted or changed since, so nothing was started "
            "or charged. Ask for a new quote.",
            code="quote_changed",
        )
    return image_guidance({ACTIVE_SKILLS_KEY: user_entries(db, user.id, found)})


def rate_limited(retry_after: int) -> McpFailure:
    """The hourly image limit (``jobs.HOURLY_LIMIT``), with when the next start fits."""
    from app.services.images.jobs import HOURLY_LIMIT

    return McpFailure(
        f"You have reached Postory's limit of {HOURLY_LIMIT} AI images per hour. "
        f"The next one can start in {retry_after} seconds; a confirmation already given stays "
        "valid until it expires.",
        code="rate_limited", retry_after=retry_after, limit=HOURLY_LIMIT,
    )


def _request(db, user, payload: dict, dest: dict, key: UUID, model, tier, guidance: str = "", *, source="mcp"):
    from fastapi import HTTPException

    from app.services.images import jobs
    from app.services.images.jobs import ImageCreditShortfall

    try:
        started = jobs.request_variants(
            db, user, int(payload.get("variants") or 1),
            post_id=dest["post"].id if dest["post"] is not None else None,
            segment_id=dest["segment_id"],
            prompt=payload["prompt"], model_id=model.id, aspect=payload["aspect_ratio"],
            resolution=tier.id, idempotency_key=key,
            target="post" if dest["post"] is not None else "library",
            folder_id=dest["folder"].id if dest["folder"] is not None else None,
            references=payload.get("references") or (),
            sheet=_sheet_kind(db, user.id, payload) if guidance else None,
        )
    except ImageCreditShortfall as exc:
        raise _short(model, tier, int(exc.cost or 0), float(exc.balance or 0),
                     len(payload.get("references") or []), user=user) from exc
    except HTTPException as exc:
        # The hourly limit re-checked under the credits lock (a start raced this one).
        if getattr(exc, "code", None) == "rate_limited":
            raise rate_limited(int((getattr(exc, "fields", None) or {}).get("retry_after") or 1)) from exc
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "reference_unavailable":
            raise _file_gone() from exc  # deleted between the check and the start
        raise
    row, created = started[0]
    for each, made in started:  # in order: the first take queued first
        if made:
            _enqueue(db, each, payload, guidance, source)
    if created:
        from app.services.elements import stamp_used

        if payload.get("elements"):
            stamp_used(payload["elements"])
            from app.services.videos.element_refs import capture_ids

            # element_used, its surface the caller's: ``mcp`` or ``api``.
            capture_ids(db, user.id, payload["elements"], source if source in ("mcp", "api") else "mcp", row.id)
    return row


def _enqueue(db, row, payload: dict, guidance: str, source) -> None:
    """One take's draw queued; a queue down fails it, nothing charged."""
    from app.services.images import jobs
    from app.tasks.images import generate_image as task

    # The skills' text as they read before the token was spent (``_quoted_guidance``);
    # sent to the image model, never stored with the prompt.
    # The worker stamps the skills used as it calls the provider (R2-10), never here:
    # a row closed in the queue before it ran used none.
    skill_ids = [str(i) for i in payload.get("skill_ids") or [] if i] if guidance else []
    try:
        task.delay(str(row.id), source=source,
                   **({"guidance": guidance, "skill_ids": skill_ids} if guidance else {}),
                   **({"write_prompt": True} if payload.get("write_prompt") else {}),
                   # No skill named: the worker picks those that fit, as a chat turn does.
                   **({} if payload.get("skill_ids") else {"auto_skills": True}))
    except Exception as exc:  # noqa: BLE001 - nothing ran; nothing is charged
        jobs.mark_failed(db, row.id, "internal_error")
        raise Unavailable("Postory could not start the image right now.") from exc


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #
def read(caller, generation_id: UUID) -> dict:
    """One generation of this user's, closed if a worker left it open."""
    from fastapi import HTTPException

    from app.services.images import jobs

    db = _session()
    try:
        try:
            # The card of a price knows the key its start would carry, not the row's id.
            keyed = jobs.by_key(db, caller.user_id, generation_id)
            row = jobs.get_generation(db, caller.user_id, keyed.id if keyed is not None else generation_id)
        except HTTPException as exc:
            raise McpFailure("No image generation of this user has that id.", code="not_found") from exc
        return read_row(db, row)
    finally:
        db.close()


def _sheet_kind(db, user_id, payload: dict) -> str:
    """The Element category of the quoted sheet default — "character" (Create character) or "location" (Create
    location): their slugs are fixed, no skill of the user's own takes them — else ""."""
    from app.services.skill_defaults import SHEET_CATEGORIES
    from app.services.skills import resolve_skills

    ids = [str(i) for i in payload.get("skill_ids") or [] if i]
    return next((SHEET_CATEGORIES[r.slug] for r in resolve_skills(db, user_id, ids)
                 if r.is_default and r.slug in SHEET_CATEGORIES), "")


#: What a sheet's answer tells the AI app (offer to save it to the references; 12-09 locations;
#: 12-12: what comes after it on the way to a video, never the video at once).
SAVE_SHEET_NOTES = {
    "character": ("A character sheet: unless it is saved already, offer to save it as a Character element "
                  "(save_element, category character, this image's asset_id, a name for the hero) so later images and "
                  "videos call it by @slug. On the way to a video the steps left are, in order: the place "
                  "(generate_image with skill=create-location), the hero's voice (generate_voice), the script, then a "
                  "cheap draft. Name the next one, not the video. Once the hero is saved, propose a place that suits "
                  "them, unless the user named one, and price it in that reply: a yes is all they have to say."),
    "location": ("A location sheet: unless it is saved already, offer to save it as a Location element (save_element, "
                 "category location, this image's asset_id, a name for the place) so later images and videos call it "
                 "by @slug. On the way to a video the steps left are, in order: the hero's voice when the hero speaks "
                 "and has none (generate_voice), the script, then a cheap draft."),
}


#: The same once it is an element: the card's button saves it with no word in the chat, and an answer that still said
#: "offer to save it" made a second hero of one picture (claude.ai, live 12-13). In no surface's tool names.
SAVED_SHEET_NOTES = {
    "character": ("This character sheet is saved already, as the element in saved_element: call the hero by that @slug "
                  "and never save the sheet again. On the way to a video the steps left are, in order: the place, the "
                  "hero's voice, the script, then a cheap draft. Name the next one, not the video: no place yet, propose one "
                  "that suits the hero, unless the user named one, and price its sheet (create-location) in that "
                  "reply: a yes is all they have to say."),
    "location": ("This location sheet is saved already, as the element in saved_element: call the place by that @slug "
                 "and never save the sheet again. On the way to a video the steps left are, in order: the hero's voice "
                 "when the hero speaks and has none, the script, then a cheap draft."),
}


def _saved_sheet(db, user_id, sheet: Optional[str], body: dict) -> Optional[dict]:
    """The element a drawn sheet is saved as: ``{id, slug, name}``; None = not saved."""
    from app.services.elements import made_from

    asset_id = (body.get("image") or {}).get("asset_id")
    if sheet not in SAVE_SHEET_NOTES or not asset_id:
        return None
    found = made_from(db, user_id, sheet, [asset_id])
    return {"id": str(found[0].id), "slug": found[0].slug, "name": found[0].name} if found else None


def with_offer(body: dict, sheet: Optional[str], saved: Optional[dict] = None) -> dict:
    """``body`` with the save offer of a sheet (``sheet``: its row's, the Element category; ``save_as``; once drawn,
    ``next`` save_element), or with the element it is ``saved`` as. A failed one offers nothing: there is no picture to
    save."""
    if sheet not in SAVE_SHEET_NOTES or body.get("status") == "failed":
        return body
    if saved:
        return {**{k: v for k, v in body.items() if k != "next"}, "save_as": sheet, "saved_element": saved,
                "note": SAVED_SHEET_NOTES[sheet]}
    body = {**body, "save_as": sheet, "note": SAVE_SHEET_NOTES[sheet], "hint_id": f"save_{sheet}"}
    return {**body, "next": "save_element"} if body.get("status") == "succeeded" else body


def read_row(db, row) -> dict:
    """The answer for one generation (``tools_images`` docstring names the fields), a sheet's with its offer on every
    read: the start, its replay, ``get_image_generation`` and the card's own reads."""
    body, sheet = _row_body(db, row), getattr(row, "sheet", None)
    return with_offer(body, sheet, _saved_sheet(db, getattr(row, "user_id", None), sheet, body))


def _row_body(db, row) -> dict:
    from app.mcp.links import draft_url, media_library_url
    from app.services.images import jobs

    state = STATES.get(row.status, "pending")
    body = {
        "generation_id": str(row.id),
        "status": state,
        "model": row.model,
        "aspect_ratio": row.aspect,
        "resolution": row.resolution,
        "price_credits": _credits(row.price_credits),
        "credits_charged": _credits(row.credits_charged or 0),
    }
    if row.to_library:
        body["destination"] = {"type": "library", "folder": _folder_of(db, row), "url": media_library_url()}
    elif row.post_id is not None:
        part = _part_of(db, row)
        body["destination"] = {"type": "draft", "post_id": str(row.post_id), "part": part,
                               "url": draft_url(row.post_id)}
    if state == "failed":
        from app.services.llm.local_ai import media_failure_line

        body["error_code"] = row.error_code
        # A local subscription that could not draw says why and what to do; never off the mode.
        line = media_failure_line(row.error_code, row.model)
        body["note"] = f"{line}{sold('')}" if line else sold("Nothing was charged.")
        return body
    if state == "pending":
        body["next"] = "get_image_generation"
        return body
    image = _image_of(db, row, jobs)
    if image is not None:
        body["image"] = image
    # The operation a caller usually takes next (REST: its route, ``REST_NEXT``):
    # a library file onto a draft by ``image.asset_id``; a draft's image is in place.
    body["next"] = "attach_media_from_library" if row.to_library else "schedule_draft"
    return body


def _folder_of(db, row) -> Optional[dict]:
    """The library folder asked, while it exists; None = the library root."""
    if row.folder_id is None:
        return None
    from app.mcp.media_library_ops import folders_by_id

    folder = folders_by_id(db, row.user_id).get(row.folder_id)
    return {"id": str(folder.id), "name": folder.name} if folder is not None else None


def _part_of(db, row) -> int:
    from app.models.post_segment import PostSegment

    if row.target_segment_id is None:
        return 1
    segments = (
        db.query(PostSegment.id).filter(PostSegment.post_id == row.post_id)
        .order_by(PostSegment.position).all()
    )
    ids = [s.id for s in segments]
    return ids.index(row.target_segment_id) + 2 if row.target_segment_id in ids else 1


def _image_of(db, row, jobs) -> Optional[dict]:
    """The stored image: its ids, URL and size — never its bytes."""
    if row.to_library:
        from app.mcp.media_library_ops import folders_by_id

        asset = jobs.asset_of(db, row)
        if asset is None:
            return None
        image = {"asset_id": str(asset.id), "url": asset.public_url,
                 "width": asset.width, "height": asset.height}
        folder = folders_by_id(db, row.user_id).get(asset.folder_id) if asset.folder_id else None
        if folder is not None:
            image["folder"] = {"id": str(folder.id), "name": folder.name}
        return image
    media = jobs.media_of(db, row)
    if media is None:
        return None
    image = {"media_id": str(media.id), "url": media.public_url, "width": media.width, "height": media.height}
    if media.asset_id is not None:
        image["asset_id"] = str(media.asset_id)
    return image
