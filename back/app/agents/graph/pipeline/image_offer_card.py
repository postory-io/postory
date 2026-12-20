"""The ``image_offer`` card, one builder for every branch.

A create turn's image ask (``create_place``), an edit turn's (``edit_image``) and an
image turn in words (``image_planner``) all offer the image the same way: a card with
what to draw (``prompt``), the photos it starts from (``references``, at most
:data:`MAX_REFERENCES`), where it goes (``target``: a board post or the chat), the
image it takes the place of (``replace_media_id``), the shape (``aspect``: "match"
with photos), the model and its resolution tier (``resolution``: the user's when that
model has it, else its default) and the price one click charges at most at that tier (the
with-photos price when there are photos), and ``offer_id`` (the key of its click).
Nothing is generated or charged here: the card's Generate sends the image turn.

The resolvers turn a plan's numbers into ids, in code: chat photo numbers
→ live photos of this chat (:func:`chat_photo_refs`), a post's media by its place
(:func:`post_media_refs`, ``post_media.media_of``), and the target — the post named,
else the selected one, else the only one, else the one post the last create turn
wrote, else the chat (:func:`target_post`). Each refusal is an English line the reply
says (finalize, or the image branch, localizes it). One image is never sent twice, and
a post's copy of a chat photo is named as that photo (:func:`without_copies`).

A reference has one of two roles: a base (no ``role``) the image is made
from — changed, the rest kept — or an example (``"role": "example"``, :func:`as_examples`)
the image model follows for its look, layout and kind of humour, keeping none of its
subject or words. Bases go first (:func:`ordered`), the cap keeps them first; only a base
is the image a change replaces (:func:`base_on_post`) or sets "match" (:func:`build_card`).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

from app.agents.graph.pipeline import photo_notes, post_media
from app.agents.graph.pipeline.archived_refs import resolve_position
from app.agents.graph.pipeline.last_created import LAST_CREATED_KEY
from app.services.chat_attachments import registry
from app.services.images.models import PROMPT_MAX as _IMAGE_PROMPT_MAX

logger = logging.getLogger(__name__)

#: The most an offer's prompt carries: the image service's ``models.PROMPT_MAX`` (2000). Was 500, from
#: when an offer was a card to confirm; a chat action's prompt is drawn as is, and 500 cut the planner's
#: closing words — "a solid near-black background" never reached the model.
OFFER_PROMPT_CHARS = _IMAGE_PROMPT_MAX
#: Input photos one image takes (``images.models.MAX_REFERENCES``).
MAX_REFERENCES = 3
#: The shape an older client sends when none is picked (:func:`shape_picked`).
UNPICKED_ASPECT = "1:1"
ASPECTS = ("1:1", "4:5", "9:16", "16:9")
#: A reference's role when the image follows it as an example (``images.references.EXAMPLE``).
EXAMPLE = "example"


def is_example(ref: Mapping[str, Any]) -> bool:
    return ref.get("role") == EXAMPLE


def bases(refs: list[dict]) -> list[dict]:
    """The references the image is made from (no example among them)."""
    return [r for r in refs if not is_example(r)]


def as_examples(refs: list[dict]) -> list[dict]:
    """``refs`` as examples to follow, never changed."""
    return [{**r, "role": EXAMPLE} for r in refs]


def ordered(refs: list[dict]) -> list[dict]:
    """Bases first, then examples, each in its order: the image model is told which is which by it."""
    return [*bases(refs), *(r for r in refs if is_example(r))]


def board(state: Any) -> list[dict]:
    return [p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("id")]


def _noun(numbers: list[int]) -> str:
    return f"photo{'s' if len(numbers) != 1 else ''} {registry.numbers_label(numbers)}"


def chat_photo_refs(state: Any, numbers: list[int], now: Optional[datetime] = None) -> tuple[list[dict], list[str]]:
    """``([{kind, id, n, url}], lines)``: the live photos of this chat by number, in the
    order named; a deleted or unknown number and an expired file are each named."""
    now = now or datetime.now(timezone.utc)
    live = {int(e["n"]): e for e in photo_notes.live_entries(state) if registry.is_photo(e)}
    refs, gone, expired = [], [], []
    for n in dict.fromkeys(n for n in numbers if isinstance(n, int) and not isinstance(n, bool)):
        entry = live.get(n)
        if entry is None:
            gone.append(n)
        elif registry.expired(entry, now):
            expired.append(n)
        else:
            refs.append({"kind": "chat_photo", "id": str(entry["id"]), "n": n, "url": entry.get("url")})
    lines = []
    if gone:
        one = len(gone) == 1
        lines.append(f"There {'is' if one else 'are'} no {_noun(gone)} in this chat (deleted, or never sent), "
                     f"so {'it isn' if one else 'they aren'}'t used.")
    if expired:
        one = len(expired) == 1
        lines.append(f"{_noun(expired).capitalize()} can't be used: {'its file is' if one else 'their files are'} "
                     "no longer stored (photos are kept 30 days).")
    return refs, lines


def post_media_refs(state: Any, items: list[tuple[int, int]]) -> tuple[list[dict], list[str]]:
    """``([{kind: "post_media", id, n: None, url}], lines)`` for ``(post position, media
    index)`` pairs; a place the board does not have, and a video, are named."""
    posts = board(state)
    refs, lines = [], []
    for position, index in items:
        at = resolve_position(position, len(posts)) if isinstance(position, int) else None
        if at is None:
            lines.append(f"There's no post {position} in this chat, so its image isn't used.")
            continue
        item = post_media.media_of(state, posts[at]["id"], index)
        if item is None:
            lines.append(f"Post {at + 1} has no image {index}, so it isn't used.")
        elif item.get("type") in ("video", "audio"):
            lines.append(f"Post {at + 1}'s media {index} is {'a video' if item.get('type') == 'video' else 'an audio file'}: "
                         "only an image can be the base.")
        elif all(r["id"] != item["id"] for r in refs):
            refs.append({"kind": "post_media", "id": item["id"], "n": None, "url": item.get("url")})
    return refs, lines


def without_copies(state: Any, refs: list[dict]) -> list[dict]:
    """``refs`` with each image once, named by its chat photo: a post media that is the
    copy of a live chat photo of this chat (its ``chat_id`` in the ``post_media`` stash,
    read from the copy's file name) becomes that photo — the same bytes, and the photo
    outlives a replace that takes the copy off its post, so a later Regenerate of the
    result still has its base. Bases first (:func:`ordered`); of one image named twice the
    first stays — a base before an example of it. Order kept otherwise; a role kept."""
    copies = {str(m.get("id")): m for items in post_media.stashed(state).values() for m in items}
    live = {str(e["id"]): e for e in photo_notes.live_entries(state) if not registry.expired(e)}
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for ref in ordered(refs):
        if ref.get("kind") == "post_media":
            photo = live.get(str((copies.get(str(ref.get("id"))) or {}).get("chat_id") or ""))
            if photo is not None:
                ref = {"kind": "chat_photo", "id": str(photo["id"]), "n": photo.get("n"), "url": photo.get("url"),
                       **({"role": EXAMPLE} if is_example(ref) else {})}
        key = (str(ref.get("kind")), str(ref.get("id")))
        if key not in seen:
            seen.add(key)
            out.append(ref)
    return out


def _same_photos(item: dict) -> set[str]:
    """The chat photos a stashed post media is: the one it was copied from, and one copied
    back from it (Edit with AI attaches its library file as a new chat photo)."""
    return {str(i) for i in [*(item.get("chat_ids") or []), item.get("chat_id")] if i}


def base_on_post(state: Any, refs: list[dict], posts: list[dict]) -> Optional[tuple[dict, str]]:
    """``(post, media id)``: where the first base image that sits on exactly one of
    ``posts`` sits — a post media among ``refs``, or the copy of a chat photo among them
    (the stash's ``chat_id``, from the copy's file name). An edit of that image takes its
    place there; None when no
    base is on one of them. An example is never the image a change replaces."""
    stash = post_media.stashed(state)
    for ref in bases(refs):
        kind, ref_id = ref.get("kind"), str(ref.get("id"))
        hits = [
            (post, str(item["id"]))
            for post in posts
            for item in stash.get(str(post.get("id"))) or []
            if item.get("type") in ("image", "gif") and (
                (kind == "post_media" and str(item.get("id")) == ref_id)
                or (kind == "chat_photo" and ref_id in _same_photos(item)))
        ]
        if len(hits) == 1:
            return hits[0]
    return None


def with_replaced_base(state: Any, refs: list[dict], post: Optional[dict], media_id: Any) -> list[dict]:
    """``refs`` with the image a change replaces as its base, first (so the cap keeps it):
    "make post 2's image darker" draws from that image, never from the prompt alone. It
    is named by the live chat photo it is a copy of, else as the post's media
    (:func:`without_copies`); unchanged when it is already a base among ``refs``, or a
    video. Named as an example too, it is the base alone (one role each)."""
    if post is None or not media_id:
        return refs
    item = next((m for m in post_media.stashed(state).get(str(post.get("id"))) or []
                 if str(m.get("id")) == str(media_id)), None)
    if item is None or item.get("type") in ("video", "audio"):
        return refs
    if any(r.get("kind") == "chat_photo" and str(r.get("id")) in _same_photos(item) for r in bases(refs)):
        return refs  # already its base, as a chat photo that is this image
    refs = [r for r in refs if not (is_example(r) and (
        (r.get("kind") == "chat_photo" and str(r.get("id")) in _same_photos(item))
        or (r.get("kind") == "post_media" and str(r.get("id")) == str(item["id"]))))]
    base = without_copies(state, [{"kind": "post_media", "id": str(item["id"]), "n": None, "url": item.get("url")}])
    return without_copies(state, [*base, *refs])


def capped(refs: list[dict]) -> tuple[list[dict], list[str]]:
    """At most :data:`MAX_REFERENCES` in all, bases first (:func:`ordered`), the first ones
    kept; the examples left out are named."""
    refs = ordered(refs)
    if len(refs) <= MAX_REFERENCES:
        return refs, []
    kept, out = refs[:MAX_REFERENCES], refs[MAX_REFERENCES:]
    lines = []
    if bases(out):
        lines.append(f"One image takes at most {MAX_REFERENCES} photos as its base, so the first "
                     f"{MAX_REFERENCES} are used.")
    dropped = [r for r in out if is_example(r)]
    if dropped:
        numbers = [r["n"] for r in dropped if isinstance(r.get("n"), int)]
        one = len(dropped) == 1
        what = _noun(numbers) if len(numbers) == len(dropped) else ("that image" if one else "those images")
        lines.append(f"One image takes at most {MAX_REFERENCES} photos in all, so {what} "
                     f"{'isn' if one else 'aren'}'t used as {'an example' if one else 'examples'}.")
    return kept, lines


def last_created_post(state: Any) -> Optional[dict]:
    """The one post the last create turn wrote, when it wrote one and it is on the board."""
    by_id = {str(p["id"]): p for p in board(state)}
    last = [str(i) for i in (state.get(LAST_CREATED_KEY) or {}).get("post_ids") or [] if str(i) in by_id]
    return by_id[last[0]] if len(last) == 1 else None


def default_post(state: Any) -> Optional[dict]:
    """No post named: the selected one, else the only one, else the last turn's one post; several selected, none
    (the chat)."""
    from app.agents.shared.selection import selected_ids

    posts = board(state)
    if len(selected_ids(state)) > 1:
        return None
    selected = str(state.get("selected_post_id") or "")
    chosen = next((p for p in posts if str(p["id"]) == selected), None) if selected else None
    if chosen is None and len(posts) == 1:
        chosen = posts[0]
    return chosen or last_created_post(state)


def target_post(state: Any, choice: str, position: Optional[int] = None) -> tuple[Optional[dict], Optional[str]]:
    """``(post or None for the chat, refusal line)``: ``choice`` "post" names
    ``position``; "chat" is the chat; anything else the default chain, ending in the chat."""
    if choice == "chat":
        return None, None
    if choice == "post" and position is not None:
        posts = board(state)
        at = resolve_position(position, len(posts))
        if at is None:
            return None, (f"There's no post {position} in this chat"
                          + (f" (it has {len(posts)})." if posts else " — ask me to write one, or I can keep the image here."))
        return posts[at], None
    return default_post(state), None


def _stand_in(item: dict):
    """A stashed post media as the media rules read it (``attach.room_refusal``)."""
    from app.services.posts.media_url_rules import _Candidate

    kind = item.get("type")
    return _Candidate("video", "video/mp4") if kind == "video" else _Candidate(
        "image", "image/gif" if kind == "gif" else "image/jpeg")


def _went_out(state: Any, post: dict) -> bool:
    """The post went out since the board was last read (its stored placement is stale until then): a
    new draft copying it takes the image, room made (``new_draft``), so no refusal.
    Read only on a refusal; blocking, as ``regeneration._settled_entries``'s board read."""
    from app.services.chat_attachments.new_draft import closed_why

    if not state.get("_user_id") or not (post.get("saved_draft_id") or post.get("db_post_id")):
        return False
    try:
        return closed_why({"posts": [post]}, post.get("id"), state.get("_user_id")) is not None
    except Exception:  # noqa: BLE001 - unread: the refusal stands, as before
        logger.warning("[GRAPH] image room: board read failed post=%s", post.get("id"), exc_info=True)
        return False


def room_on(state: Any, post: Optional[dict], replace_id: Optional[str],
            adding: int = 0, *, part: Optional[int] = None) -> tuple[Optional[str], Optional[str], bool]:
    """Before an image for ``post`` is drawn and charged: ``(the media it
    replaces, a line, refused)`` from the turn's ``post_media`` stash and the network the
    post is written for (``attach.room_refusal``, the rule its copy meets). A post that
    takes one image and holds one image: the new one takes its place, said. Full, or a
    media mix its network refuses: refused with the line — nothing is drawn."""
    from app.agents.tools.post_limits import turn_destination
    from app.services.chat_attachments.attach import (
        POST_FULL, board_media_limit, photo_limit, photo_platform, platform_label, room_refusal,
    )

    if post is None:
        return replace_id, None, False
    if (post.get("placement") or {}).get("state") in ("publishing", "published"):
        # Maybe gone out: a new draft copying it takes the image, room made — the
        # service's own check reads the board (``chat_turn._check_room``, ``new_draft``).
        return replace_id, None, False
    state = state or {}
    # The part the image goes on (the replaced image's own, else the one named: ``part``, a chat v2 image
    # action's; part 1 else) is the one that needs room.
    on_post = post_media.stashed(state).get(str(post["id"])) or []
    old = next((m for m in on_post if replace_id and str(m.get("id")) == str(replace_id)), None)
    at = int(old.get("part") or 1) if old is not None else part or post_media.media_part(state)
    held = [m for m in post_media.on_part(on_post, at) if str(m.get("id")) != str(replace_id or "")]
    platform = photo_platform(state, post, turn_destination(state))
    max_items = board_media_limit(state, post, platform)
    # ``adding``: images this turn already queued for the post beside its media.
    # A drawn image is a JPEG (``images.generate.to_jpeg``): TikTok refuses a PNG, so the default candidate
    # would refuse a second slide there.
    media = [*(_stand_in(m) for m in held), *(_stand_in({}) for _ in range(adding))]
    refusal = room_refusal(platform, media, _stand_in({}), max_items=max_items)
    if refusal is None or _went_out(state, post):
        return replace_id, None, False
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board

    number = board_number(board(state), post["id"]) or board_number(merged_board(state), post["id"])
    where = f"post {number}" if number else "the post"
    label = platform_label(platform)
    if replace_id is None and not adding and photo_limit(platform, max_items) == 1 and len(held) == 1 \
            and held[0].get("type") in ("image", "gif"):
        return str(held[0]["id"]), f"{label} takes one image per post.", False
    if refusal.code == POST_FULL:
        # The refusal's own limit and unit: items once the album holds a video or GIF.
        limit = refusal.fields.get("limit") or photo_limit(platform, max_items)
        unit = "image" if all(m.media_type == "image" and m.mime_type != "image/gif" for m in media) else "item"
        return replace_id, (f"I didn't make {'another' if adding else 'the'} image: {where} can't take more — {label} "
                            f"takes {limit} {unit}{'' if limit == 1 else 's'} per post. Say which one it should "
                            "replace, or remove one first."), True
    return replace_id, f"I didn't make the image for {where}: {refusal.message}.", True


def replace_place(state: Any, post_id: Any, media_id: Any) -> Optional[dict]:
    """``{index, count}``: which of the post's images (images and GIFs, in the post's
    order; its videos left out) ``media_id`` is, from the turn's ``post_media`` stash."""
    from app.agents.graph.pipeline import post_media

    held = post_media.stashed(state).get(str(post_id)) or []
    part = next((m.get("part") or 1 for m in held if str(m.get("id")) == str(media_id)), 1)
    images = [m for m in post_media.on_part(held, part) if m.get("type") in ("image", "gif")]  # on its own part
    ids = [str(m.get("id")) for m in images]
    return {"index": ids.index(str(media_id)) + 1, "count": len(ids)} if str(media_id) in ids else None


def chosen_defaults(state: Any) -> dict:
    """``{model, aspect, resolution, target, replace, version_of}`` this turn's images take (``TURN_IMAGE_DEFAULTS_KEY``:
    the user's image settings, sent with the message); a model, shape or tier the image
    service does not know is left out, and a target that is no board post or the chat. A model,
    tier or shape the running action's words name (``action_settings``) comes first: its shape counts
    as picked, so no skill's shape beats it. A
    ``generate_post`` request's image field beats them all; its resolution with no model of its own or of the
    words takes one that draws it."""
    from app.agents.action_settings import action_image
    from app.agents.generation_turn import field_image
    from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY
    from app.services.images.models import ASPECTS as SHAPES, IMAGE_MODELS, MATCH, RESOLUTIONS, default_model_for

    chosen = (state or {}).get(TURN_IMAGE_DEFAULTS_KEY) if state is not None else None
    chosen = chosen if isinstance(chosen, dict) else {}
    from app.services.llm.local_ai import validate_model
    out: dict = {}
    if chosen.get("model") in IMAGE_MODELS:
        out["model"] = chosen["model"]
    if chosen.get("aspect") in (*SHAPES, MATCH):
        out["aspect"] = chosen["aspect"]
        if isinstance(chosen.get("aspect_picked"), bool):
            out["aspect_picked"] = chosen["aspect_picked"]
    if chosen.get("resolution") in RESOLUTIONS:
        out["resolution"] = chosen["resolution"]
    field = field_image(state)
    named = {**action_image(state), **field}
    validate_model(named.get("model") or chosen.get("model"))
    if named.get("model") in IMAGE_MODELS:
        out["model"] = named["model"]
    if named.get("aspect") in SHAPES:
        out["aspect"], out["aspect_picked"] = named["aspect"], True
    if named.get("resolution") in RESOLUTIONS:
        out["resolution"] = named["resolution"]
    if field.get("resolution") in RESOLUTIONS and not (field.get("model") or action_image(state).get("model")) \
            and IMAGE_MODELS[out.get("model") or unpicked_model(state, 0)].resolution(field["resolution"]) is None:
        out["model"] = default_model_for(field["resolution"], preferred=saved_image(state)).id
    target = chosen.get("target") if isinstance(chosen.get("target"), dict) else {}
    if target.get("kind") == "chat":
        out["target"] = {"kind": "chat"}
    elif target.get("kind") == "post" and str(target.get("post_id")) in {str(p["id"]) for p in board(state)}:
        out["target"] = {"kind": "post", "post_id": str(target["post_id"])}
    replace = held_replace(state, chosen.get("replace_media_id"))
    if replace is not None:
        out["replace"] = replace
    if chosen.get("version_of"):
        out["version_of"] = str(chosen["version_of"])  # an edited held Regenerate's photo
    return out


def saved_image(state: Any) -> Optional[str]:
    """The image model the user chose as theirs (``services/model_choice``), as the turn's preferences hold it."""
    from app.services import model_choice

    return model_choice.image((state or {}).get("_agent_preferences"))


def unpicked_model(state: Any, photos: int, resolution: Optional[str] = None) -> str:
    """The model of an image nobody picked one for: the user's own (:func:`saved_image`), else the default, and on the free trial one whose price with these
    photos the trial makes (the default drawn from a photo costs more than it allows, and was refused)."""
    from app.agents.shared.constants import TURN_TRIAL_LEFT_KEY
    from app.plans import TRIAL_IMAGE_MAX_CREDITS
    from app.services.images.models import default_model_for

    saved = saved_image(state)
    if not isinstance((state or {}).get(TURN_TRIAL_LEFT_KEY), dict):
        return default_model_for(None, photos, preferred=saved).id
    return default_model_for(resolution, photos, TRIAL_IMAGE_MAX_CREDITS, saved).id


def undrawn_tier_line(state: Any) -> str:
    """The reply's line when the words name a resolution the image's model (named, picked or the default) does not
    draw, or when its held subscription model's provider is switched off: nothing is
    drawn — no other model or size takes its place unasked; '' otherwise."""
    from app.agents.action_settings import action_image
    from app.agents.generation_turn import field_image
    from app.services.images.models import IMAGE_MODELS

    from app.services.llm.local_ai import SourceValidationError

    try:
        chosen = chosen_defaults(state).get("model")
    except SourceValidationError as exc:  # a held subscription model whose provider is off: said, never a bare failure
        return f"I didn't make the image: {exc}"
    asked = field_image(state).get("resolution") or action_image(state).get("resolution")
    model = IMAGE_MODELS[chosen or unpicked_model(state, 0)]
    if not asked or model.resolution(asked) is not None:
        return ""
    others = [m.label for m in IMAGE_MODELS.values() if m.resolution(asked) is not None]
    return (f"I didn't make the image: {model.label} draws {_or([t.id for t in model.resolutions])} only. "
            + (f"{_or(others)} {'draws' if len(others) == 1 else 'draw'} {asked}: say which one, or another size."
               if others else f"No image model here draws {asked}: say which size.")
            + "")


def _or(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def held_replace(state: Any, media_id: Any) -> Optional[dict]:
    """``{post_id, media_id}``: the board post holding ``media_id`` (a post card's Edit with AI:
    ``image_defaults.replace_media_id``), from the turn's media stash; None
    when no board post holds it now."""
    from app.agents.graph.pipeline import post_media

    if not media_id:
        return None
    for post in board(state):
        if any(str(m.get("id")) == str(media_id) for m in post_media.stashed(state).get(str(post["id"])) or []):
            return {"post_id": str(post["id"]), "media_id": str(media_id)}
    return None


def edit_photo(state: Any) -> Optional[dict]:
    """The registry entry of the photo the composer got from an image's Edit / Edit with AI
    (``image_defaults.edit_photo_id``), when this message sent it; else None (removed by the
    user, or another turn)."""
    from app.agents.graph.pipeline.photo_notes import this_turn_ids
    from app.agents.shared.constants import TURN_IMAGE_DEFAULTS_KEY

    chosen = (state or {}).get(TURN_IMAGE_DEFAULTS_KEY) if state is not None else None
    photo_id = chosen.get("edit_photo_id") if isinstance(chosen, dict) else None
    if not photo_id or str(photo_id) not in {str(i) for i in this_turn_ids(state)}:
        return None
    return next((e for e in registry.registry(state) if str(e.get("id")) == str(photo_id)), None)


def shape_picked(chosen: Mapping[str, Any]) -> bool:
    """Whether the user picked the fixed shape in ``chosen`` (:func:`chosen_defaults`): the
    composer says so (``aspect_picked``); an older client sends square
    whenever no other shape is picked, so there square is "not picked"."""
    aspect = chosen.get("aspect")
    if aspect not in ASPECTS:
        return False
    picked = chosen.get("aspect_picked")
    return picked if isinstance(picked, bool) else aspect != UNPICKED_ASPECT


def card_shape(planned: Optional[str], chosen: Optional[str], has_refs: bool, picked: Optional[bool] = None) -> str:
    """A card's shape: one the words asked for, else the user's picked fixed one
    (:func:`shape_picked`), else "match" with photos, else the default: an edit of a tall
    image stays tall unless the user picked a shape."""
    from app.services.images.models import DEFAULT_ASPECT

    if planned in ASPECTS:
        return planned
    if shape_picked({"aspect": chosen, "aspect_picked": picked}):
        return chosen
    return "match" if has_refs else DEFAULT_ASPECT


def build_card(
    prompt: str, post: Optional[dict], references: Optional[list[dict]] = None, *,
    replace_media_id: Optional[str] = None, aspect: Optional[str] = None, state: Any = None,
    model: Optional[str] = None, prompt_chars: int = OFFER_PROMPT_CHARS,
    verbatim: bool = False, prompt_language: Optional[str] = None,
) -> Optional[dict]:
    """What to draw (an ``image_offer`` card's fields), or None with nothing to draw. Its
    model is the one the words name (``model``), else the user's chosen one
    (:func:`chosen_defaults`), else the default; its tier the user's chosen one when that
    model has it, else the model's default; its shape :func:`card_shape`.

    ``verbatim``: ``prompt`` is the user's own, sent as they wrote it — kept
    whole, line breaks too, up to the image service's ``PROMPT_MAX``; drawn with no language
    rewrite and no skills after it (``image_draw``). ``prompt_language``: the language the
    planner wrote it in (``image_language``), for the draw's check against its post's."""
    from app.services.images.models import IMAGE_MODELS, PROMPT_MAX

    if verbatim:
        text = str(prompt or "").strip()[:PROMPT_MAX]
        prompt_chars = PROMPT_MAX
    else:
        text = " ".join(str(prompt or "").split())
    if not text:
        return None
    refs = ordered(list(references or []))
    if state is not None:
        refs = without_copies(state, refs)
    refs = refs[:MAX_REFERENCES]
    chosen = chosen_defaults(state)
    from app.services.llm.local_ai import validate_model
    validate_model(model)
    model = model if model in IMAGE_MODELS else (chosen.get("model") or unpicked_model(state, len(refs), chosen.get("resolution")))
    tier = IMAGE_MODELS[model].resolution_or_default(chosen.get("resolution"))
    target = {"kind": "post", "session_post_id": str(post["id"])} if post else {"kind": "chat"}
    part = post_media.media_part(state) if post and state is not None and not replace_media_id else 1
    if part > 1:
        target["part"] = part  # a chat v2 image action's thread part (a replace takes its image's place)
    return {
        "kind": "image_offer", "session_post_id": str(post["id"]) if post else None,
        "prompt": text[:prompt_chars], "offer_id": str(uuid.uuid4()), "model": model,
        "price_credits": IMAGE_MODELS[model].tier_price(tier, len(refs)),
        # "match" is a base's shape, never an example's; the price counts every photo.
        "aspect": card_shape(aspect, chosen.get("aspect"), bool(bases(refs)), chosen.get("aspect_picked")),
        "resolution": tier.id,
        "references": refs, "target": target,
        "replace_media_id": replace_media_id if post else None,
        "replace_place": (replace_place(state, post["id"], replace_media_id)
                          if post and replace_media_id and state is not None else None),
        "verbatim": bool(verbatim),
        "prompt_language": None if verbatim else prompt_language,
    }


__all__ = [
    "CHARACTER_MODEL", "EXAMPLE", "MAX_REFERENCES", "OFFER_PROMPT_CHARS", "as_examples", "base_on_post", "bases", "board", "build_card",
    "capped", "card_shape", "is_example", "ordered",
    "character_model_over", "character_sheet", "chat_photo_refs", "chosen_defaults", "edit_photo",
    "default_post", "last_created_post", "post_media_refs", "replace_place", "room_on", "target_post", "saved_image", "undrawn_tier_line", "unpicked_model",
    "with_replaced_base", "without_copies",
]
