"""The generation card's payload (``generation``): an AI image or video from its price to the finished file.

One card for every paid or free making of a picture or a clip ("…"):
``generate_image``, ``generate_video``, ``upscale_video``,
``change_video``, ``edit_video`` and the two reads that collect them. Its ``mode``:

* ``quote`` — the price, the choice (model, shape, length), what it is made from (thumbnails), what was left out; an
  upscale's or change's models with their prices; and ``start``, what the card's own button calls on the user's click
  (:func:`_start`);
* ``run`` — one ``items`` entry per take: ``pending``, ``done`` (its picture or clip) or ``failed`` (why). The card
  reads a pending take itself (``read``: the tool, one of ``WIDGET_READ_TOOLS``, by the take's own ``id``) until it is
  done, so ``started_at`` and ``expected_seconds`` travel with it.

The card reads the caller's own rows (``payloads.CALLER_BUILDERS``): the tool's answer names ids, the rows hold the
prompt, the start time and the files' addresses. A row that cannot be read leaves the answer's own facts.

The allowlist rule of ``payloads.py``: only what the card draws. The ids it carries (the take's, the made file's) are
the user's own, UUID-checked: one reads the take, the other is told to the model (``_bridge.js`` ``tellModel``) so
"use it" needs no search. A media URL is kept only on an origin the card's CSP allows (``payloads_media._image_src``).
"""

from __future__ import annotations

from typing import Any, Callable, Optional
from uuid import UUID

from app.mcp import links
from app.mcp.widgets import payloads_media as media
from app.mcp.widgets.payload_common import PAYLOAD_VERSION, _compact, _int, _num, _str, _uuid
from app.services import ai_down

IMAGE_TOOLS = ("generate_image", "get_image_generation")
VIDEO_TOOLS = ("generate_video", "get_video_generation", "edit_video", "upscale_video", "change_video")
#: What the card's verb is, by the tool that priced it (a started one's: :func:`_action`).
ACTIONS = {"upscale_video": "upscale", "change_video": "change", "edit_video": "edit"}
#: An image's usual time, start to stored (roughly 10-30 s by model).
IMAGE_EXPECTED_SECONDS = 25
#: The whole script: the card folds it behind "Show more", and what is said stands at its end (at 700 the spoken line
#: was cut off before the Generate button). Past the longest any model takes.
PROMPT_CAP, NAME_CAP = 20_000, 80
#: The most sources (photos, clips, sounds) and notes a card draws.
SOURCES_MAX, NOTES_MAX = 8, 4

#: What a failed take tells the user, by the row's ``error_code``; any other code reads the ``_OTHER`` line.
IMAGE_FAILED_REASONS = {
    "refused_by_provider": "The image model refused this prompt. Ask in the chat to word it another way or to use another model.",
    "timeout": "The image model took too long.",
    "no_image": "The image model sent no image back.",
    "provider_error": "The image service failed.",
    "provider_unavailable": ai_down.IMAGE,
    "image_target_unavailable": "The draft could no longer take the image.",
}
IMAGE_FAILED_OTHER = "Postory couldn't make this image."
VIDEO_FAILED_REASONS = {
    "real_person_refused": "This model takes a realistic person only as a character created from words, not from a "
                           "photo. Ask in the chat to create one from a description, or for a model that takes any "
                           "character.",
    "refused_by_provider": "The video model refused this request. Ask in the chat to try another description or photo.",
    "output_flagged": "The video model's own check held this take back, which can happen to harmless videos. "
                      "Ask in the chat to try again, or to change the words that are said.",
    "timeout": "The video model took too long.",
    "provider_error": "The video service failed.",
    "provider_unavailable": ai_down.VIDEO,
}
VIDEO_FAILED_OTHER = "Postory couldn't make this video."

GENERATION_KEYS = (
    "v", "widget", "mode", "kind", "action", "read", "model", "aspect_ratio", "resolution", "duration_seconds",
    "sound", "prompt", "price_credits", "price_each_credits", "variants", "balance_credits", "expected_seconds",
    "started_at", "destination", "sources", "more_sources", "notes", "options", "items", "replayed", "save_as", "saved", "start",
    "on_post", "upscale_max_seconds", "elements_link",
)
START_KEYS = ("tool", "token", "key", "read", "expires_at")
ITEM_KEYS = ("id", "status", "credits_charged", "media", "reason", "started_at")


#: The labels of a reference no one named.
PLAIN_LABELS = ("Reference", "Voice or music")


def _session():
    from app.database import SessionLocal

    return SessionLocal()


# --------------------------------------------------------------------------- the files it is made from


def _file_of(db, user_id, ref: Any) -> Optional[dict]:
    """``{type, src?}`` of one reference (``{kind, id}``) of the user's, or None when it is gone."""
    from app.models.chat_attachment import ChatAttachment
    from app.models.media_asset import MediaAsset
    from app.models.post_media import PostMedia

    file_id = _uuid(str(ref.get("id"))) if isinstance(ref, dict) else None
    if file_id is None:
        return None
    for model in (MediaAsset, PostMedia, ChatAttachment):
        row = db.query(model).filter(model.id == UUID(file_id), model.user_id == user_id).first()
        if row is not None:
            mime = str(row.mime_type or "")
            kind = "video" if mime.startswith("video/") else "audio" if mime.startswith("audio/") else "image"
            return _compact({"type": kind, "src": media._image_src(row.public_url) if kind != "audio" else None})
    return None


def _sources(db, user_id, refs: list[tuple[Optional[str], Any]]) -> tuple[list[dict], int]:
    """Each reference as a thumbnail with its ``label``, and how many more there are."""
    out, seen = [], set()
    for label, ref in refs:
        key = str(ref.get("id")) if isinstance(ref, dict) else None
        if key is None or key in seen:
            continue
        seen.add(key)
        if len(out) >= SOURCES_MAX:
            continue
        found = _file_of(db, user_id, ref)
        if found is not None:
            out.append(_compact({**found, "label": _str(label, NAME_CAP)}))
    return out, max(0, len(seen) - len(out))


def _with_names(db, user_id, refs: list[tuple[Optional[str], Any]]) -> list[tuple[Optional[str], Any]]:
    """A started row's files: one kept in an element carries the element's name, as its quote showed it (the row
    stores the files alone)."""
    from app.models.element import Element

    names: dict[str, str] = {}
    if any(label in (None, *PLAIN_LABELS) for label, _ in refs):
        for name, asset_ids in db.query(Element.name, Element.asset_ids).filter(Element.user_id == user_id):
            for asset_id in asset_ids or ():
                names.setdefault(str(asset_id), name)
    return [(names.get(str(ref.get("id")), label) if isinstance(ref, dict) and label in (None, *PLAIN_LABELS)
             else label, ref) for label, ref in refs]


def _named(mapping: Any, key: str) -> dict[int, str]:
    """``{place: element name}`` of one kind of file in an ``element_map`` (places count from 1)."""
    out: dict[int, str] = {}
    for entry in mapping if isinstance(mapping, list) else ():
        for place in (entry.get(key) or ()) if isinstance(entry, dict) else ():
            if isinstance(place, int) and _str(entry.get("name"), NAME_CAP):
                out[place] = entry["name"][:NAME_CAP]
    return out


def _video_refs(start, end, photos, clips, audios, continued, mapping=None) -> list[tuple[Optional[str], Any]]:
    """A clip's files in the order the user thinks of them, each labelled by what it is there for."""
    names = {k: _named(mapping, k) for k in ("photos", "videos", "audios")}
    refs = [("Continues", continued), ("First frame", start), ("Last frame", end)]
    for key, rows, plain in (("photos", photos, "Reference"), ("videos", clips, "Reference"),
                             ("audios", audios, "Voice or music")):
        refs += [(names[key].get(n, plain), ref) for n, ref in enumerate(rows or (), 1)]
    return refs


# --------------------------------------------------------------------------- the takes


def _action(kind: str, model: Any) -> str:
    """What a started row does: its model says an edit, an upscale or a change from a clip made anew."""
    if kind == "image" or not isinstance(model, str):
        return "generate"
    from app.services.videos import models

    if model == models.EDIT_MODEL:
        return "edit"
    if models.upscaler_of(model) is not None:
        return "upscale"
    return "change" if models.changer_of(model) is not None else "generate"


def _label(kind: str, value: Any) -> Optional[str]:
    """The model's name: a quote's ``{id, label}`` or a row's id; an edit names none (no model made it)."""
    if isinstance(value, dict):
        return _str(value.get("label"), 60)
    if not isinstance(value, str):
        return None
    if kind == "image":
        from app.services.images.models import model_label

        return _str(model_label(value), 60)
    from app.services.videos import models

    return None if value == models.EDIT_MODEL else _str(models.model_label(value), 60)


def _media(kind: str, body: dict) -> Optional[dict]:
    made = body.get(kind)
    if not isinstance(made, dict):
        return None
    src = media._image_src(made.get("url"))
    return _compact({
        "src": src, "preview": "blocked" if src is None else None,
        "width": _int(made.get("width")), "height": _int(made.get("height")),
        "duration_seconds": _num(made.get("duration_seconds"), 1), "size_bytes": _int(made.get("file_size")),
        "asset_id": _uuid(made.get("asset_id")), "media_id": _uuid(made.get("media_id")),
    })


def _reason(kind: str, body: dict) -> str:
    """Why a take was not made, in one plain line."""
    from app.services.llm.local_ai import media_failure_line

    code = body.get("error_code")
    local = media_failure_line(code, body.get("model")) if isinstance(code, str) else None
    if local:
        return local
    if kind == "image":
        return IMAGE_FAILED_REASONS.get(code, IMAGE_FAILED_OTHER)
    from app.services.videos import edit, models

    if body.get("model") == models.EDIT_MODEL:
        return edit.FAILURES.get(code, "Postory couldn't make this edit.")
    return VIDEO_FAILED_REASONS.get(code, VIDEO_FAILED_OTHER)


def _item(kind: str, body: dict, started_at: Optional[str] = None) -> Optional[dict]:
    """One take as the card draws it, from its read (``read_row``)."""
    status = {"pending": "pending", "succeeded": "done", "failed": "failed"}.get(body.get("status"))
    if status is None:
        return None
    return _compact({
        "id": _uuid(body.get("generation_id")), "status": status, "started_at": started_at,
        "credits_charged": _num(body.get("credits_charged")) if status != "pending" else None,
        "media": _media(kind, body) if status == "done" else None,
        "reason": _reason(kind, body) if status == "failed" else None,
    })


def _row(db, kind: str, user_id, generation_id: Any):
    found = _uuid(generation_id)
    if found is None:
        return None
    if kind == "image":
        from app.models.image_generation import ImageGeneration as Model
    else:
        from app.models.video_generation import VideoGeneration as Model
    return db.query(Model).filter(Model.id == UUID(found), Model.user_id == user_id).first()


def _expected(kind: str, row) -> int:
    if kind == "image":
        return IMAGE_EXPECTED_SECONDS
    from app.services.videos.models import expected_seconds

    return expected_seconds(row.model, row.duration_s, row.resolution)


def _read_row(kind: str, db, row) -> dict:
    if kind == "image":
        from app.mcp.image_ops import read_row
    else:
        from app.mcp.video_ops import read_row
    return read_row(db, row)


def _from_rows(db, kind: str, user_id, body: dict) -> dict:
    """What the rows know and the answer does not: the words, the start, the files, every take."""
    row = _row(db, kind, user_id, body.get("generation_id"))
    if row is None:
        return {}
    if kind == "image":
        refs = [(None, r) for r in row.references or ()]
    else:
        clips = row.reference_videos
        refs = []
        if _action(kind, row.model) != "generate":  # the clip it works on, not one it is made like
            refs = [("Your video", clip) for clip in clips or ()]
            clips = None
        refs += _video_refs(row.start_ref, row.end_ref, row.reference_photos, clips, row.reference_audios,
                            row.continue_ref)
    refs = _with_names(db, user_id, refs)
    sources, more = _sources(db, user_id, refs)
    takes = []
    for take_id in (body.get("variant_ids") or ())[:4]:
        take = row if str(row.id) == str(take_id) else _row(db, kind, user_id, take_id)
        if take is not None:
            takes.append(_item(kind, _read_row(kind, db, take), take.created_at.isoformat()))
    return {
        "prompt": _str((row.prompt or "").strip(), PROMPT_CAP),
        "started_at": row.created_at.isoformat() if row.created_at is not None else None,
        "expected_seconds": _expected(kind, row),
        "sources": sources or None, "more_sources": more or None,
        "items": [t for t in takes if t is not None] or None,
    }


# --------------------------------------------------------------------------- the two modes


def _offers(rows: Any, chosen: Any) -> Optional[list[dict]]:
    """An upscale's or a change's models: name, price, time, the one this price is for; those that cannot take the
    video are left out."""
    out = [_compact({
        "label": _str(r.get("label"), 60), "price_credits": _num(r.get("price_credits")),
        "expected_seconds": _int(r.get("expected_seconds")),
        "chosen": True if isinstance(chosen, dict) and r.get("key") == chosen.get("key") else None,
    }) for r in rows if isinstance(r, dict) and not r.get("refusal")] if isinstance(rows, list) else []
    return out if len(out) > 1 else None


def _cannot(upscalers: Any) -> list[str]:
    """Why an upscaler is not among the choices: the video is past the longest it takes."""
    return [f"{r['label']} takes videos up to {r['max_seconds']} s." for r in upscalers or ()
            if isinstance(r, dict) and r.get("refusal") == "upscale_too_long" and _str(r.get("label"), 60)
            and _int(r.get("max_seconds"))] if isinstance(upscalers, list) else []


def _upscale_max() -> int:
    """The longest video any upscaler takes, its parts together: past it the card offers no Make it 1080p."""
    from app.services.videos.models import UPSCALERS

    return max(u.max_seconds for u in UPSCALERS.values())


def _start(tool: str, body: dict, record: dict) -> Optional[dict]:
    """What the card's Generate button calls: the same tool with this price's one-time confirmation, which a second
    press only replays ("…"). The button names the price and works on the
    user's own click alone, so the press is their yes; waiting for the model to carry it failed in ChatGPT, which
    lost the app on the next turn and drew with its own tool (live 12-12). ``key`` is the started row's own key, by
    which a chat opened again reads what came of the price; it starts nothing."""
    from app.mcp import change_ops, image_ops, upscale_ops, video_ops

    token, expires_at = body.get("confirmation_token"), record.get("expires_at")
    ops = {"generate_image": image_ops, "generate_video": video_ops, "upscale_video": upscale_ops,
           "change_video": change_ops}.get(tool)
    if ops is None or not isinstance(token, str) or not expires_at or record.get("state") != "approved":
        return None
    return {"tool": tool, "token": token, "key": str(ops.key_for(token, record.get("grant_id"))),
            "read": IMAGE_TOOLS[1] if ops is image_ops else VIDEO_TOOLS[1], "expires_at": expires_at}


def _quote(db, tool: str, kind: str, user_id, body: dict, arguments: dict) -> dict:
    from app.mcp import confirm_store

    try:  # the quote as minted: its words with the elements put in and every file it is made from
        record = confirm_store.peek(body.get("confirmation_token")) or {}
    except Exception:  # noqa: BLE001 — the card draws the answer's own facts
        record = {}
    prompt = arguments.get("prompt") or record.get("request_prompt") or record.get("prompt")
    video = record.get("video") or body.get("video")
    if tool in ("upscale_video", "change_video"):
        refs = [("Your video", video), *(("Reference", p) for p in record.get("photos") or ())]
    elif kind == "image":
        refs = [("Style example" if isinstance(r, dict) and r.get("role") == "example" else None, r)
                for r in record.get("references") or ()]
    else:
        refs = _video_refs(record.get("start"), record.get("end"), record.get("reference_photos"),
                           record.get("reference_videos"), record.get("reference_audios"),
                           record.get("continue_video"), record.get("element_map"))
    sources, more = _sources(db, user_id, _with_names(db, user_id, refs)) if user_id is not None else ([], 0)
    expected = _int(body.get("takes_seconds"))
    if expected is None and kind == "image":
        expected = IMAGE_EXPECTED_SECONDS
    elif expected is None and isinstance(body.get("model"), dict):
        from app.services.videos.models import expected_seconds

        expected = expected_seconds(body["model"].get("id"), _int(body.get("duration")) or 0, body.get("resolution"))
    # A long video's split (``upscale.split_note``) stands first: what the yes is to.
    said = [_str(body.get("split_note"), 400), _references_add(body), *(_str(x, 240) for x in body.get("left_out_notes") or ()),
            *_cannot(body.get("upscalers"))]
    notes = [n for n in said if n][:NOTES_MAX]
    source = body.get("video") if isinstance(body.get("video"), dict) else {}
    return {
        "model": _label(kind, body.get("model") or body.get("upscaler") or body.get("changer")),
        "prompt": _str(prompt.strip(), PROMPT_CAP) if isinstance(prompt, str) else None,
        "price_each_credits": _num(body.get("price_each_credits")), "variants": _int(body.get("variants")),
        "balance_credits": _num(body.get("balance_credits")), "expected_seconds": expected,
        "duration_seconds": _num(body.get("duration") or source.get("seconds"), 1),
        "resolution": "1080p" if tool == "upscale_video" else _str(body.get("resolution") or source.get("resolution"), 8),
        "sources": sources or None, "more_sources": more or None, "notes": notes or None,
        "start": _start(tool, body, record),
        "options": _offers(body.get("upscalers") or body.get("changers"),
                           body.get("upscaler") or body.get("changer")),
    }


def _references_add(body: dict) -> Optional[str]:
    """What the clips a video follows add to its price, and what it costs without them (a continuation has no without)."""
    added, price = _num(body.get("reference_videos_credits")), _num(body.get("price_credits"))
    if not added or price is None:
        return None
    many = len(body.get("reference_videos") or ()) > 1
    line = f"The reference video{'s add' if many else ' adds'} {added:g} of these credits."
    return line if body.get("continue_video") else (
        f"{line} Made from the prompt alone, it costs up to {price - added:g} and won't follow the original.")


def _saved(element) -> Optional[str]:
    """How the card names the element its sheet is saved as: ``@slug``."""
    slug = _str(element.get("slug"), 64) if isinstance(element, dict) else None
    return f"@{slug}" if slug else None


def _on_post(db, user_id, items: list[dict]) -> Optional[dict]:
    """The live post one made file is on, ``{status, link}``: the newest not archived. A card drawn again would offer
    "Use in a post" anew and make a second draft of the same file (ChatGPT, live 12-13)."""
    from app.models.post import Post
    from app.models.post_media import PostMedia

    asset_id = (items[0].get("media") or {}).get("asset_id") if len(items) == 1 else None
    if asset_id is None:
        return None
    row = (
        db.query(Post.id, Post.status).join(PostMedia, PostMedia.post_id == Post.id)
        .filter(PostMedia.asset_id == UUID(asset_id), PostMedia.status != "removed", Post.user_id == user_id,
                Post.status.in_(("draft", "scheduled")))
        .order_by(Post.created_at.desc()).first()
    )
    return {"status": row.status, "link": links.draft_url(row.id)} if row is not None else None


def generation_payload(tool: str, body: dict, arguments: Optional[dict], user_id=None) -> Optional[dict]:
    """An answer of any making tool → the card: priced, or its takes with their state."""
    kind = "image" if tool in IMAGE_TOOLS else "video"
    quoted = body.get("status") == "quote"
    item = None if quoted else _item(kind, body)
    if not quoted and item is None:
        return None
    payload = {
        "v": PAYLOAD_VERSION, "widget": "generation", "mode": "quote" if quoted else "run", "kind": kind,
        "action": ACTIONS.get(tool, "generate") if quoted else _action(kind, body.get("model")),
        "price_credits": _num(body.get("price_credits")),
        "aspect_ratio": _str(body.get("aspect_ratio"), 8),
        "resolution": _str(body.get("resolution"), 8),
        "sound": False if body.get("sound") is False else None,
        "destination": media._destination(body.get("destination"))
        or ({"type": "library", "link": links.media_library_url()} if quoted else None),
        "save_as": body.get("save_as") if body.get("save_as") in ("character", "location") else None,
        "saved": _saved(body.get("saved_element")),
    }
    db = _session() if user_id is not None else None
    try:
        if quoted:
            payload.update(_quote(db, tool, kind, user_id, body, arguments or {}))
            return _compact(payload)
        payload.update(
            read=IMAGE_TOOLS[1] if kind == "image" else VIDEO_TOOLS[1],
            model=_label(kind, body.get("model")), duration_seconds=_num(body.get("duration"), 1),
            replayed=True if body.get("replayed") is True else None,
            upscale_max_seconds=_upscale_max() if kind == "video" else None,
            elements_link=links.elements_url() if payload["save_as"] else None,
        )
        rows = _from_rows(db, kind, user_id, body) if db is not None else {}
        payload.update({k: v for k, v in rows.items() if k != "items"})
        payload["items"] = rows.get("items") or [_compact({**item, "started_at": rows.get("started_at")})]
        if db is not None and (payload["destination"] or {}).get("type") == "library":
            payload["on_post"] = _on_post(db, user_id, payload["items"])
        return _compact(payload)
    finally:
        if db is not None:
            db.close()


#: tool name → builder; each reads the caller's own rows (``payloads.CALLER_BUILDERS``).
BUILDERS: dict[str, Callable[..., Optional[dict]]] = {t: generation_payload for t in (*IMAGE_TOOLS, *VIDEO_TOOLS)}

__all__ = ["BUILDERS", "GENERATION_KEYS", "IMAGE_TOOLS", "ITEM_KEYS", "START_KEYS", "VIDEO_TOOLS", "generation_payload"]
