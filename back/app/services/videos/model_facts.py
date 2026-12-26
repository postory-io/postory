"""What every surface says about the video models, written from their cards — as
``agents/shared/product_facts.network_facts`` is for networks. The chat's video director, the per-turn block of the
chosen model, MCP and API texts and the agent kit read these lines; none of them names a model by hand, so a card
added or retired changes every text at once."""

from __future__ import annotations

from typing import Optional

from app.services.videos.catalog import registry
from app.services.videos.catalog.base import CONTINUE_BY_FRAME, CONTINUE_BY_REFERENCE, VideoModel

#: The roles' words in a model's line.
_ROLE_WORDS = {
    "main": "the main model, best quality: realistic scenes, several shots in one clip, Elements, sound and dialogue",
    "ugc": "the default for a UGC video, one person talking to the camera",
    "fast": "the main model's scenes for less than half its price and faster; small print can blur", "people": "the one for real people",
    "avatar": "a real person from their own photo beside a product, a place and a voice, up to 45 s in one take",
    "cheap": "the cheapest: brings a photo to life",
}


#: Seedance takes a realistic person only in a picture this model drew from words alone.
_SEEDANCE_PERSON_MODEL = "bytedance-seed/seedream-5-5"


def seedance_takes(image_model: Optional[str], references: Optional[list]) -> bool:
    """Seedance takes a realistic person in a picture ``image_model`` drew from ``references``: Seedream's, from words
    alone. Any other one (a photo in it, another model, an upload) it refuses; a cartoon or an animal always passes."""
    return image_model == _SEEDANCE_PERSON_MODEL and not references


def _seconds(durations) -> str:
    d = sorted(durations)
    contiguous = d == list(range(d[0], d[-1] + 1))
    return f"{d[0]}-{d[-1]} s" if contiguous and len(d) > 2 else "/".join(str(x) for x in d) + " s"


def takes(m: VideoModel) -> list[str]:
    """What the model takes, in words."""
    out = []
    if m.frames:
        out.append("a start frame" + (" and an end frame" if "last_frame" in m.frames else ""))
    if m.takes_reference_photos:
        out.append(f"up to {m.max_reference_photos} reference photos put into the scene")
    if m.takes_reference_video:
        out.append(f"up to {m.max_reference_videos} reference videos to follow (each up to "
                   f"{m.max_reference_seconds} s)")
    if m.takes_reference_audio:
        out.append(f"up to {m.max_reference_audios} audio files it follows (together up to "
                   f"{m.max_reference_audio_seconds} s)")
    return out


def lacks(m: VideoModel) -> list[str]:
    """What the model does not take — each a reason to name another model."""
    out = []
    if not m.frames:
        out.append("no start frame")
    elif "last_frame" not in m.frames:
        out.append("no end frame")
    if not m.takes_reference_photos:
        out.append("no reference photos (a photo only as its start frame)")
    if not m.takes_reference_video:
        out.append("no reference video")
    if not m.takes_reference_audio:
        out.append("no reference audio")
    if not m.people_ok:
        out.append("no photo of a real person (a made-up one only)")
    if m.continues_by is None:
        out.append("no continuing a clip")
    return out


def continues(m: VideoModel) -> str:
    if m.continues_by == CONTINUE_BY_REFERENCE:
        return "carries a clip on by following its end as a reference video"
    if m.continues_by == CONTINUE_BY_FRAME:
        return "carries a clip on from its last frame (a new shot, the motion not followed)"
    return "does not carry a clip on"


def model_line(m: VideoModel, guide: bool = True) -> str:
    """One model in a few lines: its name, job, lengths, shapes, inputs, how its prompt is written, and its guide
    (``guide`` False: left for :func:`models_lines` to say once for its family)."""
    roles = "; ".join(_ROLE_WORDS[r] for r in m.roles) or m.summary
    sound = {"always": "always with sound", "optional": "sound on or off", "none": "no sound"}.get(m.sound, m.sound)
    head = (f"- **{m.label}** (`{m.chat_key}`): {roles}. {_seconds(m.durations)}, "
            f"{'/'.join(m.resolutions)}, {', '.join(m.aspects)}, {sound}.")
    lines = [head, f"  Takes: {'; '.join(takes(m)) or 'words only'}. Not: {'; '.join(lacks(m)) or '-'}. "
                   f"It {continues(m)}."]
    fmt = ("the prompt in labelled blocks" if m.prompt_format == "blocks" else "the prompt as one paragraph")
    lines.append(f"  Write {fmt}, at most {m.prompt_max} characters."
                 + (" Shows its price first." if m.confirm_first else ""))
    if guide and m.guide:
        lines.append("  " + " ".join(m.guide.split()))
    return "\n".join(lines)


def models_lines(models) -> list[str]:
    """Each model's line, then each guide once: a guide its whole family shares is said for the family."""
    models = list(models)
    out = [model_line(m, guide=False) for m in models]
    said = []
    for m in models:
        if m.guide and m.guide not in said:
            said.append(m.guide)
            same = [x.label for x in models if x.guide == m.guide]
            who = f"{m.family} ({', '.join(same)})" if len(same) > 1 else m.label
            out.append(f"{who}: " + " ".join(m.guide.split()))
    return out


def takers_index() -> str:
    """Who takes what: the model to name when the chosen one does not take something."""
    rows = []
    for cap, words in (("reference_video", "a reference video"), ("reference_photos", "reference photos"),
                       ("reference_audio", "reference audio"), ("end_frame", "an end frame"),
                       ("people", "a photo of a real person"), ("continue", "continuing a clip")):
        names = [m.label for m in registry.models_taking(cap)]
        rows.append(f"- {words}: {', '.join(names) if names else 'none'}")
    return "\n".join(rows)


def models_section() -> str:
    """Every model a user can pick now, then who takes what (the director's ``models`` part)."""
    from app.services.videos.models import VIDEO_MODELS

    default = registry.GENERATORS[registry.DEFAULT_MODEL]
    return ("\n".join(models_lines(VIDEO_MODELS.values()))
            + f"\n\nPre-selected in the dialog and on MCP/API when none is named: {default.label}."
            + "\n\nWho takes what (cheapest first):\n" + takers_index())


def chosen_block(model_id: Optional[str]) -> str:
    """The chosen model's block for each turn: plan within it; what it lacks, name the model that takes it."""
    from app.services.videos.models import get_model

    m = get_model(model_id)
    if m is None:
        return ""
    return ("Video model chosen: " + model_line(m).lstrip("- ") + "\nPlan scenes, prompts and inputs within this "
            "model. Something it does not take (above): never plan it; name the model that takes it (who takes what: "
            + "; ".join(f"{w}: {', '.join(x.label for x in registry.models_taking(c)) or 'none'}"
                        for c, w in (("reference_video", "reference video"), ("reference_photos", "reference photos"),
                                     ("reference_audio", "audio"), ("people", "real people")))
            + ") and ask.")


def default_label() -> str:
    return registry.GENERATORS[registry.DEFAULT_MODEL].label


def takers(capability: str) -> str:
    """The API models that take ``capability``, for a tool's text: a family all of whose models take it by its name
    ("Seedance"), the others by their own ("Seedance 2.6, Grok Imagine Lite")."""
    found = registry.models_taking(capability, registry.GENERATORS.values())
    names: list[str] = []
    for m in found:
        family = [g for g in registry.GENERATORS.values() if g.family == m.family]
        name = (m.family if len(family) > 1 and all(g in found for g in family) else m.label)
        if name not in names:
            names.append(name)
    return ", ".join(names) or "no model"


def upscaler_list() -> str:
    """The upscalers for a tool's text: key, then what it is; the default first named so."""
    return ", ".join(f"`{u.key}` ({'default; ' if u.key == registry.DEFAULT_UPSCALER else ''}"
                     f"{u.brief or u.summary.rstrip('.')}; up to {u.max_seconds} s, over {u.part_seconds} s in parts)" for u in registry.UPSCALERS.values())


def changer_list() -> str:
    """The changers for a tool's text: key, what it is, lengths and photos."""
    def one(c) -> str:
        photos = f"up to {c.max_photos} photos" if c.max_photos else "words only"
        return f"`{c.key}` ({photos}, {c.min_seconds}-{c.max_seconds} s)"

    return ", ".join(one(c) for c in registry.CHANGERS.values())


def changer_default() -> str:
    with_photos = registry.changer_for(1).key
    return f"Omitted: `{with_photos}` with photos, else `{registry.DEFAULT_CHANGER}`."


def doc(**values: str):
    """Fills a tool's docstring ``[[name]]`` slots from the cards before its decorator reads it."""
    def wrap(fn):
        text = fn.__doc__ or ""
        for key, value in values.items():
            text = text.replace(f"[[{key}]]", value)
        if "[[" in text:
            raise RuntimeError(f"{fn.__name__}: a [[slot]] left unfilled")
        fn.__doc__ = text
        return fn
    return wrap
