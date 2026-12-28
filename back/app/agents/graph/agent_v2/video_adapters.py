"""The ``video`` action: an AI video the user asked for in words, started in the turn.

The composer's Video pill shows the price before the send, so the ask is the confirmation — but
for a ``confirm_first`` model (Seedance 2.x, "generation is really expensive"), or any
model when they ask to see it first (``check_first``: the model reads their words): its
card is offered, nothing started — the prompt the model would get written now with the skills, the settings and
the price on it (``sessions.video_turn.confirm_offer``), the reply ``video_offer_card.CONFIRM_LINE``; its Generate
starts it. Its
settings are what the words name (``named_settings.video_named``: model, length, shape, resolution, sound —
one the model can't make is said and nothing started, :func:`unmade_line`), else the pill's
(``TURN_VIDEO_DEFAULTS_KEY``), else the model's (:func:`choice`). Its frames are the chat
photos the action names — a number, or the picture an image action before it in the batch drew or the still its
``frame_at`` action took (``start_image``, ``reference_images``
/ ``end_image``: the photo that action registered, its ledger's ``photos``; none drawn, no video started) — else
this message's first photo is the start; its other photos are what is in the scene, never an end frame unless the
words name one (a gift photo made the clip's last frame; :func:`_frames`, never a video). With photos
in the scene and no frame named, the first photo joins them on a model that takes them, else the card offers its
two ways (:func:`_scene_photos`); its shape follows its start photo unless the words name one; its reference photos (``reference_photos``, a logo, a product the clip shows,
never a frame) go to a model that takes them (Seedance 2.x) — on one that takes none nothing starts and nothing is
drawn: the line and the card's two buttons offer that model or a frame drawn first, no prices
(:func:`no_reference_line`, :func:`_choice`). A frame never
goes with references (Seedance drops them unsaid): a frame and reference photos or a reference
video the user gave for this clip start nothing — the line offers the scene without the frame, or the frame
drawn with them in it (:func:`frame_reference_line`); what Video N brings on its own gives way to what this ask
names, and its references to its frame, said (:func:`_one_kind`); its reference audio (a beat, a voice,
a song — the library audio the action names, else the pill's, else Video N's) goes only to a model that takes it and
never beside a frame: this ask's audio on another model, or beside this ask's frame, starts nothing, said
(:func:`_audios`); its
post a board post, else the chat — or, for a post video's Edit, the post the pill names (``replace_post_id``),
the new clip taking the place of its video (``replace_media_id``, the swap Regenerate made). ``from_video`` ("redo Video 2 at night") starts from a
chat video N: its generation's model (a retired one's stand-in), settings, frames still the user's and
the skills they picked — the words' own settings and photos win, the pill's none — and, on a model that takes
one, the clip itself as the reference (``chat_video``); the agent's prompt is its words changed
(:func:`_from_video`). ``video_offer_card.build_card`` prices
it, ``sessions.video_turn.start_offer`` starts it with the card's ``offer_id`` — one key per turn and action
(:func:`_key`), so a re-run starts no second video — and the card is logged on the reply
(``schedule_cards.log_cards``): running, then Video N (``video_offers``). A refusal (credits, a frame the model
takes not…) is the reply's line and the card's failed state, nothing charged; the card's press
tries again. The turn bills as a conversation turn; the video bills itself.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any, AsyncIterator, Optional

from app.agents.graph.agent_v2 import library_videos
from app.agents.graph.agent_v2.actions import VideoAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

#: ``check_video``'s codes, the hint the agent gets.
HINTS = {
    "unknown_video_model": "model: leave it empty, or one of the names in its field.",
    "no_such_video": "A Video number this chat has, or a library video's file_id.",
    "no_such_image": "start_image / end_image / reference_images: N of an image or frame_at action before this one in "
                     "this call (from 1), or 0.",
    "two_frames": "One start and one end: start_photo or start_image, end_photo or end_image.",
    "photo_twice": "A photo is a frame (start_photo, end_photo) or a reference photo, not both.",
    "no_such_reference_video": "reference_videos: Video numbers this chat has, or library videos' file_ids.",
    "no_such_audio": "audio: an Audio number this chat has (\"7\"), a library audio id, or empty.",
}
#: An image action of the batch named as a frame drew no photo: the video is not started from words alone.
NOT_DRAWN_LINE = "The picture wasn't made, so I didn't start the video."
#: ``"$N"`` of a save_file action that saved a picture or an audio.
NOT_A_VIDEO_LINE = "The file I saved isn't a video, so I didn't start one from it."
#: ``replace`` for a post with several videos: which one gives its place is the user's to say.
WHICH_VIDEO_LINE = ("That post has more than one video, so I didn't start a new one. Remove the one you don't want from "
                    "the post, then ask me to add the new video there.")


def model_names() -> dict[str, str]:
    """``{chat name: model id}`` a video action may name: the API models', then each subscription model's while its
    provider is enabled for this user — read from the cards (``videos/catalog``)."""
    from app.services.videos.models import VIDEO_MODELS

    return {m.chat_key: mid for mid, m in VIDEO_MODELS.items()}


def model_id(name: str) -> str:
    """The chat name (or the id itself) as the model's id — a retired model's own old id, which its request then
    refuses ``model_retired`` naming the replacement; '' when it is none of them."""
    from app.services.videos.catalog.registry import by_chat_key, retired
    from app.services.videos.models import get_model

    name = str(name or "").strip().lower()
    if found := model_names().get(name):
        return found
    found = by_chat_key(name.replace(" ", "-")) or by_chat_key(name)
    if found and (retired(found) or get_model(found) is not None):
        return found
    return ""


def check_video(state: Any, n: int, action: VideoAction, actions: list) -> list[dict]:
    """Its post and photos are real; a model named is one we have."""
    from app.agents.graph.agent_v2.audio_edit_adapters import ref_errors
    from app.agents.graph.agent_v2.named_settings import check_video_settings
    from app.agents.graph.agent_v2.validate import _targets, error
    from app.agents.graph.pipeline.photo_notes import live_entries

    out: list[dict] = library_videos.ref_errors(n, action, actions)
    if out:
        return out
    if action.edit_parts:  # an edit only edits: its own gate (``video_edit_adapters``)
        from app.agents.graph.agent_v2.video_edit_adapters import check

        return out + check(state, n, action, actions)
    if action.upscale:  # Recreate in 1080p only recreates: its own gate (``video_upscale_adapters``)
        from app.agents.graph.agent_v2.video_upscale_adapters import check as check_upscale

        return out + check_upscale(state, n, action)
    if action.change:  # a change inside the clip only changes: its own gate (``video_change_adapters``)
        from app.agents.graph.agent_v2.video_change_adapters import check as check_change

        return out + check_change(state, n, action)
    if action.frame_at is not None:  # Save frame only takes a still: its own gate (``video_frame_adapters``)
        from app.agents.graph.agent_v2.video_frame_adapters import check as check_frame

        return out + check_frame(state, n, action)
    if action.target:
        out += _targets(state, n, [action.target], actions, "target")
    if action.model.strip() and not model_id(action.model):
        out.append({"action": n, "field": "model", "code": "unknown_video_model",
                    "hint": "model: leave it empty, or one of " + ", ".join(model_names()) + "."})
    else:
        out += check_video_settings(state, n, action)
    live = {e["n"] for e in live_entries(state)}
    if action.continue_video:
        if _video_entry(state, action.continue_video) is None:
            out.append({"action": n, "field": "continue_video", "code": "no_such_video", "hint": HINTS["no_such_video"],
                        "video": action.continue_video})
        if action.from_video or any((action.start_photo, action.end_photo, action.start_image, action.end_image)):
            out.append({"action": n, "field": "continue_video", "code": "continue_with_frame",
                        "hint": "A continuation starts where Video N ends: no from_video, start or end frame beside it."})
    if action.from_video and _video_entry(state, action.from_video) is None:
        out.append({"action": n, "field": "from_video", "code": "no_such_video", "hint": HINTS["no_such_video"],
                    "video": action.from_video})
    for field in ("start_photo", "end_photo"):
        if getattr(action, field) and getattr(action, field) not in live:
            out.append(error(n, field, "no_such_photo", photo=getattr(action, field)))
    for photo in action.reference_photos:
        if photo not in live:
            out.append(error(n, "reference_photos", "no_such_photo", photo=photo))
        elif photo in (action.start_photo, action.end_photo):
            out.append({"action": n, "field": "reference_photos", "code": "photo_twice", "hint": HINTS["photo_twice"],
                        "photo": photo})
    for video in action.reference_videos:
        if _video_entry(state, video) is None:
            out.append({"action": n, "field": "reference_videos", "code": "no_such_reference_video",
                        "hint": HINTS["no_such_reference_video"], "video": video})
    out += _too_long(state, n, action)
    out += ref_errors(state, n, "audio", action.audio, actions)
    for drawn in action.reference_images:
        if not _makes_photo(actions, n, drawn):
            out.append({"action": n, "field": "reference_images", "code": "no_such_image", "hint": HINTS["no_such_image"],
                        "image": drawn})
    for photo, field in (("start_photo", "start_image"), ("end_photo", "end_image")):
        drawn = getattr(action, field)
        if drawn and not _makes_photo(actions, n, drawn):
            out.append({"action": n, "field": field, "code": "no_such_image", "hint": HINTS["no_such_image"],
                        "image": drawn})
        elif drawn and getattr(action, photo):
            out.append({"action": n, "field": field, "code": "two_frames", "hint": HINTS["two_frames"]})
    return out


def _too_long(state: Any, n: int, action: VideoAction) -> list[dict]:
    """Clips to follow that run past what the chosen model follows: the agent hears it here, with their length, and
    cuts them in the same turn. Said at the card instead, it was the whole reply and a dead end."""
    from app.services.videos.models import REFERENCE_VIDEO_SLACK, get_model

    clips = [e for v in dict.fromkeys(action.reference_videos) if (e := _video_entry(state, v)) and e.get("seconds")]
    if not clips or action.from_video:
        return []
    row = get_model(model_id(action.model) if action.model.strip() else choice(state, action, None)["model"])
    total = sum(float(e["seconds"]) for e in clips)
    if row is None or not row.takes_reference_video or total <= row.max_reference_seconds + REFERENCE_VIDEO_SLACK:
        return []
    return [{"action": n, "field": "reference_videos", "code": "reference_too_long", "hint": TOO_LONG_HINT.format(
        videos=" and ".join(f"Video {e['n']}" for e in clips), seconds=round(total), model=row.label,
        most=row.max_reference_seconds)}]


async def _with_message_skills(state: Any, prompt: str) -> str:
    """The offer's words with the ``/slug`` of each general or video skill the user's message typed
    (a chip keeps its ``/slug`` in the words) and of each one the turn applies (a chip, or loaded with
    ``use_skill``: the agent chose it for this clip) that they do not type already: the card's
    Generate sends them, and the video applies them (``videos.skills.requested``). A failed
    read leaves the words as they are."""
    import uuid

    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.agents.shared.turn_skills import VIDEO_KINDS, active_skills
    from app.services.loop_safe_locks import run_off_loop

    turn = state.get(TURN_RECORD_KEY) if isinstance(state.get(TURN_RECORD_KEY), dict) else {}
    message, user_id = str(turn.get("message") or ""), state.get("_user_id")
    have = set(prompt.split())
    taken = [f"/{s['slug']}" for s in active_skills(state, VIDEO_KINDS) if s.get("slug") and f"/{s['slug']}" not in have]
    prompt = " ".join([*taken, prompt]).strip() if taken else prompt
    if "/" not in message or not user_id:
        return prompt

    def read() -> list[str]:
        from app.database import SessionLocal
        from app.services.sessions.turn_skills import typed_slugs
        from app.services.videos.skills import requested

        db = SessionLocal()
        try:
            have = set(typed_slugs(prompt))
            return [s["slug"] for s in requested(db, uuid.UUID(str(user_id)), message) if s["slug"] not in have]
        finally:
            db.close()

    try:
        slugs = await run_off_loop(read)
    except Exception:  # noqa: BLE001 - the offer stands on its words
        logger.error("[GRAPH:v2] the message's skills were not read for the video offer", exc_info=True)
        return prompt
    return " ".join([*(f"/{s}" for s in slugs), prompt]).strip() if slugs else prompt


TOO_LONG_HINT = ("{videos}: {seconds} s; {model} follows at most {most} s. Watch it for its scene changes "
                 "(watch_video), then cut it there: one edit_parts action a piece, free, all in one call with no copy in "
                 "it. The last one's next_step: once these are cut they write to go on, and you copy each piece; about "
                 "what all of it costs.")
NO_MODEL_LINE = ("Pick a video model first: open AI Video under the message box, choose a model, "
                 "then send your request again.")


def _model_chosen(state: Any, action: VideoAction, base: Optional[dict] = None) -> bool:
    """A chat video needs a model the user chose: the AI Video pill's
    (``video_defaults.model``, sent only once picked), one the words name, or — a remake — Video N's own, which
    only an AI video has (``base``: :func:`_from_video`; an uploaded clip's has no model), or the earlier
    part's of a video in parts (:func:`_series_settings`)."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    return bool(action.model or (isinstance(pill, dict) and pill.get("model")) or (base or {}).get("model"))


def _makes_photo(actions: list, n: int, drawn: int) -> bool:
    """Action ``drawn`` of this call, before action ``n``, makes a chat photo: an image drawn, or a video's still
    (``frame_at``, "…")."""
    if not 1 <= drawn < n:
        return False
    before = actions[drawn - 1]
    kind = getattr(before, "kind", "")
    return kind in ("image", "backdrop") or (kind == "video" and getattr(before, "frame_at", None) is not None)


async def run_video(ctx: Any, action: VideoAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.edit_adapters import NOT_FOUND_LINE
    from app.agents.graph.agent_v2.refs import resolve
    from app.agents.graph.pipeline.video_offer_card import CONFIRM_LINE, build_card, offer_line
    from app.agents.graph.reply_language import localize_reply
    from app.agents.graph.schedule_cards import log_cards

    action = await library_videos.with_saved(ctx, action)  # "$N": the video an earlier action of this call saved
    if action is None:
        yield ActionResult(ok=False, noop=True, code="no_saved_video", text=await localize_reply(ctx.state, NOT_A_VIDEO_LINE))
        return
    if action.audio:  # "$N": the Media file an earlier action of this call made or saved
        from app.agents.graph.agent_v2.audio_edit_adapters import with_saved

        action = action.model_copy(update={"audio": with_saved(ctx, action.audio)})
    if action.edit_parts:  # the chat's videos joined, trimmed or a part replaced: no model, no price
        from app.agents.graph.agent_v2.video_edit_adapters import run_edit

        async for result in run_edit(ctx, action, made):
            yield await _named_first(ctx.state, action, result)
        return
    if action.upscale:  # the chat's video recreated in 1080p: a paid upscaler, started at once
        from app.agents.graph.agent_v2.video_upscale_adapters import run_upscale

        async for result in run_upscale(ctx, action, made):
            yield await _named_first(ctx.state, action, result)
        return
    if action.change:  # something inside the chat's video changed: a paid changer, started at once
        from app.agents.graph.agent_v2.video_change_adapters import run_change

        async for result in run_change(ctx, action, made):
            yield await _named_first(ctx.state, action, result)
        return
    if action.frame_at is not None:  # the chat video's still as a chat photo: free, at once
        from app.agents.graph.agent_v2.video_frame_adapters import run_frame

        async for result in run_frame(ctx, action, made):
            yield await _named_first(ctx.state, action, result)
        return
    state = ctx.state
    if action.reference_images:  # the pictures or stills made earlier in this call, as its reference photos
        made_photos = [_drawn(state, image) for image in action.reference_images]
        if not all(made_photos):
            yield ActionResult(ok=False, noop=True, code="no_start_photo", text=await localize_reply(state, NOT_DRAWN_LINE))
            return
        action = action.model_copy(update={"reference_images": [], "reference_photos": list(dict.fromkeys(
            [*action.reference_photos, *made_photos]))})
    post = None
    if action.target:
        targets = await resolve(state, [action.target], made, on_board=True)
        board_id = targets.board[0] if targets.board and not targets.code else None
        post = next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == str(board_id)),
                    None) if board_id else None
        if post is None:
            yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
            return
    # The clip this one continues: its settings stand where the pill's would (the parts join on one
    # model, shape and resolution); the code continues it its model's way (``jobs.resolve_request``).
    continued = await _continued(state, action.continue_video) if action.continue_video else None
    if not action.from_video and not _model_chosen(state, action, continued or _series_settings(state, action)):
        yield ActionResult(ok=False, noop=True, code="no_video_model", text=await localize_reply(state, NO_MODEL_LINE))
        return
    replace = _replace(state, action, post)
    if replace is None and action.replace and post is not None:
        on_post = await _post_videos(state, post)
        if len(on_post) > 1:
            yield ActionResult(ok=False, noop=True, code="which_video", text=await localize_reply(state, WHICH_VIDEO_LINE))
            return
        replace = (post, on_post[0]) if on_post else None  # none on it: the new one simply goes on
    if replace is not None:
        post = replace[0]
    frames = _frames(state, action)
    if isinstance(frames, str):
        yield ActionResult(ok=False, noop=True, code="no_start_photo", text=await localize_reply(state, frames))
        return
    start, end, scene = frames
    named_frame = any((action.start_photo, action.end_photo, action.start_image, action.end_image))
    asked_audios = _asked_audios(state, action)
    # The chat videos the words name to follow ("camera like Video 6"), never Video N remade itself.
    chat_references = [r for r in _asked_references(state, action) if r["n"] != action.from_video]
    if not chat_references and not action.from_video:
        # None named: this message's videos are what it follows (a chat video's Edit sends the clip so,
        chat_references = _turn_videos(state)
    turn_photos: list = []
    if (asked_audios or chat_references or continued) and not action.reference_photos and not named_frame:
        # With audio or a reference video, this message's photos are what is in the scene, never frames: Seedance
        # takes audio only beside a reference photo or video, and drops both beside a frame.
        turn_photos = _turn_photos(state)
        start = end = None
        scene = []
    base = await _from_video(state, action.from_video) if action.from_video else None
    if action.from_video and not _model_chosen(state, action, base):
        yield ActionResult(ok=False, noop=True, code="no_video_model", text=await localize_reply(state, NO_MODEL_LINE))
        return
    base_lines: list[str] = []
    framed_now = start is not None or end is not None
    if base is not None:
        base_lines = base.pop("lines")
        if start is None and end is None:
            start, end = base["start"], base["end"]
    photos = turn_photos or _reference_photos(state, action, base)
    if isinstance(photos, str):
        yield ActionResult(ok=False, noop=True, code="reference_unavailable", text=await localize_reply(state, photos))
        return
    if base is None and scene:
        # This message's other photos are what is in the scene, beside the ones the words name.
        have = {str(p["id"]) for p in photos}
        photos = [*photos, *(p for p in scene if str(p["id"]) not in have)]
    choose = False  # a frame beside photos for the scene: refused, its two ways on the card (:func:`_choice`)
    if base is None and photos and start is not None and end is None and not named_frame:
        # The first photo was a frame only for want of words: with photos in the scene it joins them on a model that
        # takes them (a frame drops them there); on one that takes none the card offers both ways.
        from app.services.videos.models import DEFAULT_MODEL, get_model

        row = get_model(choice(state, action, None)["model"] or DEFAULT_MODEL)
        if row is not None and row.takes_reference_photos:
            photos, start, framed_now = [start, *photos], None, False
    if framed_now and photos and (action.reference_photos or (base is None and scene)):
        # A frame and photos to put into the scene: Seedance would drop the photos.
        choose = True
    as_is = action.prompt_as_is and bool(action.prompt.strip())
    # A finished prompt the agent wrote by the Video Director skill goes as it is: no /slug put before it, no writer.
    prompt = action.prompt.strip() if as_is else await _with_message_skills(
        state, action.prompt or (base or {}).get("prompt") or "")
    if base is not None and base["skills"] and not as_is:
        have = prompt.split()
        prompt = " ".join([*(f"/{s}" for s in base["skills"] if f"/{s}" not in have), prompt]).strip()
    settings = choice(state, action, base if base is not None else continued)
    references = settings.pop("reference_videos")
    # This ask's reference videos (the chat videos its words name, then the pill's), judged before Video N's inputs
    # are inherited or cleared: they stand over Video N's clip, and beside a frame of this ask they are refused
    # below.
    asked_references = _once([*chat_references, *(_pill_references(state) if base is not None else references)])
    if base is None:
        references = asked_references
    inherited_references = base is not None and not asked_references
    if base is not None and not choose:
        references = asked_references or references
        start, end, photos, references = _one_kind(action, settings["model"] or base.get("model") or "", start, end, photos,
                                                   references, base_lines, framed_now=framed_now,
                                                   asked_references=bool(asked_references))
    audios = [] if choose else asked_audios or list((base or {}).get("reference_audios") or [])
    if audios and (start is not None or end is not None):
        if asked_audios and framed_now:
            # This ask's frame and audio: Seedance would drop the audio.
            text = " ".join([*base_lines, frame_audio_line(start, end)])
            yield ActionResult(ok=False, noop=True, code="frame_with_references", text=await localize_reply(state, text))
            return
        if asked_audios:
            base_lines.append(f"Video {action.from_video}'s start photo is left out: a video that follows audio "
                              "doesn't start on one.")
            start = end = None
        else:
            base_lines.append(f"Video {action.from_video}'s audio is left out: a video that starts on a photo can't "
                              "follow audio.")
            audios = []
    # The shape follows the start photo unless the words name one (a 16:9 photo made 9:16 cut Saint
    # Nicholas out of the first frame); the pill's shape gives way, as the image pill's "Like the photo".
    ratio = None if named_choice(state, action).get("aspect") else _frame_ratio(state, start)
    # The photos of the elements this message names that no field placed: a model nobody fixed
    # gives way to one that puts them into the scene (Seedance, which offers its card first).
    elements = [] if choose or base is not None else _element_photos(state, [start, end, *photos])
    # The voices it names bring their sample when the card is made ready (``video_turn.confirm_card``):
    # a model nobody fixed gives way to one that speaks in it, as for the elements' photos.
    voices = 0 if choose or base is not None or start or end else await _voices(state)
    card, notes = build_card(prompt=prompt, **settings, start=start, end=end, post=post, offer_id=str(_key(state)),
                             # Beside a frame they are left out: no model is picked for them.
                             reference_photos=0 if choose else len(photos) + (0 if start or end else len(elements)),
                             reference_audios=len(audios) + voices, reference_videos=len(chat_references),
                             frame_ratio=ratio, prompt_as_is=as_is)
    notes = [*base_lines, *_library_lines(state, action), *notes]
    if card is None:
        yield ActionResult(ok=False, noop=True, code="no_video", text=await localize_reply(state, " ".join(notes)))
        return
    if continued is not None:
        card["video"]["continue_video"] = continued["ref"]
        notes.append(f"It continues Video {action.continue_video} from its last second.")
        notes += _tail_line(card, continued.get("clip_seconds"), action.continue_video)
    if elements:
        photos, element_lines = _with_element_photos(card, start, end, photos, elements)
        notes += element_lines
    if choose:
        from app.services.videos.models import get_model

        if get_model(card["video"]["model"]).takes_reference_photos:
            code, line = "frame_with_references", frame_reference_line(start, end, photos)
        else:
            # A model that takes no reference photo: the cheapest that does, or a frame drawn first.
            code, line = "reference_photo_not_supported", no_reference_line(card, [start or end, *photos])
        _choice(state, card, code, photos)
        yield ActionResult(ok=False, noop=True, code=code, text=await localize_reply(state, " ".join([*base_lines, line])))
        return
    if unmade := unmade_line(named_choice(state, action), card):
        # A resolution or "no sound" they asked for that this model can't make: said, nothing started.
        yield ActionResult(ok=False, noop=True, code="video_setting_not_supported",
                           text=await localize_reply(state, " ".join([*base_lines, unmade])))
        return
    if replace is not None:
        card["video"]["replace_media_id"] = replace[1]
    if audios:
        from app.services.videos.models import get_model

        if not get_model(card["video"]["model"]).takes_reference_audio:
            # Nothing paid unasked — the audio is never dropped (first: with it the message's photos
            # are what is in the scene); the model that takes it is offered.
            text = " ".join([*notes, no_audio_line(card)])
            yield ActionResult(ok=False, noop=True, code="reference_audio_not_supported",
                               text=await localize_reply(state, text))
            return
        card["video"]["reference_audios"] = audios
    if photos:
        from app.services.videos.models import get_model

        row = get_model(card["video"]["model"])
        if not row.takes_reference_photos:
            # Nothing paid unasked — no video, no picture drawn; both ways offered on the card.
            _choice(state, card, "reference_photo_not_supported", photos)
            text = " ".join([*notes, no_reference_line(card, photos)])
            yield ActionResult(ok=False, noop=True, code="reference_photo_not_supported",
                               text=await localize_reply(state, text))
            return
        if len(photos) > row.max_reference_photos:
            text = " ".join([*notes, f"{row.label} takes at most {row.max_reference_photos} photos to put into a "
                                     "video, so I didn't start it."])
            yield ActionResult(ok=False, noop=True, code="too_many_reference_photos",
                               text=await localize_reply(state, text))
            return
        card["video"]["reference_photos"] = photos
    if base is not None and not base.get("model"):
        from app.services.videos.models import get_model

        if not get_model(card["video"]["model"]).takes_reference_video:
            # An uploaded Video N remade is only its clip to follow: on a model that follows none it would be a
            # paid video with nothing of it, so it is refused as a named chat video is.
            text = " ".join([*notes, no_follow_line(card, [{"n": action.from_video}])])
            yield ActionResult(ok=False, noop=True, code="reference_video_not_supported",
                               text=await localize_reply(state, text))
            return
    if references:
        from app.services.videos.models import REFERENCE_VIDEO_SLACK, get_model

        row = get_model(card["video"]["model"])
        seconds = base.get("seconds") if inherited_references else None  # Video N's own clip's length
        if row.takes_reference_video and (start is not None or end is not None):
            # The pill's reference video and a frame (Video N's gave way to it in ``_one_kind``; this ask's stays).
            text = " ".join([*notes, frame_reference_line(start, end, [])])
            yield ActionResult(ok=False, noop=True, code="frame_with_references",
                               text=await localize_reply(state, text))
            return
        if not row.takes_reference_video and chat_references:
            # A chat video the words name to follow, on a model that follows none: nothing paid unasked (
            # as for photos) — the model that follows it offered, or the video without it.
            text = " ".join([*notes, no_follow_line(card, chat_references)])
            yield ActionResult(ok=False, noop=True, code="reference_video_not_supported",
                               text=await localize_reply(state, text))
            return
        if not row.takes_reference_video:
            if not inherited_references:
                notes.append(f"{row.label} doesn't follow a reference video, so I left it out.")
        elif seconds is not None and seconds > row.max_reference_seconds + REFERENCE_VIDEO_SLACK:
            # A clip the model made itself runs a hair long (15.072 s for 15 s): within the slack.
            notes.append(f"Video {action.from_video} is longer than {row.max_reference_seconds} seconds, so the "
                         "new one doesn't follow it as a reference.")
        else:
            card["video"]["reference_videos"] = references  # no card field: the start sends them, priced there
    from app.services.videos.models import get_model

    series = _series(action)
    if series is not None:
        card["video"]["series"] = series
    # Their own next step under the card ("…"),
    # said only when the video was offered or started: never over a refusal.
    after = f" {action.next_step.strip()}" if action.next_step.strip() else ""
    confirm_first = get_model(card["video"]["model"]).confirm_first
    if action.check_first or (confirm_first and not action.start_now):
        # Seedance 2.x, or any model they asked to see first (``check_first``, the model reads their
        # words): the card to check, nothing started; a refusal is the reply alone.
        code, confirmed = await _confirm(state, card)
        notes += [line for line in confirmed if line not in notes]
        if code:
            text = " ".join([*notes, await _refusal(state, code, card)])
            yield ActionResult(ok=False, noop=True, code=code, text=await localize_reply(state, text))
            return
        log_cards(state, [card])
        logger.info("[GRAPH:v2] video offered to confirm: %s %ss %s credits target=%s", card["video"]["model"],
                    card["video"]["duration_s"], card["video"]["price_credits"], card["video"]["target"])
        # Short of credits, Buy credits is the next step: their "press Generate" would point at a button that can't.
        short = await _short_line(state, card, made)
        yield ActionResult(ok=True, noop=True, offered=True,
                           text=await localize_reply(state, " ".join([*notes, CONFIRM_LINE, *([short] if short else [])]))
                           + ("" if short else after))
        return
    if confirm_first:
        # They asked to make it without confirming (``start_now``): the card made
        # ready as for its Generate — the reference set frozen, the prompt written — then started as the press
        # starts it, with that prompt as it is.
        code, confirmed = await _confirm(state, card)
        notes += [line for line in confirmed if line not in notes]
        if code:
            text = " ".join([*notes, await _refusal(state, code, card)])
            yield ActionResult(ok=False, noop=True, code=code, text=await localize_reply(state, text))
            return
        card["video"]["prompt"] = card["video"].get("sent_prompt") or card["video"]["prompt"]
        card["video"]["prompt_as_is"] = True
    started, code = await _start(state, card, None)
    notes += [line for line in _left_out_lines(card) if line not in notes]
    log_cards(state, [card])
    logger.info("[GRAPH:v2] video %s: %s %ss %s credits target=%s", code or "started", card["video"]["model"],
                card["video"]["duration_s"], card["video"]["price_credits"], card["video"]["target"])
    if code:
        text = " ".join([*notes, await _refusal(state, code, card)])
        yield ActionResult(ok=False, noop=True, code=code, text=await localize_reply(state, text))
        return
    text = " ".join([*notes, offer_line(card)])
    yield ActionResult(ok=True, noop=True, text=await localize_reply(state, text) + after)


#: This turn's offered video cards' credits together (``{"turn", "credits"}``): the last one's reply says when the
#: balance can't pay them.
OFFERED_KEY = "_v2_video_offered"


def _balance(user_id: Any) -> Optional[int]:
    """What the user can spend now, in whole credits (what the card and the header show); None when nothing limits
    them or it can't be read. Blocking: its own DB session, through ``run_off_loop``."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.plan_limits import enforcement_active
    from app.services.publish_credits import publish_credits_available

    try:
        with SessionLocal() as db:
            user = db.get(User, user_id) if user_id else None
            if user is None or not enforcement_active(user):
                return None
            left = publish_credits_available(db, user)
            return None if left == float("inf") else max(0, int(left))
    except Exception:  # noqa: BLE001 - a line in the reply, never a gate
        logger.warning("[GRAPH:v2] credits unread for the video line", exc_info=True)
        return None


async def _credits_left(state: Any) -> Optional[int]:
    """The balance read now — never the turn's ``TURN_CREDITS_LEFT_KEY``: that one takes the message's price off,
    and a turn that only offers a card is free, so it said 15 where the card's hover said 20 (live 12-11)."""
    from app.services.loop_safe_locks import run_off_loop

    user_id = state.get("_user_id")
    return await run_off_loop(lambda: _balance(user_id))


async def _short_line(state: Any, card: dict, made: dict) -> str:
    """Under the last video card this turn offers, when the credits left can't pay this turn's offered cards: what
    they cost together, what is left and the Buy credits link ("…"
    chat 42794592: two 152-credit parts, 91 left, the reply said nothing);
    "" otherwise. Said by code: the per-turn Credits rule alone was not followed there."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, turn_id
    from app.agents.shared.constants import TURN_TRIAL_LEFT_KEY
    from app.plans import TRIAL_VIDEO_MAX_CREDITS
    from app.services.sessions.video_turn import refusal_line
    from app.services.turn_credits import buy_link, plan_link

    turn = turn_id(state, None)
    kept = state.get(OFFERED_KEY)
    before = int(kept.get("credits") or 0) if isinstance(kept, dict) and kept.get("turn") == turn else 0
    price = int(card["video"].get("price_credits") or 0)
    total = before + price
    state[OFFERED_KEY] = {"turn": turn, "credits": total}
    batch = state.get(BATCH_KEY)
    raw = list(batch.get("actions") or []) if isinstance(batch, dict) else []
    if any(isinstance(a, dict) and a.get("kind") == "video" for a in raw[len(made) + 1:]):
        return ""
    trial = state.get(TURN_TRIAL_LEFT_KEY)
    if isinstance(trial, dict) and (price > TRIAL_VIDEO_MAX_CREDITS or trial.get("videos", 0) < 1):
        # The trial would refuse it at the press: said under the card.
        return refusal_line("trial_limit", card)
    left = await _credits_left(state)
    if left is None or total <= left:
        return ""
    what = f"This video needs {total} credits" if total == price else f"These videos need {total} credits together"
    link = plan_link() if isinstance(trial, dict) else buy_link(total, left)
    return f"{what} and you have {left}. {link}"


async def _refusal(state: Any, code: str, card: dict) -> str:
    """A refused video's line; refused for credits, with what is left and the Buy credits link."""
    from app.agents.shared.constants import TURN_TRIAL_LEFT_KEY
    from app.services.sessions.video_turn import refusal_line
    from app.services.turn_credits import buy_link, plan_link

    line = refusal_line(code, card)
    left = await _credits_left(state) if code == "credit_limit" else None
    if left is None:
        return line
    link = plan_link() if state.get(TURN_TRIAL_LEFT_KEY) else buy_link(float(card["video"].get("price_credits") or 0), left)
    return f"{line} You have {left}. {link}"


def _series(action: VideoAction) -> Optional[dict]:
    """``{title, part, of}`` of a video in parts: what the card and the turn's series block read; None
    for a video on its own."""
    if not action.part or not action.of or action.part > action.of:
        return None
    return {"title": " ".join(action.series.split())[:80], "part": action.part, "of": action.of}


def choice(state: Any, action: VideoAction, base: Optional[dict] = None) -> dict:
    """``build_card``'s settings: what the words name (``named_settings.video_named``), else Video N's for a
    ``from_video`` action (``base``, :func:`_from_video`: the pill's none), else the Video pill's
    (``TURN_VIDEO_DEFAULTS_KEY``), else the model's (``build_card``). A length the words name
    over the pill's model may move to a model that makes it; the words' model, or the pill's with its own length,
    stays."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    pill = pill if isinstance(pill, dict) else {}
    if base is None:
        # A later part of a video in parts keeps its earlier part's settings over the pill (a part made
        # on the panel's settings changed the video; "Make part 2" lost its model).
        pill = {**pill, **(_series_settings(state, action) or {})}
    kept = base if base is not None else pill  # Video N's settings stand where the pill's would
    if base is not None and not base.get("model"):
        # An uploaded clip remade has no settings of its own: the pill's, with the clip itself to follow (
        # Seedance showed 5 s · 720p for a pill of 6 s · 480p).
        kept = {**pill, "reference_videos": base.get("reference_videos") or []}
    named = named_choice(state, action)
    # An uploaded clip remade has no model of its own: the pill's, the one the user picked.
    model = named.get("model") or str(kept.get("model") or "") or str(pill.get("model") or "")
    if base is not None and not named.get("model") and _pill_model_follows(pill):
        # A remake with the pill's reference videos is made on the pill's model, the one the user sees and picked
        # them with: Video N's model would drop them (Grok left them out and started at once). A model
        # that takes them checks first (Seedance), so nothing paid starts unasked.
        model = str(pill["model"])
    return {
        "model": model,
        "model_fixed": bool(named.get("model")) or (bool(model) and not named.get("seconds")),
        "seconds": named.get("seconds") or int(kept.get("duration_s") or 0),
        "aspect": named.get("aspect") or kept.get("aspect"),
        "resolution": named.get("resolution") or kept.get("resolution"),
        "sound": named["sound"] if "sound" in named else kept.get("sound"),
        "reference_videos": [r for r in kept.get("reference_videos") or [] if isinstance(r, dict)],
    }


def _series_settings(state: Any, action: VideoAction) -> Optional[dict]:
    """The settings of this series' latest earlier card in the chat (the same title, another part), None when the
    action is no part of one or the chat has none."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    series = _series(action)
    if series is None or not series["title"]:
        return None
    found = None
    for entry in state.get(ACTION_CARDS_LOG_KEY) or []:
        for card in (entry.get("cards") or []) if isinstance(entry, dict) else []:
            video = card.get("video") if isinstance(card, dict) else None
            mine = (video or {}).get("series")
            if (isinstance(mine, dict) and str(mine.get("title") or "").lower() == series["title"].lower()
                    and mine.get("part") != series["part"] and video.get("model")):
                found = video
    if found is None:
        return None
    return {k: found[k] for k in ("model", "duration_s", "aspect", "resolution", "sound") if found.get(k) is not None}


def named_choice(state: Any, action: VideoAction) -> dict:
    """What this message's words name for the video (``named_settings.video_named``): they beat the Video pill's
    and Video N's settings."""
    from app.agents.graph.agent_v2.named_settings import video_named

    return video_named(state, action)


def unmade_line(named: dict, card: dict) -> Optional[str]:
    """The line when the card's model can't make a resolution, or a video without sound, that the words name: nothing
    is started on another one unasked ("480p" made 720p at its higher price). The models that can, named;
    None when the card is what they asked for."""
    from app.services.videos.models import VIDEO_MODELS, get_model

    row = get_model(card["video"]["model"])
    resolution = named.get("resolution")
    if resolution and resolution != card["video"]["resolution"]:
        makers = [m.label for m in VIDEO_MODELS.values() if resolution in m.resolutions]
        line = (f"{row.label} doesn't make {resolution} videos (only {', '.join(row.resolutions)}), so I didn't "
                "start it.")
        return line + (f" {_and(makers)} can make it." if makers else "")
    if named.get("sound") is False and card["video"]["sound"]:
        quiet = [m.label for m in VIDEO_MODELS.values() if False in m.sound_options]
        return (f"{row.label} always makes videos with sound, so I didn't start it."
                + (f" {_and(quiet)} can make it without sound." if quiet else ""))
    return None


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def _video_entry(state: Any, n: Any) -> Optional[dict]:
    """The chat's live video N (an AI one or an upload), or None. A ``"$N"`` is met only by the gates, before its
    file is saved: it stands for one (``library_videos.ref_errors`` proved its action, ``with_saved`` puts the number
    in before the run)."""
    if isinstance(n, str):
        return {"n": 0, "id": "", "name": "", "mime": "video/"}
    from app.agents.graph.pipeline.photo_notes import live_entries

    return next((e for e in live_entries(state) if e["n"] == n and str(e.get("mime")).startswith("video/")), None)


def _library_lines(state: Any, action: VideoAction) -> list[str]:
    """The library videos the action named by their file (``library_videos``), each with the number the card shows:
    the user never attached them, so "Video 1" alone would say nothing to them."""
    out = []
    for n in dict.fromkeys([action.continue_video, action.from_video, *action.reference_videos,
                            *(p.video for p in action.edit_parts)]):
        name = " ".join(str((_video_entry(state, n) or {}).get("name") or "").split())
        if name:
            out.append(f"Video {n} is \"{name[:80]}\" from your library.")
    return out


async def _named_first(state: Any, action: VideoAction, result: ActionResult) -> ActionResult:
    """What an edit, upscale, change or still says, the library videos it is made from named before it."""
    from app.agents.graph.reply_language import localize_reply

    lines = _library_lines(state, action)
    if not lines or not result.text:
        return result
    return dataclasses.replace(result, text=f"{await localize_reply(state, ' '.join(lines))} {result.text}")


def _audio_entry(state: Any, n: int) -> Optional[dict]:
    """The chat's live audio N (an MP3 / WAV sent in the chat), or None."""
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.services.chat_attachments import registry

    return next((e for e in live_entries(state) if e["n"] == n and registry.kind(e) == registry.AUDIO), None)


def _asked_references(state: Any, action: VideoAction) -> list:
    """The chat videos the action names to follow (``reference_videos``, "camera like Video 6"), each
    once, as ``[{kind: chat_video, id, n}]`` — their lengths are read and checked when the card is made ready
    (``video_turn.confirm_card`` → ``references.validate``, ``models.validate_references``)."""
    out: list[dict] = []
    for n in dict.fromkeys(action.reference_videos):
        entry = _video_entry(state, n)
        if entry is not None:
            out.append({"kind": "chat_video", "id": str(entry["id"]), "n": int(entry["n"])})
    return out


async def _post_videos(state: Any, post: dict) -> list[str]:
    """The board post's own videos (``PostMedia`` ids), read now: a turn before may have changed them."""
    from app.agents.graph.pipeline import post_media

    media = await post_media.load(state, [post])
    return [str(m["id"]) for m in media.get(str(post["id"])) or [] if m.get("type") == "video"]


def _replace(state: Any, action: VideoAction, post: Optional[dict]) -> Optional[tuple[dict, str]]:
    """A post video's Edit (the pill's ``replace_post_id`` / ``replace_media_id``): ``(the board
    post, the video it replaces)`` when the action names no other post and that post is on the board; else None
    (the clip goes where the action says)."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    pill = pill if isinstance(pill, dict) else {}
    post_id, media_id = str(pill.get("replace_post_id") or ""), str(pill.get("replace_media_id") or "")
    if not post_id or not media_id or (post is not None and str(post.get("id")) != post_id):
        return None
    board = next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == post_id), None)
    return (board, media_id) if board is not None else None


async def _from_video(state: Any, n: int) -> Optional[dict]:
    """Video N's inputs (``from_video``): ``{model, prompt, duration_s, aspect,
    resolution, sound, start, end, skills, reference_videos, reference_photos, reference_audios, seconds, lines}`` — read
    user-scoped from the
    generation that made it (none for an uploaded video: the clip alone), a gone frame left out and said, the clip as the reference ``{kind: chat_video, id}`` while it lives."""
    import uuid

    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.services.loop_safe_locks import run_off_loop

    entry = _video_entry(state, n)
    user_id = state.get("_user_id")
    if entry is None or not user_id:
        return None
    numbers = {str(e["id"]): e["n"] for e in live_entries(state)}

    def read() -> dict:
        from app.database import SessionLocal
        from app.models.video_generation import VideoGeneration
        from app.services import media_ai_inputs
        from app.services.videos.models import known_model

        db = SessionLocal()
        try:
            uid, clip_id = uuid.UUID(str(user_id)), str(entry["id"])
            clip = media_ai_inputs.resolve(db, uid, {"kind": "chat_video", "id": clip_id}, "reference")
            out: dict = {"lines": [], "skills": [], "start": None, "end": None, "seconds": None,
                         "reference_videos": [], "reference_photos": [], "reference_audios": []}
            if clip is not None and clip["available"]:
                out["reference_videos"] = [{"kind": "chat_video", "id": clip_id}]
                out["seconds"] = clip["seconds"]
            row = db.query(VideoGeneration).filter(
                VideoGeneration.user_id == uid, VideoGeneration.chat_attachment_id == uuid.UUID(clip_id),
            ).order_by(VideoGeneration.created_at.desc()).first()
            if row is None:
                return out
            gone = 0
            for side, ref in (("start", row.start_ref), ("end", row.end_ref)):
                found = media_ai_inputs.resolve(db, uid, ref, side) if ref else None
                if found is not None and found["available"]:
                    out[side] = {"kind": found["kind"], "id": str(found["id"]), "url": found["url"],
                                 "n": numbers.get(str(found["id"]))}
                elif ref:
                    gone += 1
            for ref in row.reference_photos or []:
                found = media_ai_inputs.resolve(db, uid, ref, "reference_photo")
                if found is not None and found["available"]:
                    out["reference_photos"].append({"kind": found["kind"], "id": str(found["id"]),
                                                    "url": found["url"], "n": numbers.get(str(found["id"]))})
                else:
                    gone += 1
            for ref in row.reference_audios or []:
                found = media_ai_inputs.resolve(db, uid, ref, "reference_audio")
                if found is not None and found["available"] and found["media_type"] == "audio":
                    out["reference_audios"].append({"kind": found["kind"], "id": str(found["id"])})
                else:
                    out["lines"].append(f"The audio Video {n} followed is gone, so it isn't used.")
            if out["start"] is None:
                out["end"] = None  # an end photo stands only behind its start
            if gone:
                out["lines"].append(f"A photo Video {n} was made from is gone, so it isn't used.")
            # The model it was made with as it stands now (a retired one's stand-in); a subscription model whose
            # provider is off now stays named, for the offer's typed refusal.
            current = known_model(row.model)
            out.update(
                model=current.id if current is not None else "", prompt=row.prompt,
                duration_s=row.duration_s, aspect=row.aspect, resolution=row.resolution, sound=row.sound,
                skills=[str(s["slug"]) for s in row.skills or []
                        if isinstance(s, dict) and s.get("slug") and not s.get("auto")],
            )
            return out
        finally:
            db.close()

    try:
        return await run_off_loop(read)
    except Exception:  # noqa: BLE001 - the video is made from the words alone
        logger.error("[GRAPH:v2] Video %s's inputs were not read", n, exc_info=True)
        return None


def _tail_line(card: dict, seconds: Optional[float], n: int) -> list[str]:
    """Seedance follows at most 15 s of a clip: a longer Video N goes as its last 15 s (``references.tail_of``),
    said on the card."""
    from app.services.videos.models import CONTINUE_BY_REFERENCE, REFERENCE_VIDEO_SLACK, continues_by, get_model

    row = get_model(card["video"].get("model") or "")
    if row is None or continues_by(row) != CONTINUE_BY_REFERENCE or seconds is None \
            or float(seconds) <= row.max_reference_seconds + REFERENCE_VIDEO_SLACK:
        return []
    return [f"{row.label} follows at most {row.max_reference_seconds} s of a video, so it takes the last "
            f"{row.max_reference_seconds} s of Video {n} and goes on from there."]


async def _continued(state: Any, n: int) -> Optional[dict]:
    """Video N a continuation starts from (``continue_video``): ``{ref: {kind: chat_video, id, n}}`` with the settings
    it was made with (``model``, ``duration_s``, ``aspect``, ``resolution``, ``sound`` — none for an upload: the
    pill's), as :func:`choice` reads a base; no inputs of it are inherited. None when it is not a live chat video."""
    entry = _video_entry(state, n)
    if entry is None:
        return None
    base = await _from_video(state, n) or {}
    kept = {key: base.get(key) for key in ("model", "duration_s", "aspect", "resolution", "sound") if base.get(key)
            not in (None, "")} if base.get("model") else {}
    if not kept.get("model") and state.get("_user_id"):
        # A library clip put into the chat has no generation of its own: its library file's (``jobs._made_with``).
        from app.services.loop_safe_locks import run_off_loop

        def made_with() -> Optional[str]:
            import uuid

            from app.database import SessionLocal
            from app.services.videos import jobs
            from app.services.videos.references import VideoRef

            db = SessionLocal()
            try:
                return jobs._made_with(db, uuid.UUID(str(state["_user_id"])), VideoRef("chat_video", uuid.UUID(str(entry["id"]))))
            finally:
                db.close()

        model = await run_off_loop(made_with)
        if model:
            kept["model"] = model
    return {**kept, "reference_videos": [], "ref": {"kind": "chat_video", "id": str(entry["id"]), "n": int(entry["n"])},
            "clip_seconds": entry.get("seconds") if isinstance(entry.get("seconds"), (int, float)) else None}


def _reference_photos(state: Any, action: VideoAction, base: Optional[dict]):
    """The chat photos the clip shows (``reference_photos``: ``[{kind, id, n, url}]``), else Video N's still live
    (``from_video``), else none — or the line why one named can't be (gone, expired, a video): the video is not
    made without what they asked to be in it."""
    from app.agents.graph.pipeline.image_offer_card import chat_photo_refs

    if not action.reference_photos:
        return list((base or {}).get("reference_photos") or [])
    refs, lines = chat_photo_refs(state, list(action.reference_photos))
    if len(refs) < len(set(action.reference_photos)):
        return " ".join([*(lines or ["A photo to put into the video isn't in this chat."]),
                         "So I didn't start the video."])
    return refs


def _named(photos: list[dict]) -> str:
    numbers = [f"Photo {p['n']}" if p.get("n") else "your photo" for p in photos]
    return numbers[0] if len(numbers) == 1 else ", ".join(numbers[:-1]) + " and " + numbers[-1]


def no_reference_line(card: dict, photos: list[dict]) -> str:
    """The line for reference photos on a model that takes none: both ways — the first model that
    takes them, or a frame drawn with them first brought to life on this model — with no prices (
    not credits in every line; the card that follows shows its price before anything is charged)."""
    from app.services.videos.catalog.registry import model_to_offer
    from app.services.videos.models import get_model

    row = get_model(card["video"]["model"])
    taker = model_to_offer("reference_photos", card["video"].get("resolution"))
    named, it = _named(photos), "it" if len(photos) == 1 else "them"
    return (f"{row.label} can only start a video from a photo, not put one into the scene. I can make it on "
            f"{taker.label} with {named} as {'it is' if len(photos) == 1 else 'they are'}, or first draw a frame "
            f"with {it} and bring that to life. Pick one below.")


def frame_reference_line(start: Optional[dict], end: Optional[dict], photos: list[dict]) -> str:
    """The line for a frame with references the user gave (Seedance drops references beside a frame;
    nothing started, nothing drawn): the two ways out — the scene with them in it and no frame, or the frame drawn
    with them in it and brought to life (reference photos); or the reference video without the frame, or the frame
    without it. No prices: the card that follows shows its price before anything is charged."""
    side = "start" if start is not None else "end"
    frame = _named([start if start is not None else end]) if start is not None or end is not None else "a photo"
    if photos:
        named, it = _named(photos), "it" if len(photos) == 1 else "them"
        return (f"A video can't {side} on {frame} and also put {named} into the scene: the frame wins and {named} "
                f"would be left out. I can make the scene with {named} in it and no {side} photo, or first draw a "
                f"{side} frame with {it} in it and bring that to life. Pick one below.")
    return (f"A video can't {side} on {frame} and also follow a reference video: the frame wins and the reference "
            f"would be left out. I can make it follow the reference video with no {side} photo, or {side} on "
            f"{frame} without the reference. Which would you like?")


def _one_kind(action: VideoAction, model: str, start, end, photos: list, references: list, lines: list[str], *,
              framed_now: bool = False, asked_references: bool = False):
    """Video N's remake takes a frame or references, never both: what this ask names stands and
    what Video N brings gives way — its frames to the reference photos or videos named now (``asked_references``:
    the pill's), else its references (its photos, and the clip itself on ``model`` when it takes one) to the frames
    (``framed_now``: this ask's photo, else Video N's) — each said in ``lines``. A frame and references both of
    this ask pass through unchanged: the caller refuses them. ``(start, end, photos, references)``."""
    from app.services.videos.models import get_model

    if start is None and end is None:
        return start, end, photos, references
    n = action.from_video
    row = get_model(model)
    follows = asked_references and bool(references) and row is not None and row.takes_reference_video
    if action.reference_photos or follows:
        if framed_now:
            return start, end, photos, references
        what = "puts photos into the scene" if action.reference_photos else "follows a reference video"
        lines.append(f"Video {n}'s start photo is left out: a video that {what} doesn't start on one.")
        return None, None, photos, references
    if photos:
        lines.append(f"Video {n}'s reference photos are left out: a video that starts on a photo can't also put "
                     "photos into the scene.")
    if references and row is not None and row.takes_reference_video:
        lines.append(f"It {'starts' if start is not None else 'ends'} on your photo, so it doesn't follow Video {n} "
                     "as a reference." if framed_now else
                     f"The new video starts on Video {n}'s photo, so it doesn't follow Video {n} as a reference.")
    # The pill's references on a model that takes none stay for the caller to say it leaves them out.
    return start, end, [], references if asked_references else []


def _pill_model_follows(pill: dict) -> bool:
    """The pill names a model the user picked (``video_defaults.model``: sent only once picked, the server's
    default never) that takes the reference videos the pill also sends."""
    from app.services.videos.models import get_model

    row = get_model(str(pill.get("model") or ""))
    return bool(row and row.takes_reference_video and any(isinstance(r, dict) for r in pill.get("reference_videos") or []))


def _pill_references(state: Any) -> list:
    """The reference videos the Video pill sends with this message (``TURN_VIDEO_DEFAULTS_KEY``)."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY

    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    refs = pill.get("reference_videos") if isinstance(pill, dict) else None
    return [r for r in refs or [] if isinstance(r, dict)]


def _asked_audios(state: Any, action: VideoAction) -> list:
    """This ask's reference audio, ``[{kind, id}]``: the audio the action names — a chat number (``"7"``: Audio 7,
    ``chat_audio``) or a library audio id — else the Video pill's (``TURN_VIDEO_DEFAULTS_KEY``), else
    the audio this message sent (an audio sent with a video ask is its sound); each is checked as the user's live
    MP3 / WAV when the card is made ready (``video_turn.confirm_card``)."""
    from app.agents.graph.pipeline.photo_notes import live_entries, this_turn_ids
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY
    from app.services.chat_attachments import registry

    named = []
    for item in action.audio:
        if item.isdigit():
            entry = _audio_entry(state, int(item))
            if entry is not None:
                named.append({"kind": "chat_audio", "id": str(entry["id"]), "n": int(entry["n"])})
        else:
            named.append({"kind": "library", "id": item})
    if named:
        return list({r["id"]: r for r in named}.values())
    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    refs = pill.get("reference_audios") if isinstance(pill, dict) else None
    pilled = [{"kind": r.get("kind"), "id": str(r.get("id"))} for r in refs or [] if isinstance(r, dict) and r.get("id")]
    if pilled:
        return pilled
    sent = set(this_turn_ids(state))
    return [{"kind": "chat_audio", "id": str(e["id"]), "n": int(e["n"])} for e in live_entries(state)
            if str(e["id"]) in sent and registry.kind(e) == registry.AUDIO and not registry.expired(e)]


def _turn_videos(state: Any) -> list:
    """This message's videos, in the order sent, as chat references ``[{kind: chat_video, id, n}]``."""
    from app.agents.graph.pipeline.photo_notes import live_entries, this_turn_ids
    from app.services.chat_attachments import registry

    by_id = {str(e["id"]): e for e in live_entries(state)
             if registry.kind(e) == registry.VIDEO and not registry.expired(e)}
    return [{"kind": "chat_video", "id": i, "n": int(by_id[i]["n"])} for i in this_turn_ids(state) if i in by_id]


def _turn_photos(state: Any) -> list:
    """This message's photos (never a video or an audio), in the order sent, as reference photos
    ``[{kind, id, n, url}]``."""
    from app.agents.graph.pipeline.image_offer_card import chat_photo_refs
    from app.agents.graph.pipeline.photo_notes import live_entries, this_turn_ids
    from app.services.chat_attachments import registry

    by_id = {str(e["id"]): e for e in live_entries(state) if registry.is_photo(e)}
    refs, _lines = chat_photo_refs(state, [int(by_id[i]["n"]) for i in this_turn_ids(state) if i in by_id])
    return refs


def no_audio_line(card: dict) -> str:
    """The line for reference audio on a model that takes none: nothing started; the cheapest model
    that takes it, or the video without the audio. No prices: the card that follows shows its price first."""
    from app.services.videos.catalog.registry import model_to_offer
    from app.services.videos.models import get_model

    row = get_model(card["video"]["model"])
    taker = model_to_offer("reference_audio", card["video"].get("resolution"))
    return (f"{row.label} can't follow audio, so I didn't start it. I can make it on {taker.label} with your audio, "
            f"or on {row.label} without it. Which would you like?")


def no_follow_line(card: dict, refs: list[dict]) -> str:
    """The line for a chat video the words name to follow on a model that follows none: nothing
    started; the model that follows it, or the video without it. No prices: the card that follows shows its price."""
    from app.services.videos.catalog.registry import model_to_offer
    from app.services.videos.models import get_model

    row = get_model(card["video"]["model"])
    taker = model_to_offer("reference_video", card["video"].get("resolution"))
    named = " and ".join(f"Video {r['n']}" for r in refs if r.get("n")) or "your video"
    return (f"{row.label} can't follow a reference video, so I didn't start it. I can make it on {taker.label} "
            f"following {named}, or on {row.label} without it. Which would you like?")


def _once(refs: list) -> list:
    """Each reference once (by its id), the first that named it."""
    out, seen = [], set()
    for ref in refs:
        if isinstance(ref, dict) and str(ref.get("id")) not in seen:
            seen.add(str(ref.get("id")))
            out.append(ref)
    return out


def frame_audio_line(start: Optional[dict], end: Optional[dict]) -> str:
    """The line for a frame with reference audio the user gave (Seedance drops the audio beside a frame;
    nothing started): the two ways out — the photo as a reference photo with the audio, or the frame alone."""
    side = "start" if start is not None else "end"
    frame = _named([start if start is not None else end])
    return (f"A video can't {side} on {frame} and also follow audio: the frame wins and the audio would be left out. "
            f"I can put {frame} into the scene with the audio and no {side} photo, or {side} on {frame} without the "
            "audio. Which would you like?")


def _drawn(state: Any, image: int) -> int:
    """The chat photo (its number) image action ``image`` of this batch drew — the first it registered, as its
    ledger entry keeps it (``executor``) — or 0 when it drew none (refused, failed)."""
    from app.agents.graph.agent_v2.executor import LEDGER_KEY

    ledger = state.get(LEDGER_KEY)
    entry = ((ledger.get("done") or {}) if isinstance(ledger, dict) else {}).get(str(image)) or {}
    photos = [int(p) for p in entry.get("photos") or [] if isinstance(p, int)]
    return photos[0] if photos else 0


def _drawn_now(state: Any) -> set:
    """Every chat photo (its number) this batch's image actions drew — none from a ledger an earlier turn left (the
    executor writes this turn's only after its first action), nor a video's still (``frame_at``: it holds none of
    this message's photos)."""
    from app.agents.graph.agent_v2.apply_tool import turn_id
    from app.agents.graph.agent_v2.executor import LEDGER_KEY

    ledger = state.get(LEDGER_KEY)
    if not isinstance(ledger, dict) or not ledger.get("turn") or ledger.get("turn") != turn_id(state, None):
        return set()
    done = ledger.get("done") or {}
    return {int(p) for entry in done.values() if isinstance(entry, dict) and entry.get("kind", "image") == "image"
            for p in entry.get("photos") or [] if isinstance(p, int)}


def _frames(state: Any, action: VideoAction):
    """``(start, end, scene)`` — the chat photos it starts and ends on: the ones the action names (a number, or
    the photo an image action before it drew: :func:`_drawn`), else this message's first photo as the start — and
    ``scene``, this message's other photos, what is in it: never an end frame unless the words name one (
    "…" became the clip's last frame; was 12-02, the second photo the end) — or the line why
    a named one can't be (a video, gone or expired; a picture not drawn: :data:`NOT_DRAWN_LINE`)."""
    from app.agents.graph.pipeline.image_offer_card import chat_photo_refs
    from app.agents.graph.pipeline.photo_notes import live_entries, this_turn_ids
    from app.services.chat_attachments import registry

    live = live_entries(state)
    by_id = {str(e["id"]): e for e in live if registry.is_photo(e)}
    # A photo the clip shows (a logo on the board) is never also its frame.
    sent = [int(by_id[i]["n"]) for i in this_turn_ids(state) if i in by_id
            and int(by_id[i]["n"]) not in action.reference_photos]
    named = []
    for photo, image in ((action.start_photo, action.start_image), (action.end_photo, action.end_image)):
        if image and not photo:
            photo = _drawn(state, image)
            if not photo:
                return NOT_DRAWN_LINE
        named.append(photo)
    if any(named):
        out = []
        for n in named:
            if not n:
                out.append(None)
                continue
            refs, lines = chat_photo_refs(state, [n])
            if not refs:
                # A video or an audio, or a photo gone or expired: only a live photo is a frame.
                what = next((registry.kind(e) for e in live if e["n"] == n), registry.PHOTO)
                if what != registry.PHOTO:
                    label = "Video" if what == registry.VIDEO else "Audio"
                    lines = [f"{label} {n} can't be a frame of a new video: only a photo can."]
                return " ".join(lines)
            out.append(refs[0])
        # A frame drawn this batch already holds this message's photos (they were the picture's references):
        # they go into it, never again into the scene ("Draw the start frame first" then refused).
        if any(n in _drawn_now(state) for n in named if n):
            return out[0], out[1], []
        scene, _lines = chat_photo_refs(state, [n for n in sent if n not in named])
        return out[0], out[1], scene
    refs, _lines = chat_photo_refs(state, sent)
    return (refs[0] if refs else None), None, refs[1:]


def _element_photos(state: Any, placed: list) -> list[dict]:
    """This message's elements photos (the ones its words name, ``registry.turn_photos``) that no field of the
    action placed — ``[{kind, id, n, url, slug, name}]``, in order."""
    from app.agents.graph.pipeline.image_offer_card import chat_photo_refs
    from app.services.chat_attachments import registry

    have = {str(p["id"]) for p in placed if p}
    marks = {str(p["id"]): p for p in registry.turn_photos(state).elements
             if p.get("by") == registry.BY_MESSAGE and str(p["id"]) not in have}
    if not marks:
        return []
    refs, _lines = chat_photo_refs(state, registry.photo_numbers(state, list(marks)))
    return [{**ref, "slug": marks[ref["id"]].get("slug") or "", "name": marks[ref["id"]].get("name") or ""}
            for ref in refs]


async def _voices(state: Any) -> int:
    """How many voice elements this message names (``video_turn.turn_elements``) hold a sample; 0 on a failed read
    (the card's model is then the one picked, and a voice it can't take is said when the card is made ready)."""
    import uuid

    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import turn_elements

    ids, user_id = turn_elements(state), state.get("_user_id")
    if not ids or not user_id:
        return 0

    def read() -> int:
        from app.database import SessionLocal
        from app.models.element import VOICE, Element

        db = SessionLocal()
        try:
            rows = db.query(Element.asset_ids).filter(Element.user_id == uuid.UUID(str(user_id)),
                                                      Element.id.in_([uuid.UUID(i) for i in ids]),
                                                      Element.category == VOICE).all()
            return sum(1 for (files,) in rows if files)
        finally:
            db.close()

    try:
        return await run_off_loop(read)
    except Exception:  # noqa: BLE001 - the card stands without it
        logger.error("[GRAPH:v2] the message's voices were not read for the video offer", exc_info=True)
        return 0


def _with_element_photos(card: dict, start: Optional[dict], end: Optional[dict], photos: list,
                         elements: list[dict]) -> tuple[list, list[str]]:
    """``(the reference photos with the elements' added, the lines for those left out)``: on a model that puts
    photos into the scene and with no frame, they join after the ones named, within its limit; else only their text
    goes and the line says so ("Grok Imagine Lite doesn't take @anna's photos — HappyWan does")."""
    from app.services.videos import element_refs
    from app.services.videos.models import FIRST_FRAME, LAST_FRAME, get_model

    row = get_model(card["video"]["model"])
    frames = [FIRST_FRAME] * (start is not None) + [LAST_FRAME] * (end is not None)
    left: dict[tuple, dict] = {}
    added = list(photos)
    for photo in elements:
        reason = (element_refs.FRAME if frames else element_refs.MODEL if not row.takes_reference_photos
                  else element_refs.LIMIT if len(added) >= row.max_reference_photos else None)
        if reason is None:
            added.append({k: photo[k] for k in ("kind", "id", "n", "url")})
            continue
        entry = left.setdefault((photo["slug"], reason), {"slug": photo["slug"], "name": photo["name"],
                                                          "kind": element_refs.PHOTO, "count": 0, "reason": reason})
        entry["count"] += 1
    return added, element_refs.notes(list(left.values()), row, frames)


def _left_out_lines(card: dict) -> list[str]:
    """What a started card's set left out of its elements' files (``video_turn.start_offer`` wrote it)."""
    from app.services.videos import element_refs
    from app.services.videos.models import FIRST_FRAME, LAST_FRAME, get_model

    video = card["video"]
    row = get_model(video.get("model") or "")
    if row is None or not video.get("left_out"):
        return []
    frames = [FIRST_FRAME] * bool(video.get("start_frame")) + [LAST_FRAME] * bool(video.get("end_frame"))
    return element_refs.notes(video["left_out"], row, frames)


def _frame_ratio(state: Any, frame: Optional[dict]) -> Optional[float]:
    """The start photo's width over height (a chat photo's ``w`` / ``h``), or None when unknown."""
    from app.agents.graph.pipeline.photo_notes import live_entries

    if frame is None:
        return None
    entry = next((e for e in live_entries(state) if str(e.get("id")) == str(frame.get("id"))), None)
    w, h = (entry or {}).get("w"), (entry or {}).get("h")
    return w / h if isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0 else None


def _choice(state: Any, card: dict, code: str, photos: list) -> None:
    """A refusal with two ways out (a photo to put into the scene on a model that takes none, or beside a frame): the
    card failed with ``code`` and the photos on it, logged on the reply — its buttons put each way in the composer
    (buttons, not a question to answer in words). Nothing started, nothing charged."""
    from app.agents.graph.schedule_cards import log_cards
    from app.services.sessions.video_turn import failed

    card["video"]["reference_photos"] = photos
    card["video"]["generation"] = failed(code, card)
    log_cards(state, [card])


def _key(state: Any):
    """This action's generation key, the card's ``offer_id``: one per turn and action (a re-run starts none)."""
    from app.agents.graph.agent_v2.apply_tool import turn_id
    from app.agents.shared.constants import RUN_SCOPE_KEY
    from app.services.sessions.video_turn import agent_key

    return agent_key(state.get("_user_id"), str(state.get("_session_id") or ""), turn_id(state, None),
                     str(state.get(RUN_SCOPE_KEY) or "a1"))


async def _start(state: Any, card: dict, refused: str | None) -> tuple[bool, str | None]:
    """The card's video started (its ``generation`` set, a board post's new shadow linked): ``(started, code)``;
    a refusal leaves the card failed with its code, nothing charged."""
    import uuid

    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import failed, start_offer

    code = refused
    generation = shadow = None
    if code is None:
        snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
        try:
            generation, code, shadow = await run_off_loop(
                lambda: start_offer(state.get("_user_id"), str(state.get("_session_id") or ""), snapshot, card,
                                    uuid.UUID(card["offer_id"])))
        except Exception:  # noqa: BLE001 - the card says it failed; the turn goes on
            logger.exception("[GRAPH:v2] the video was not started")
            code = "failed"
    _link_shadow(state, card, shadow)
    if generation is not None:
        card["video"]["price_credits"] = int(generation["price_credits"])  # the cap charged (a reference counted)
        card["video"]["generation"] = generation
    elif refused or not card["video"].get("generation"):  # else the refused start's own (its retry time)
        card["video"]["generation"] = failed(code or "failed", card)
    return code is None, code


def _link_shadow(state: Any, card: dict, shadow: str | None) -> None:
    """A board post's new shadow (made for the card's video): linked on the board, the card's draft."""
    if not shadow:
        return
    sid = card.get("session_post_id")
    state["posts"] = [{**p, "db_post_id": shadow} if isinstance(p, dict) and str(p.get("id")) == sid else p
                      for p in state.get("posts") or []]
    card["video"]["post_id"] = shadow


PERSON_STILL_HINT = (
    "{where} is a still of Video {video} and {who} is in this clip: Seedance refuses a still that shows a person (it "
    "takes a made-up person only from their Element, the Seedream drawing). For the next part of one video, or a new "
    "shot in the same place: {make} that draws the place with no one in it, then this video with reference_images "
    "[that image action] and {who} in the prompt, no start or end frame. Do it in this call, no question.")


FRAME_DROPS_ELEMENT_HINT = (
    "{field} is a frame and {who} is in this clip: a video that starts or ends on a photo uses no references, so "
    "{who}'s photos would be left out. Put that picture in {reference} instead, {who} in the prompt, no start or end "
    "frame; or leave {who} out if the picture is to start the clip.")


def _frame(action: VideoAction) -> Optional[tuple[str, str]]:
    """``(field, the reference field naming the same picture)`` of action's first start or end frame, else None."""
    for field, ref, value in (("start_photo", "reference_photos", action.start_photo),
                              ("end_photo", "reference_photos", action.end_photo),
                              ("start_image", "reference_images", action.start_image),
                              ("end_image", "reference_images", action.end_image)):
        if value:
            return field, f"{ref} [{value}]"
    return None


def _stills(state: Any, n: int, action: VideoAction, actions: list) -> list[tuple[str, int, str]]:
    """``(field, video N, how an image action names it)`` for each frame or reference photo of video action ``n``
    that is a still of a chat video: a photo marked so (``video_frame_adapters.FRAME_OF_KEY``), or a frame_at action
    of this call."""
    from app.agents.graph.agent_v2.video_frame_adapters import FRAME_OF_KEY
    from app.services.chat_attachments import registry

    entries = {e.get("n"): e for e in registry.registry(state)}
    out = []
    for field, numbers in (("start_photo", [action.start_photo]), ("end_photo", [action.end_photo]),
                           ("reference_photos", action.reference_photos)):
        for p in numbers:
            if p and (entries.get(p) or {}).get(FRAME_OF_KEY):
                out.append((field, int(entries[p][FRAME_OF_KEY]), f"an image action from_photos [{p}]"))
    for field, numbers in (("start_image", [action.start_image]), ("end_image", [action.end_image]),
                           ("reference_images", action.reference_images)):
        for k in numbers:
            before = actions[k - 1] if k and 1 <= k < n else None
            if before is not None and getattr(before, "kind", "") == "video" and getattr(before, "frame_at", None) is not None:
                out.append((field, int(before.from_video or 0), f"an image action from_images [{k}]"))
    return out


async def person_still_errors(state: Any, actions: list) -> list[dict]:
    """A start or end frame beside a character Element, on a model that takes reference photos: refused, the picture
    named as a reference instead, so the Element is not left out. And a video on a model that takes no person (``people_ok`` False: Seedance) with a still of a chat video as a frame
    or reference photo while its words name a character Element: refused with the way that works (Seedance would
    refuse the still as a real person at Generate; it trusts only Seedream's drawing from words). The agent plans again in the same turn. [] on a failed read."""
    from app.services.loop_safe_locks import run_off_loop
    from app.services.videos.models import DEFAULT_MODEL, get_model

    asked = []
    for n, action in enumerate(actions, 1):
        if not isinstance(action, VideoAction) or action.edit_parts or action.upscale or action.change \
                or action.frame_at is not None or action.from_video:
            continue
        row = get_model(model_id(action.model) if action.model.strip() else
                        choice(state, action, None)["model"] or DEFAULT_MODEL)
        stills = _stills(state, n, action, actions) if row is not None and not getattr(row, "people_ok", True) else []
        frame = _frame(action) if row is not None and getattr(row, "takes_reference_photos", False) else None
        if stills or frame:
            asked.append((n, action, stills, frame))
    if not asked:
        return []
    user_id = state.get("_user_id")

    def characters(words: str) -> list[str]:
        import uuid

        from app.database import SessionLocal
        from app.services.videos.element_refs import named

        db = SessionLocal()
        try:
            return [e.slug for e in named(db, uuid.UUID(str(user_id)), words) if e.category == "character"]
        finally:
            db.close()

    out = []
    for n, action, stills, frame in asked:
        try:
            slugs = await run_off_loop(lambda: characters(action.prompt))
        except Exception:  # noqa: BLE001 - the card stands; a refusal at Generate costs nothing
            logger.exception("[GRAPH:v2] the clip's elements were not read for its still")
            continue
        if not slugs:
            continue
        who = " and ".join(f"@{s}" for s in slugs)
        if not stills:
            field, as_reference = frame
            out.append({"action": n, "field": field, "code": "frame_drops_element",
                        "hint": FRAME_DROPS_ELEMENT_HINT.format(field=field, who=who, reference=as_reference)})
            continue
        field, video, make = stills[0]
        out.append({"action": n, "field": field, "code": "person_still", "hint": PERSON_STILL_HINT.format(
            where=f"{field}'s photo", video=video, who=who,
            make=make + ' with prompt "The same place exactly as in photo 1, with no one in it; nothing else changed."')})
    return out


async def _confirm(state: Any, card: dict) -> tuple[str | None, list[str]]:
    """A confirm-first model's card made ready to check (``video_turn.confirm_offer``): ``(its refusal code or
    None, the lines it says — an ``@slug`` item's videos left out beside a frame)``. Nothing is started or charged."""
    from app.services.loop_safe_locks import run_off_loop
    from app.services.sessions.video_turn import confirm_offer

    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    try:
        code, shadow, lines = await run_off_loop(
            lambda: confirm_offer(state.get("_user_id"), str(state.get("_session_id") or ""), snapshot, card))
    except Exception:  # noqa: BLE001 - the reply says it; the turn goes on
        logger.exception("[GRAPH:v2] the video offer was not made ready")
        return "failed", []
    _link_shadow(state, card, shadow)
    return code, lines


__all__ = ["HINTS", "check_video", "person_still_errors", "choice", "frame_audio_line", "frame_reference_line", "model_id", "model_names",
           "named_choice",
           "no_audio_line", "no_reference_line", "run_video", "unmade_line"]
