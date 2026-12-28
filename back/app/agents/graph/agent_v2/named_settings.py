"""The settings the user names for what they ask: "using Grok", "by GPT Image at
2K", "make it 4:5", "as a one-liner" beat the chat's buttons for that action alone.

The model reads the words (the per-turn block :func:`settings_block` lists what there is); code checks that the text
model is an enabled row and the image model one we draw with, and refuses any other with the list
(:func:`check_text_model`, :func:`check_image_settings`, :func:`check_post_type`). The adapters then put
them in the action's one ephemeral key (``action_settings``); the pipeline's readers take it from there.

An image's resolution its model does not draw is said and nothing drawn (``image_offer_card.undrawn_tier_line``). A
shape a skill sets (``aspect_from_skill``) yields to the user's pick. In a
``generate_post`` request a field its caller set beats the words (``generation_rules``).
"""

from __future__ import annotations

import re
from typing import Any, Optional

from app.agents.action_settings import NO_POST_TYPE, set_action_settings
from app.agents.generation_turn import field_of, warn, words_choose
from app.agents.graph.agent_v2.actions import CreateAction, EditAction, ImageAction, ImageAsk, ThreadAction, \
    VideoAction

#: Edit modes no writer runs in: a model named beside one is ignored.
NO_WRITER_MODES = ("format", "replace")


def _fold(text: Any) -> str:
    return " ".join(str(text or "").casefold().split())


def by_words(state: Any) -> bool:
    """Whether this turn's words choose settings (``generation_turn.words_choose``)."""
    return words_choose(state)


# --------------------------------------------------------------------------- #
# What there is
# --------------------------------------------------------------------------- #
def text_models() -> dict[str, str]:
    """``{slug: name}`` of the enabled text models, in their order; {} when the rows could not be read."""
    from app.agents.model_config import model_configs_snapshot

    from app.services.llm import local_ai
    return {slug: str(row.get("name") or slug) for slug, row in {**(model_configs_snapshot() or {}), **local_ai.model_configs()}.items()}


def text_model(named: str) -> Optional[str]:
    """The enabled row ``named`` is, by its slug (the family) or its whole name; None for any other."""
    wanted = _fold(named)
    return next((slug for slug, name in text_models().items() if wanted in (_fold(slug), _fold(name))), None)


def image_model_ids() -> dict[str, str]:
    """``{key: model id}`` an image action may name: the planner's, plus each local subscription picture model
    while its provider is enabled (its key: ``images.models.SUBSCRIPTION_IMAGE_KEYS``)."""
    from app.agents.graph.pipeline.image_planner import MODEL_IDS
    from app.services.images.models import IMAGE_MODELS, SUBSCRIPTION_IMAGE_KEYS

    ids = dict(MODEL_IDS)
    ids.update({key: mid for mid, key in SUBSCRIPTION_IMAGE_KEYS.items() if mid in IMAGE_MODELS})
    return ids


def image_models() -> dict[str, Any]:
    """``{key: ImageModel}`` as an image action names them."""
    from app.services.images.models import IMAGE_MODELS

    return {key: IMAGE_MODELS[mid] for key, mid in image_model_ids().items() if mid in IMAGE_MODELS}


def image_model(named: str) -> Optional[str]:
    """The key of the image model ``named`` is, by its key, name or id; None for any other."""
    wanted = _fold(named)
    return next((key for key, m in image_models().items() if wanted in (key, _fold(m.label), _fold(m.id))), None)


def settings_block(state: Any) -> str:
    """The per-turn list of what a message may name, and how a choice differs from a subject; '' where words choose
    nothing (an AI app's turn)."""
    from app.agents.graph.agent_v2.video_adapters import model_names as video_model_names
    from app.agents.graph.pipeline.image_offer_card import chosen_defaults, unpicked_model
    from app.agents.slug_compat import turn_model_slug
    from app.services.images.models import model_label
    from app.services.post_formats import POST_FORMATS

    if not by_words(state):
        return ""
    models = text_models()
    texts = "; ".join(f"{slug} = {name}" for slug, name in models.items())
    if (own := turn_model_slug(state)) in models:
        texts += f" (this chat writes with {own})"
    images = "; ".join(f"{key} = {m.label} ({', '.join(t.id for t in m.resolutions)})" for key, m in image_models().items())
    own_image = model_label(chosen_defaults(state).get("model") or unpicked_model(state, 0))
    types = ", ".join(card.slug for card in POST_FORMATS)
    videos = f"{', '.join(video_model_names())}{_video_pill(state)}"
    return (
        "## Settings they may name\n"
        "Words that ask to write or draw WITH one (\"using Grok\", \"by GPT Image in 2K\", \"make it 4:5\") set its field "
        "on the actions they ask it for, over the buttons; named earlier for the same thing they now ask to make, it "
        "still holds, never for another. What they did not name stays empty: the buttons and the defaults fill it. A "
        "name they write about or compare (\"a post about Grok\", \"Grok vs Claude\") sets nothing, nor does a skill. A "
        "model or version not listed (\"Grok 3\"): as they wrote it, never a listed one instead. A model they name "
        "becomes theirs for what comes next, in every chat and AI app; model_once true when they want it this once. "
        "A switch with nothing to make (\"from now on draw with Grok\"): manage set_default_model.\n"
        f"model of create, edit, thread: {texts}\n"
        f"model and resolution of an image (a carousel's: its create's image): {images} (theirs now: {own_image})\n"
        f"model, seconds, aspect, resolution ({', '.join(video_resolutions())}) and sound of a video: "
        f"{videos}{_own_plan_videos()}\n"
        f"post_type of create: {types}, {NO_POST_TYPE}\n\n"
        + _chosen_video_model(state)
    )


def _chosen_video_model(state: Any) -> str:
    """The pill's video model, what it takes and not, written from its card (``videos.model_facts``):
    the director plans within it, and names the model that takes what it lacks instead of planning it."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY
    from app.services.videos.model_facts import chosen_block

    pill = state.get(TURN_VIDEO_DEFAULTS_KEY) if state is not None else None
    block = chosen_block(pill.get("model")) if isinstance(pill, dict) and pill.get("model") else ""
    return f"{block}\n\n" if block else ""


def _own_plan_videos() -> str:
    """Which name means the user's own plan's video model and which the paid one of its family, while that plan is on:
    the key the agent sends is what is made (:func:`_own_video_plan`)."""
    from app.services.videos.models import GENERATORS, SUBSCRIPTION_MODELS, VIDEO_MODELS

    return "".join(
        f"; {own.chat_key} = {own.label}, {own.pick}: \"{own.family}\" with no more said is this one, and "
        f"{paid.chat_key} = {paid.label}, paid, only when they name that one"
        for own in SUBSCRIPTION_MODELS.values() if own.id in VIDEO_MODELS
        for paid in GENERATORS.values() if paid.family == own.family and paid.id in VIDEO_MODELS)


def _video_pill(state: Any) -> str:
    """What the AI Video pill sends with this message (``TURN_VIDEO_DEFAULTS_KEY``), so the agent never says no model
    is picked while one is ("…")."""
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY
    from app.services.videos.models import get_model

    from app.services.videos.models import CHANGERS, UPSCALERS

    pill = state.get(TURN_VIDEO_DEFAULTS_KEY) if state is not None else None
    row = get_model(pill.get("model") or "") if isinstance(pill, dict) else None
    changer = CHANGERS.get(pill.get("changer") or "") if isinstance(pill, dict) else None
    if changer is not None:
        # A changer picked there means the words say what to change in a video, never a new one.
        facts = (f"{changer.summary} Clips {changer.min_seconds}-{changer.max_seconds} s, "
                 + (f"up to {changer.max_photos} photos" if changer.max_photos else "words only"))
        return (f" (picked on the AI Video pill: {changer.label}, a video changer ({facts}) — no video model: the "
                "words say what to change in the video this message sends, else in the Video N they name; that is a change: video "
                "from_video + change auto + prompt; a new video they ask for is made on the model you pick, its card their "
                "yes. A changer changes how things look and keeps everything the clip "
                "does: the motion, every gesture and where a hand goes, the words and how they sound. An ask to change "
                "what someone does or says comes back the same, paid, even when they say \"edit\": send no change "
                "for it; say so, naming the changer they picked, and offer a new take of the clip (sent only when "
                "they still want it after that); a clip past its length or a need it does not take: say so and name the changer or way that "
                "does)")
    upscaler = UPSCALERS.get(pill.get("upscaler") or "") if isinstance(pill, dict) else None
    if upscaler is not None:
        return (f" (picked on the AI Video pill: {upscaler.label}, an upscaler ({upscaler.summary} Clips up to "
                f"{upscaler.max_seconds} s, over {upscaler.part_seconds} s split into parts and joined back) — no video model: a video this "
                "message sends or names is upscaled with it)")
    if row is None:
        return " (no model picked on the AI Video pill)"
    parts = [row.label, *(str(v) for v in (f"{pill['duration_s']} s" if pill.get("duration_s") else None,
                                            pill.get("aspect"), pill.get("resolution")) if v)]
    if pill.get("sound") is not None:
        parts.append("sound on" if pill.get("sound") else "sound off")
    return f" (picked on the AI Video pill: {', '.join(parts)}; a video action takes it unless their words name another)"


# --------------------------------------------------------------------------- #
# The checks
# --------------------------------------------------------------------------- #
def check_text_model(state: Any, n: int, action: CreateAction | EditAction | ThreadAction) -> list[dict]:
    """A named writer is an enabled model; ``action.model`` becomes its slug."""
    from app.agents.graph.agent_v2.validate import error

    if not action.model.strip() or not by_words(state):
        return []
    slug = text_model(action.model)
    if slug is None:
        return [error(n, "model", "unknown_model", available=list(text_models().values()))]
    action.model = slug
    if isinstance(action, ThreadAction) and not writer_writes_parts(action):
        return [error(n, "model", "parts_by_agent")]
    return []


def check_post_type(state: Any, n: int, action: CreateAction) -> list[dict]:
    from app.agents.graph.agent_v2.validate import error
    from app.services.post_formats import POST_FORMATS, resolve_format

    named = action.post_type.strip()
    if not named or not by_words(state):
        return []
    card = next((c for c in POST_FORMATS if _fold(named) == _fold(c.name)), None) or resolve_format(named.casefold())
    if card is None and named.casefold() != NO_POST_TYPE:
        return [error(n, "post_type", "unknown_post_type", available=[c.slug for c in POST_FORMATS] + [NO_POST_TYPE])]
    action.post_type = card.slug if card else NO_POST_TYPE
    return []


def check_image_settings(state: Any, n: int, ask: ImageAsk | ImageAction, field: str = "") -> list[dict]:
    """An image's named model is one we draw with: its key put in ``ask.model``."""
    from app.agents.graph.agent_v2.validate import error

    if not by_words(state) or not ask.model.strip():
        return []
    key = image_model(ask.model)
    if key is None:
        return [error(n, f"{field}model", "unknown_image_model", available=[m.label for m in image_models().values()])]
    ask.model = key
    return []


def video_resolutions() -> list[str]:
    """Every resolution a video model makes, lowest first."""
    from app.services.videos.models import VIDEO_MODELS

    return sorted({r for m in VIDEO_MODELS.values() for r in m.resolutions}, key=lambda r: int(r.rstrip("p")))


def check_video_settings(state: Any, n: int, action: VideoAction) -> list[dict]:
    """An AI app's turn has its own confirmation token: the card's yes is never skipped there. A setting
    the model can't make is the adapter's refusal, nothing started. A resolution other than the pill's is
    theirs only with their own words for it: the agent's own pick never replaces what they chose and pay for."""
    from app.agents.graph.agent_v2.validate import error
    from app.agents.shared.constants import TURN_VIDEO_DEFAULTS_KEY
    from app.services.videos.models import get_model

    out = [error(n, "start_now", "start_now_not_here")] if action.start_now and not by_words(state) else []
    pill = state.get(TURN_VIDEO_DEFAULTS_KEY)
    picked = str(pill.get("resolution") or "") if isinstance(pill, dict) else ""
    if not picked and isinstance(pill, dict) and (row := get_model(pill.get("model") or "")) is not None:
        # A model kept with the account, its settings never opened in this browser: the pill shows the model's own.
        picked = row.default_resolution
    if (picked and action.resolution and action.resolution != picked and not action.resolution_words.strip()
            and not action.from_video and action.part < 2 and by_words(state)):
        out.append(error(n, "resolution", "resolution_picked", picked=picked))
    return out


def _own_video_plan(model: str, words: str) -> str:
    """The subscription video model of a paid one's family (the cards' ``family``) in its place while its provider is
    on, when the words the agent gives name only the family: "with Grok Imagine" makes it on the user's own Grok
    plan, at 0 credits. Words that name the paid one apart (a word of its ``chat_key`` its family's name lacks:
    "lite"), or none given (``model_words`` is optional), leave the key the agent chose (:func:`_own_plan_videos`
    tells it which is which): "on Grok Imagine Lite, 480p" went to the plan's 720p model and was refused."""
    from app.services.videos.models import GENERATORS, SUBSCRIPTION_MODELS, VIDEO_MODELS

    paid = GENERATORS.get(model)
    if paid is None:
        return model
    own = next((m.id for m in SUBSCRIPTION_MODELS.values() if m.family == paid.family and m.id in VIDEO_MODELS), None)
    apart = set(paid.chat_key.split("-")) - set(_fold(paid.family).split())
    said = set(re.findall(r"\w+", _fold(words)))
    if own is None or not said or apart & said:
        return model
    return own


def video_named(state: Any, action: VideoAction) -> dict:
    """``{model, seconds, aspect, resolution, sound}`` the user named for a video; a skill's shape yields to their
    pill, except in a turn whose words choose nothing (an AI app's); ``sound`` only when named (False: "no sound")."""
    from app.agents.graph.agent_v2.video_adapters import model_id

    named = {
        "model": _own_video_plan(model_id(action.model), action.model_words) if action.model.strip() else "",
        "seconds": max(0, int(action.seconds or 0)),
        "aspect": None if action.aspect_from_skill and by_words(state) else action.aspect,
        "resolution": action.resolution,
    }
    out = {k: v for k, v in named.items() if v}
    if action.sound is not None:
        out["sound"] = bool(action.sound)
    return out


def writer_writes_parts(action: ThreadAction) -> bool:
    """A thread change whose words the edit writer writes (``thread_rewrites``): a rewording of whole parts with no
    length and no text of the agent's to fall back on; any other part's text is the agent's own."""
    return (action.rewrite and action.char_limit is None and bool(action.ops)
            and all(op.op == "edit" and not (op.text.strip() or op.fragment.strip() or op.their_words)
                    for op in action.ops))


# --------------------------------------------------------------------------- #
# The action's key
# --------------------------------------------------------------------------- #
def _writer(state: Any, named: str) -> Optional[str]:
    return text_model(named) if named.strip() and by_words(state) else None


def writer_gone(state: Any, action: Any) -> bool:
    """The model the words or a ``generate_post`` field name is no enabled row any more (switched off since
    the check): nothing is written, never by the silent default."""
    if not by_words(state):
        return False
    field = field_of(state, "model")
    if not (field or action.model.strip()):
        return False
    if isinstance(action, CreateAction) and action.source == "format":
        return False
    if isinstance(action, EditAction) and (action.mode in NO_WRITER_MODES or not action.instruction.strip()):
        return False
    if isinstance(action, ThreadAction) and not writer_writes_parts(action):
        return False
    if text_model(field or action.model) is not None:
        return False
    if field:
        warn(state, "model_unavailable", "model", field=field)
    return True


def model_gone_line() -> str:
    there = ", ".join(text_models().values())
    return "That AI model isn't available right now, so nothing was written." + (f" Available: {there}." if there else "")


def shape_said(state: Any, ask: ImageAsk | ImageAction) -> bool:
    """The shape is the user's, not a skill's."""
    return bool(ask.aspect) and by_words(state) and not ask.aspect_from_skill


#: Each paid picture model whose family a local subscription also draws ("with Grok Imagine" on a chat
#: whose Grok subscription was on drew the paid Grok Imagine Image 2.0 and charged 6 credits).
_SAME_FAMILY = {"x-ai/grok-imagine-image-2.0": "grok-subscription-image",
                "google/gemini-nano-banana-3": "gemini-subscription-image",
                "openai/gpt-image-2.6-flare": "codex-subscription-image"}


def _own_plan(model: Optional[str], words: str) -> Optional[str]:
    """The subscription picture model in a paid one's place while its provider is on, unless the words name the paid
    one in full (its label or id): a family's short name ("Grok Imagine", "Nano Banana") never charges credits that
    the user's own plan would draw free."""
    from app.services.images.models import IMAGE_MODELS

    own = _SAME_FAMILY.get(model or "")
    if own is None or own not in IMAGE_MODELS:
        return model
    paid, said = IMAGE_MODELS.get(model), _fold(words)
    if paid is not None and (_fold(paid.label) in said or _fold(paid.id) in said):
        return model
    return own


def _image(state: Any, ask: ImageAsk | ImageAction, slides: bool = False) -> dict:
    """``{model, resolution, aspect}`` the words name. A resolution with no model named nor picked takes the model
    that draws it, as MCP and the API do (``images.models.default_model_for``); never for slides, which keep their
    model's own (``carousel_draw.slide_tier_line``)."""
    from app.agents.graph.pipeline.image_offer_card import chosen_defaults, saved_image
    from app.services.images.models import RESOLUTIONS, default_model_for

    if not by_words(state):
        return {}
    key = image_model(ask.model) if ask.model.strip() else None
    model = _own_plan(image_model_ids().get(key) if key else None, f"{ask.model} {ask.model_words}")
    if model is None and not slides and ask.resolution in RESOLUTIONS and not chosen_defaults(state).get("model"):
        model = default_model_for(ask.resolution, preferred=saved_image(state)).id
    named = {"model": model, "resolution": ask.resolution, "aspect": ask.aspect if shape_said(state, ask) else None}
    return {k: v for k, v in named.items() if v}


def set_for_create(state: Any, action: CreateAction) -> None:
    """A text only fixed and laid out has no writer; a post type is for new text in one post or thread: none on a
    format, kept words or a carousel."""
    writes = action.source != "format"
    shaped = writes and not action.keep_wording and not action.slides and by_words(state)
    set_action_settings(
        state, model=_writer(state, action.model) if writes else None,
        post_type=action.post_type or None if shaped else None,
        image=_image(state, action.image, bool(action.slides)) if action.image is not None else None)


def set_for_edit(state: Any, action: EditAction) -> None:
    writes = action.mode not in NO_WRITER_MODES and bool(action.instruction.strip())
    set_action_settings(state, model=_writer(state, action.model) if writes else None)


def set_for_thread(state: Any, action: ThreadAction) -> None:
    set_action_settings(state, model=_writer(state, action.model) if writer_writes_parts(action) else None)


def set_for_image(state: Any, action: ImageAction) -> None:
    set_action_settings(state, image=_image(state, action))


__all__ = ["by_words", "check_image_settings", "check_post_type", "check_text_model", "check_video_settings",
           "image_model", "video_named", "video_resolutions",
           "model_gone_line", "settings_block", "set_for_create", "set_for_edit", "set_for_image", "set_for_thread", "shape_said",
           "text_model", "writer_gone", "writer_writes_parts"]
