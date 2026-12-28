"""The ``backdrop`` action: "put this screenshot on our brand background", "smaller margins", "take the background
off" — free, at once, no AI: ``services/backdrops``, the same service as the app, MCP and API v1.

Each picture becomes the chat's next Photo N and a Media file (``video_frame_adapters``' way). With a ``target`` the
post's own picture is replaced in its place (``posts/media_swap``: the same attachment, its part, place and alt), or a
chat photo not on it yet joins it on its background; "undo" takes both back (``pipeline/media_undo``). A background
the user asks for anew is an ``image`` action before this one (``background_image``). :func:`check` is its gate; the
reply is the code's own line (``executor.answered_by_code``).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Optional

from app.agents.graph.agent_v2.actions import BackdropAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.services.backdrops import presets

logger = logging.getLogger(__name__)

NONE = "none"
_READY = ", ".join(f"{presets.PREFIX}{n}" for n in presets.NAMES)
HINTS = {
    "backdrop_nothing": "Name the pictures: photos (chat photo numbers), from_images, or target (a post that has some).",
    "backdrop_one_background": "One background: background, background_photo or background_image.",
    "no_such_background": "background: a slug from \"Their Elements\", a library image's id (get_my_settings part media), or "
                          f"one of {_READY}. A new one: an image action before this (chat_only, an empty scene), then "
                          "background_image = its number.",
    "backdrop_which_image": "That element has several images. Read it (get_my_settings part elements, its slug), look which of "
                            "its photos is the background, and send that as background_photo; not clear: ask.",
    "media_needs_target": "media ids go with the target post they are on.",
}
FAILED = {
    "image_not_found": "that picture is no longer available",
    "image_animated": "an animated picture can't go on a background",
    "image_unreadable": "I couldn't read that picture",
    "image_too_large": "that picture is too large",
    "background_required": "which background should it go on? One of your Elements, a picture in Media, a ready-made one "
                           f"({', '.join(presets.NAMES)}), or a new one I draw",
    "background_not_found": "I couldn't find that background",
    "background_unreadable": "I couldn't read that background picture",
    "background_which": "that element has several pictures: tell me which one is the background",
    "background_gone": "the background it was on was deleted: choose another one",
    "original_gone": "its original was deleted, so its background can't be changed",
}
OTHER = "I couldn't put it on the background: nothing was saved."
NOT_DRAWN = "The picture wasn't drawn, so nothing was put on a background."
NO_PICTURES = "That post has no picture to put on a background."
WENT_OUT = "it already went out, so its picture stays as it is"


@dataclass
class _Source:
    """A picture to frame: chat photo ``n`` (its attachment id), or the post's media ``id``."""

    id: str
    n: int = 0


@dataclass
class _Framed:
    source: _Source
    file: dict = field(default_factory=dict)
    #: The chat photo it already was (its number), or the new row the chat gets.
    n: int = 0
    row: Any = None
    asset_id: str = ""
    #: ``put``, ``changed`` (it was on a background already) or ``off``.
    did: str = "put"
    code: str = ""


def _photo_ids(state: Any) -> dict[int, str]:
    """The chat's live photos (no video, no audio): ``{number: attachment id}``."""
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.services.chat_attachments import registry

    return {int(e["n"]): str(e["id"]) for e in live_entries(state)
            if registry.is_photo(e) and not registry.expired(e)}


def _is_id(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def check(state: Any, n: int, action: BackdropAction, actions: list) -> list[dict]:
    from app.agents.graph.agent_v2.elements_index import ELEMENTS_KEY
    from app.agents.graph.agent_v2.validate import _part, _targets, error
    from app.agents.graph.agent_v2.video_adapters import HINTS as VIDEO_HINTS, _makes_photo

    def wrong(name: str, code: str, **extra: Any) -> dict:
        return {"action": n, "field": name, "code": code, "hint": HINTS.get(code) or VIDEO_HINTS[code], **extra}

    out: list[dict] = []
    if action.target.strip():
        out += _targets(state, n, [action.target], actions, "target")
        out += _part(state, n, action.target, action.part, actions)
    elif action.media:
        out.append(wrong("media", "media_needs_target"))
    elif not action.photos and not action.from_images:
        out.append(wrong("photos", "backdrop_nothing"))
    live = _photo_ids(state)
    out += [error(n, "photos", "no_such_photo", photo=p) for p in action.photos if p not in live]
    out += [wrong("from_images", "no_such_image", image=k) for k in action.from_images if not _makes_photo(actions, n, k)]
    named = action.background.strip()
    if sum(map(bool, (named, action.background_photo, action.background_image))) > 1:
        out.append(wrong("background", "backdrop_one_background"))
    if action.background_photo and action.background_photo not in live:
        out.append(error(n, "background_photo", "no_such_photo", photo=action.background_photo))
    if action.background_image and not _makes_photo(actions, n, action.background_image):
        out.append(wrong("background_image", "no_such_image", image=action.background_image))
    slug = named.lstrip("@")
    if named and slug.lower() != NONE and not _is_id(slug):
        if slug.startswith(presets.PREFIX):
            known = slug.removeprefix(presets.PREFIX) in presets.NAMES
        else:
            items = state.get(ELEMENTS_KEY)
            item = next((i for i in items if i.get("slug") == slug), None) if isinstance(items, list) else None
            known = item is not None or not isinstance(items, list)  # not read this turn: the service answers
            if item is not None and item.get("images", 1) > 1:
                out.append(wrong("background", "backdrop_which_image", background=named))
            known = known and (item is None or item.get("images", 1) > 0)
        if not known:
            out.append(wrong("background", "no_such_background", background=named))
    return out


def _frame(user_id: str, session_id: str, state: dict, post: Optional[dict], sources: list[_Source], media: list[str],
           wanted: dict) -> list[_Framed]:
    """Every picture on the background, saved in Media (blocking; its own DB session)."""
    from app.database import SessionLocal
    from app.models.chat_attachment import ChatAttachment
    from app.models.user import User
    from app.services.backdrops import service
    from app.services.chat_attachments import registry
    from app.services.chat_attachments.binding import bind
    from app.services.chat_attachments.library import from_library
    from app.services.images.versions import photo_assets

    out: list[_Framed] = []
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(user_id))
        if post is not None and not sources:
            sources = [_Source(i) for i in _pictures(db, user, post, media)]
        gone = registry.removed_ids(state)
        entries = [e for e in registry.registry(state) if str(e.get("id")) not in gone and not registry.expired(e)]
        held = photo_assets(db, user.id, entries)
        numbers = {held[str(e["id"])]: int(e["n"]) for e in entries if str(e["id"]) in held and registry.is_photo(e)}
        for source in sources:
            try:
                before = service.recipe_of(service.library_image(db, user, service._as_uuid(source.id)))
                made = service.put_on_background(db, user, source.id, wanted, source="chat")
            except service.BackdropRefused as exc:
                db.rollback()
                out.append(_Framed(source, code=exc.code))
                continue
            asset = made.asset
            did = "off" if not made.recipe else "changed" if before else "put"
            done = _Framed(source, did=did, asset_id=str(asset.id), file={
                "asset_id": str(asset.id), "name": asset.file_name, "media_type": "image", "duration_seconds": None,
                "url": asset.public_url})
            done.n = numbers.get(done.asset_id, 0)
            if not done.n:
                photo_id = bind(db, user.id, session_id, [from_library(db, user, asset.id).id])[0].id
                done.row = db.get(ChatAttachment, photo_id)
                db.expunge(done.row)
            out.append(done)
        return out
    finally:
        db.close()


def _pictures(db, user, post: dict, only: list[str]) -> list[str]:
    """The media ids of the images on the board post's card, part by part; ``only``: those of them."""
    from app.agents.graph.pipeline.media_undo import _rows
    from app.models.post_media import PostMedia
    from app.services.sessions.posts import card_post_id

    card = card_post_id(db, user, post)
    if card is None:
        return []
    images = {str(i) for (i,) in db.query(PostMedia.id).filter(
        PostMedia.post_id == uuid.UUID(str(card)), PostMedia.user_id == user.id, PostMedia.media_type == "image")}
    return [r["id"] for r in _rows(db, user.id, str(card)) if r["id"] in images and (not only or r["id"] in only)]


def _place(user_id: str, session_id: str, state: dict, post: dict, framed: list[tuple[_Framed, str]],
           part: int) -> tuple[str, bool, list[str], str]:
    """``(the card's DB post, its shadow made now, the photo ids that went on, why the rest did not)``: each picture in
    its own place on the post, or joined to it. Blocking; commits."""
    from fastapi import HTTPException

    from app.agents.tools.post_limits import turn_destination
    from app.database import SessionLocal
    from app.models.chat_attachment import ChatAttachment
    from app.models.post_media import PostMedia
    from app.models.user import User
    from app.services.chat_attachments import registry
    from app.services.chat_attachments.attach import (
        AttachRefused, _locked, attach_chat_photo, card_target, is_photo, photo_file_name, photo_platform,
    )
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.posts.media_swap import swap_media

    db = SessionLocal()
    card, created, on, why = "", False, [], ""
    numbers = {i: n for i, n in ((str(e["id"]), int(e["n"])) for e in registry.registry(state))}
    try:
        user = db.get(User, uuid.UUID(user_id))
        target, created = card_target(db, user, state, post)
        card = str(target.id)
        locked = _locked(db, user, target.id)
        release_for_owner_edit(db, user_id=user.id, post_id=locked.id)
        joining: list[ChatAttachment] = []
        media = db.query(PostMedia).filter(PostMedia.post_id == locked.id, PostMedia.user_id == user.id,
                                           PostMedia.status == "uploaded", PostMedia.media_type == "image").all()
        for item, photo_id in framed:
            photo = db.get(ChatAttachment, uuid.UUID(photo_id))
            if item.source.n:
                sent = db.get(ChatAttachment, uuid.UUID(item.source.id))
                places = [m.id for m in media if is_photo(m, sent)]
            else:
                places = [uuid.UUID(item.source.id)]
            if not places:
                joining.append(photo)
                continue
            for media_id in places:
                swap_media(db, user, locked.id, media_id, uuid.UUID(item.asset_id),
                           file_name=photo_file_name(photo, numbers[photo_id]))
            on.append(photo_id)
        db.commit()
        for photo in joining:
            photo_id = str(photo.id)
            attach_chat_photo(db, user, uuid.UUID(card), photo, number=numbers[photo_id], state=state, part=part,
                              platform=photo_platform(state, post, turn_destination(state)))
            on.append(photo_id)
    except AttachRefused as refused:
        db.rollback()
        why = WENT_OUT if (refused.fields or {}).get("went_out") else refused.message
    except HTTPException as exc:  # mid-publish, the picture changed meanwhile, a quota
        db.rollback()
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": exc.detail}
        why = str(detail.get("message") or "it can't be changed right now")
    finally:
        db.close()
    return card, created, on, why


def _photos(numbers: list[int]) -> str:
    from app.services.chat_attachments.registry import numbers_label

    return f"Photo{'s' if len(numbers) > 1 else ''} {numbers_label(numbers)}"


def said(framed: list[_Framed], numbers: list[int]) -> str:
    """The chat's own line: what became which Photo N."""
    lines = []
    for did in ("put", "changed", "off"):
        rows = [(f, n) for f, n in zip(framed, numbers) if f.did == did]
        if not rows:
            continue
        new, one = _photos([n for _f, n in rows]), len(rows) == 1
        was = [f.source.n for f, _n in rows if f.source.n]
        what = _photos(was) if len(was) == len(rows) else "the picture" if one else "the pictures"
        if did == "off":
            lines.append(f"Took the background off {what}: the original{'' if one else 's'} {'is' if one else 'are'} {new}.")
        else:
            # "on the background" alone was translated as moved to the back of the scene.
            verb = f"Added a background behind {what}" if did == "put" else f"Changed the background of {what}"
            lines.append(f"{verb}: {'it is' if one else 'they are'} {new} now, in Media too.")
    return " ".join(lines)


async def run_backdrop(ctx: Any, action: BackdropAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.edit_adapters import NOT_FOUND_LINE
    from app.agents.graph.agent_v2.media_data_adapters import _bump_media, _where
    from app.agents.graph.agent_v2.refs import resolve
    from app.agents.graph.agent_v2.video_adapters import _drawn
    from app.agents.graph.agent_v2.video_frame_adapters import _register
    from app.agents.graph.pipeline import media_undo
    from app.agents.graph.reply_language import localize_reply
    from app.agents.graph.schedule_cards import log_cards
    from app.services.chat_attachments import registry
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import refusal_code

    state = ctx.state
    user_id, session_id = str(state.get("_user_id") or ""), str(state.get("_session_id") or "")

    async def refused(text: str, code: str) -> ActionResult:
        return ActionResult(ok=False, noop=True, code=code, text=await localize_reply(state, text))

    post = None
    if action.target.strip():
        targets = await resolve(state, [action.target], made, on_board=True)
        post = next((p for p in state.get("posts") or [] if targets.board and str(p.get("id")) == targets.board[0]), None)
        if targets.code or post is None:
            yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
            return
    drawn = [_drawn(state, k) for k in action.from_images]
    behind = _drawn(state, action.background_image) if action.background_image else action.background_photo
    if not all(drawn) or (action.background_image and not behind):
        yield await refused(NOT_DRAWN, "not_drawn")
        return
    live = _photo_ids(state)
    sources = [_Source(live[n], n) for n in dict.fromkeys([*action.photos, *drawn]) if n in live]
    if (action.photos or drawn) and not sources:
        yield await refused(f"Nothing was changed: {FAILED['image_not_found']}.", "image_not_found")
        return
    background = live.get(behind, "") if behind else action.background.strip().lstrip("@")
    if behind and not background:
        yield await refused(f"Nothing was changed: {FAILED['background_not_found']}.", "background_not_found")
        return
    wanted = {"background": background or None, "shape": action.shape, "padding": action.padding,
              "corners": action.corners, "shadow": action.shadow}
    plain = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    try:
        results = await run_off_loop(_frame, user_id, session_id, plain, post, sources, list(action.media), wanted)
    except Exception as exc:  # noqa: BLE001 - a quota or storage refusal is the turn's line, not a crash
        code = refusal_code(exc)
        logger.warning("[GRAPH:v2] backdrop failed: %s", code, exc_info=not hasattr(exc, "status_code"))
        yield await refused(OTHER, code or "failed")
        return
    framed = [r for r in results if not r.code]
    lines = [f"Nothing was changed: {FAILED.get(r.code, r.code)}." if not framed else
             f"One picture was left as it is: {FAILED.get(r.code, r.code)}." for r in results if r.code]
    if not framed:
        yield await refused(" ".join(dict.fromkeys(lines)) or NO_PICTURES, results[0].code if results else "no_pictures")
        return
    numbers = [f.n or _register(state, f.row) for f in framed]
    ids = {int(e["n"]): str(e["id"]) for e in registry.registry(state)}
    by_id = registry.by_id(state)
    files = [{**f.file, "chat_photo_id": ids[n], "photo_n": n, "width": by_id[ids[n]].get("w"),
              "height": by_id[ids[n]].get("h"), "large": True} for f, n in zip(framed, numbers)]
    log_cards(state, [{"kind": "media_saved", "saved_files": files}])
    lines.insert(0, said(framed, numbers))
    ok = True
    if post is not None:
        post_id, where = str(post["id"]), _where(state, str(post["id"]))
        before = await media_undo.snapshot(state)
        plain = state.to_dict() if hasattr(state, "to_dict") else dict(state)
        card, created, on, why = await run_off_loop(
            _place, user_id, session_id, plain, post, [(f, ids[n]) for f, n in zip(framed, numbers)],
            max(1, action.part))
        if on or created:
            _bump_media(state, post_id, card, created)
        if on:
            marked = registry.marked_put_on_post(state, on)
            if marked is not None:
                state[registry.REGISTRY_KEY] = marked
            after = await media_undo.snapshot(state) if before is not None else None
            if after is not None:
                media_undo.record(state, before, after)
            lines.insert(1, f"{where[0].upper()}{where[1:]} shows {'it' if len(on) == 1 else 'them'} now.")
        if why:
            lines.insert(1, f"{'The rest was' if on else 'It was'} not put on {where}: {why.rstrip('.')}.")
        ok = not why
    logger.info("[GRAPH:v2] backdrop: %d picture(s), %d refused, post=%s ok=%s", len(framed), len(results) - len(framed),
                bool(post), ok)
    # ``photos``: a later action of the call starts on it (``from_images``, a video's ``start_image``).
    yield ActionResult(ok=ok, noop=True, photos=numbers, code="" if ok else "not_on_post",
                       text=await localize_reply(state, " ".join(lines)))


__all__ = ["HINTS", "check", "run_backdrop", "said"]
