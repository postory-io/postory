"""A carousel is one post laid out as its slides.

A new user asked for one 6-slide Instagram carousel; the planner read the six
slides as no post count and the turn wrote the default three separate posts.
The planner now names the slides as a field (``PostPlan.slides``): code keeps a
carousel one post when no post count was named, lets the slide number stand
inside the count's quote ("6-slide carousel" is one post), makes room for the
slides under the default ceiling, and the writer lays the slides out in order.

Real slides: a carousel asked for
this turn is drawn — each slide an AI image with its words on it — unless the user
asked for text slides, sent their own photos as the slides, or the post's
networks cannot take that many images. :func:`resolve_slides` decides the mode and
the clamped count from structured facts (the planner's fields, the networks'
``max_images``), :func:`brief_section` tells the writer what to return,
:func:`valid_slides` checks it, :func:`stage` keeps it under the post for
``carousel_draw``.
"""

import re
import uuid
from typing import Any, Optional


MAX_SLIDES = 20
# Default room per slide when the user set no length: a heading and a line or two.
SLIDE_CHARS = 160
# Instagram's caption limit: the most one post's slides get by default.
CAROUSEL_MAX_CHARS = 2200
#: The most slides one message draws (every network that takes 10+ images).
DRAW_MAX = 10
#: Fewest slides a carousel has: one slide is a post.
MIN_SLIDES = 2
HEADLINE_CHARS, BODY_CHARS, SCENE_CHARS, STYLE_CHARS = 60, 110, 150, 150
#: The same limits in words, for the writer (a model counts words better than characters).
HEADLINE_WORDS, BODY_WORDS = 8, 16
#: This turn's carousel posts: ``{post id: {mode, slides, style, count, network, photos}}``.
STAGE_KEY = "_turn_carousel"
#: The message the user sent this turn, before a retry restores an older request (routing).
SENT_MESSAGE_KEY = "_turn_sent_message"


def _multi_image(network: Optional[str]) -> str:
    """How ``network``'s feed shows several images (its registry entry's ``multi_image``):
    one at a time to swipe, a grid (where "swipe" asks for what the reader cannot do), or a
    grid in a ~16:9 box; ``grid`` off the registry."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(network or "")
    return provider.multi_image if provider is not None else "grid"


def slide_aspect(network: Optional[str]) -> str:
    """The shape a deck's slides are drawn in on ``network``: 16:9 where the feed lays several
    images in a ~16:9 box (X, Bluesky — a 4:5 slide there loses its top and bottom words), else 4:5."""
    return "16:9" if _multi_image(network) == "wide_grid" else "4:5"


def carousel_slides(plan: Any, is_thread: bool) -> Optional[int]:
    """The slide count of each post, clamped; None for no carousel or a thread."""
    slides = plan.slides
    if is_thread or not isinstance(slides, int) or slides < 2:
        return None
    return min(slides, MAX_SLIDES)


def carousel_ceiling(slides: Optional[int]) -> int:
    """The default ceiling a carousel's slides need; 0 for no carousel."""
    return min(slides * SLIDE_CHARS, CAROUSEL_MAX_CHARS) if slides else 0


def carousel_brief_section(slides: Optional[int]) -> str:
    """The writer's carousel layout rule; '' for no carousel."""
    if not slides:
        return ""
    return (
        "## Carousel\n"
        f"This post is ONE carousel of EXACTLY {slides} slides, written as one text — not "
        f"{slides} posts and not a thread. Follow the slide plan in Your task, in its order.\n"
        f"- Each slide starts on its own line with its marker, number/total and nothing else "
        f"(\"1/{slides}\", \"2/{slides}\" … \"{slides}/{slides}\"), then its text on the next line; a "
        "blank line between slides. Never a word such as \"Slide\" or \"Cover\" in the marker: "
        "every visible word is in the output language. Where the user asked for no slide numbers, no "
        "marker at all: the blank line alone parts the slides.\n"
        "- Keep each slide short: a heading and a line or two that fit on one image.\n"
        "- Put the whole carousel in `text`; `parts` stays null."
    )


# ─── real slides ──────────────────────────────────────────────────
def asked_now(state: Any, plan: Any) -> bool:
    """A carousel the planner read and whose asking words are this turn's (or its brief's):
    it wins over an inherited thread shape (a Thread post format, a rewritten thread)."""
    from app.agents.shared.turn_quotes import words_in_order_this_turn

    slides = getattr(plan, "slides", None)
    return (isinstance(slides, int) and slides >= MIN_SLIDES
            and words_in_order_this_turn(state, getattr(plan, "slides_quote", ""), brief_ok=True))


def sent_this_turn(state: Any, quote: Optional[str]) -> bool:
    """``quote``'s words, in order, in the message the user actually sent this turn —
    never a request a source retry or Recreate restored into ``_turn_message``, a skill
    or a hand-off brief: only that message starts paid slides."""
    from app.agents.shared.constants import RECREATE_INTENT
    from app.agents.shared.turn_quotes import AGENT_READ, _in_order, _words

    if quote == AGENT_READ:  # the chat agent's read of the chat; its Recreate button still never draws paid slides
        return state.get("_turn_button_intent") != RECREATE_INTENT
    needle = _words(quote)
    return bool(needle) and _in_order(needle, _words(state.get(SENT_MESSAGE_KEY) or ""))


def mcp_run(state: Any) -> bool:
    """A turn an AI app or the API started: nobody is there to answer a plan card."""
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.services.studio_placement import MCP_RUN_KEY

    record = state.get(TURN_RECORD_KEY)
    return isinstance(record, dict) and bool(record.get(MCP_RUN_KEY))


def deck_networks(state: Any) -> list[str]:
    """The networks the new post resolves to: the one the words name (and the others named
    with it), else its accounts' (the chat's, as versions go), else the chat's; X with none."""
    from app.agents.tools.post_limits import TURN_ALSO_KEY, turn_destination

    destination = turn_destination(state)
    if destination:
        return list(dict.fromkeys([destination, *(state.get(TURN_ALSO_KEY) or [])]))
    from app.agents.graph.pipeline.destination_account import version_accounts
    from app.agents.graph.pipeline.versions import chat_accounts

    networks = [p for _id, p, _ctx in version_accounts(state, chat_accounts(state)) if p]
    return list(dict.fromkeys(networks)) or [state.get("social_connection_platform") or "x"]


def label(platform: str) -> str:
    from app.agents.shared.networks import network_name

    return network_name(platform, platform)


def resolve_slides(state: Any, plan: Any, count: int, languages: list) -> tuple[str, Optional[int], str]:
    """``(mode, slides, the reply's English line)`` of this turn's carousel; ``("", None, "")``
    for none. ``draw`` only for one carousel in one language that the user's own message
    asked for, on networks that take 2+ images, clamped to the strictest network and
    :data:`DRAW_MAX`; else ``text`` (today's slides in the caption). ``photos`` keeps the
    planner's read; its photos are resolved by ``carousel_photos``."""
    from app.agents.generation_turn import no_ai_images, words_choose
    from app.services.chat_attachments.attach import PHOTO_LIMITS, board_media_limit, photo_limit

    slides = plan.slides if isinstance(plan.slides, int) and plan.slides >= MIN_SLIDES else None
    if slides is None:
        return "", None, ""
    mode = plan.slide_media if plan.slide_media in ("draw", "photos", "text") else "draw"
    if mode == "text":
        return "text", slides, ""
    if mode == "photos":
        return "photos", slides, ""
    if not words_choose(state) or no_ai_images(state) or not sent_this_turn(state, plan.slides_quote):
        # A turn whose words choose nothing or that draws no AI image, a skill, a retry or Recreate: never
        # paid slides.
        return "text", slides, ""
    if count > 1 or len(languages) > 1:
        return "text", slides, ("Slides are drawn one carousel at a time, so these are written as text "
                                "slides — ask for one carousel to get its slides drawn.")
    limits = {n: photo_limit(n, board_media_limit(state, None, n)) for n in deck_networks(state) if n in PHOTO_LIMITS}
    single = [n for n, limit in limits.items() if limit < MIN_SLIDES]
    if single:
        others = [label(n) for n in limits if n not in single]
        ask = (f" — ask for the carousel for {' or '.join(others)} alone to get it drawn" if others else "")
        return "text", slides, (f"{label(single[0])} takes one image per post, so the slides are written as "
                                f"text{ask}.")
    strictest = min(limits.items(), key=lambda item: item[1]) if limits else None
    cap = min(DRAW_MAX, strictest[1]) if strictest else DRAW_MAX
    if slides <= cap:
        return "draw", slides, ""
    if strictest and strictest[1] <= DRAW_MAX:
        return "draw", cap, f"{label(strictest[0])} shows at most {cap} images, so {cap} slides."
    return "draw", cap, f"One message draws at most {DRAW_MAX} slides, so {DRAW_MAX} slides."


def carousel_photos(state: Any, plan: Any) -> tuple[list[int], str]:
    """Photos mode's slides: ``(chat photo numbers in the order sent, the reply's line)`` —
    the photos the plan names, else this message's; videos, GIFs, gone or expired files left
    out and named; at most the strictest network's image limit. Fewer than two: none."""
    from app.agents.graph.pipeline import photo_notes
    from app.services.chat_attachments import registry
    from app.services.chat_attachments.attach import PHOTO_LIMITS, board_media_limit, photo_limit

    named = [n for n in getattr(plan, "photos", None) or [] if isinstance(n, int) and not isinstance(n, bool)]
    from app.agents.graph.pipeline.post_photos import sent_visual_ids

    asked = list(dict.fromkeys(named or registry.photo_numbers(state, sent_visual_ids(state))))
    live = {int(e["n"]): e for e in photo_notes.live_entries(state)}
    still, left = [], []
    for n in asked:
        entry = live.get(n)
        mime = str((entry or {}).get("mime") or "")
        ok = entry is not None and not registry.expired(entry) and mime.startswith("image/") and mime != "image/gif"
        (still if ok else left).append(n)
    lines = [f"Photo{'s' if len(left) != 1 else ''} {registry.numbers_label(left)} can't be a slide (a video, "
             "a GIF or a file no longer stored), so it is left out."] if left else []
    limits = {n: photo_limit(n, board_media_limit(state, None, n)) for n in deck_networks(state) if n in PHOTO_LIMITS}
    single = [n for n, limit in limits.items() if limit < MIN_SLIDES]
    if single:
        return [], f"{label(single[0])} takes one image per post, so this is not a carousel there."
    if len(still) < MIN_SLIDES:
        return [], " ".join([*lines, "A carousel needs at least 2 photos — send them with the message."])
    strictest = min(limits.items(), key=lambda item: item[1]) if limits else None
    if strictest and len(still) > strictest[1]:
        lines.append(f"{label(strictest[0])} shows at most {strictest[1]} images, so the first "
                     f"{strictest[1]} photos are the slides.")
        still = still[:strictest[1]]
    return still, " ".join(lines)


#: A carousel caption's hashtags against the writing guidelines' "no hashtags unless the user asked".
CAPTION_HASHTAGS = ("3-5 relevant hashtags at the end (this caption is the exception to the writing guidelines; what "
                    "the user or their instructions say of hashtags wins)")


def takes_hashtags(platform: Optional[str]) -> bool:
    """Whether a carousel caption on ``platform`` ends with hashtags (its registry entry's ``caption_hashtags``)."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider is not None and bool(provider.caption_hashtags)


def _hashtags(platform: Optional[str]) -> str:
    return f", and {CAPTION_HASHTAGS}" if takes_hashtags(platform) else ""


def swipes(platform: Optional[str]) -> bool:
    """Whether the post's network shows its images one at a time, to swipe (its destination field)."""
    return _multi_image(platform) == "swipe"


def _call_to_act(platform: Optional[str]) -> str:
    """The caption's call to action: swipe where the network swipes, else look, tap or save."""
    if swipes(platform):
        return "a call to swipe or save"
    return ("a call to look through the images, tap one or save (this network shows them as a grid, "
            "so never \"swipe\")")


def _asked_pictures(plan: Any) -> str:
    """The pictures the chat agent set for a drawn deck (``image.prompts``, as ``image_prompts`` or the one
    ``image_prompt``), for the writer's scenes and look: they carried the user's "documentary photos, no children"
    while the writer drew paper-cut slides with children on them; '' for none."""
    if getattr(plan, "media_request", "none") != "generate":
        return ""
    prompts = [p for p in getattr(plan, "image_prompts", None) or [] if isinstance(p, str) and p.strip()]
    one = str(getattr(plan, "image_prompt", "") or "").strip()
    prompts = prompts or ([one] if one else [])
    if not prompts:
        return ""
    which = "each slide in order" if len(prompts) > 1 else "every slide"
    from app.utils.prompt_data import wrap_user_data

    return (f"- The pictures asked for ({which}): each slide's scene shows its picture and slide_style takes their "
            "look (a photo stays a photo); whatever they rule out is in no scene.\n"
            + wrap_user_data("\n".join(" ".join(p.split()) for p in prompts), tag="pictures") + "\n")


def brief_section(norm: Any) -> str:
    """The writer's carousel rule for the plan's mode; '' for no carousel."""
    mode, slides = getattr(norm, "slide_mode", ""), getattr(norm.plan, "slides", None)
    swipe = swipes(getattr(norm, "content_platform", None))
    if mode == "draw" and slides:
        return (
            "## Carousel\n"
            f"This post is ONE carousel of EXACTLY {slides} slides. Each slide is an image with its words "
            "drawn on it: code draws them from what you return.\n"
            + (f"- The user asked for {norm.slides_asked} slides, but this post takes {slides}: write "
               f"exactly {slides} slides, and every count in the slides and the caption (the cover's \"{slides} "
               f"signs\", \"{slides} tips\") is {slides}, never {norm.slides_asked}. Keep the strongest {slides} of the "
               "slide plan.\n" if getattr(norm, "slides_asked", None) else "") +
            f"- Return \"slides\": a list of EXACTLY {slides} objects in order, each "
            f"{{\"headline\": \"<at most {HEADLINE_WORDS} words ({HEADLINE_CHARS} characters)>\", \"body\": \"<one "
            f"line, at most {BODY_WORDS} words ({BODY_CHARS} characters), or empty>\", \"scene\": \"<what the picture shows behind the words, at "
            f"most {SCENE_CHARS} characters>\"}}, and \"slide_style\": \"<one look for every slide, at most "
            f"{STYLE_CHARS} characters: lettering, palette, illustration or photo style, fitting the topic>\".\n"
            # The user's plan wins: four topics on four slides lost one to a cover.
            + f"- Follow the slide plan in Your task, in its order. Where it fills all {slides} slides, each slide is "
            "its own: no cover or call to action is added and nothing of it is left out for one. Where it leaves "
            "slides free, "
            + "slide 1 is the cover, and with one more free the last slide is a call to action (save, follow, comment).\n"
            + ("" if swipe else "- This network shows the slides as a grid, not a swipe: no slide asks to swipe.\n") +
            "- Headline and body are in the output language, short, exactly as they should read on the image: "
            "no slide numbers, no \"1/5\", no emojis, hashtags or links.\n"
            "- Scene and slide_style are in English and describe only the picture.\n"
            + _asked_pictures(norm.plan) +
            "- `text` is the caption under the carousel: one or two lines of value, "
            f"{_call_to_act(norm.content_platform)}{_hashtags(norm.content_platform)}. No slide numbers or \"1/N\" markers in it, and "
            "never every slide repeated.\n"
            "- `parts` stays null."
        )
    if mode == "photos" and slides:
        return (
            "## Carousel\n"
            f"This post is ONE carousel whose {slides} slides are the user's own photos, in the order sent "
            "(what each shows is in the material above).\n"
            "- `text` is its caption: one or two lines about what the photos show, "
            f"{_call_to_act(norm.content_platform)}{_hashtags(norm.content_platform)}. No slide numbers or \"1/N\" markers.\n"
            "- `parts` stays null."
        )
    if mode:
        return carousel_brief_section(slides)
    return ""


def cut(text: str, limit: int) -> str:
    """``text`` at most ``limit`` characters, cut at a word."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    head = text[:limit + 1].rsplit(" ", 1)[0] if " " in text[:limit + 1] else text[:limit]
    return head.rstrip(" ,;:-")


# ─── a slide's alt, kept through its redos ─────────────────────────────────────
#: The chat's carousel slides by generation id: ``{carousel_id, slide, headline, body, scene}`` —
#: each slide drawn, and each redo or retry of one (``slide_entry``), so its alt stays the
#: slide's words and scene (``attach.photo_alt``).
SLIDES_KEY = "_carousel_slides"
#: How many a chat keeps (the newest).
MAX_SLIDES_KEPT = 80


def slide_alt(slide: dict) -> str:
    """A slide's alt: its headline, line and scene."""
    from app.services.media_library import ALT_TEXT_MAX

    text = ". ".join(str(t).strip().rstrip(".") for t in (slide.get("headline"), slide.get("body"), slide.get("scene"))
                     if t and str(t).strip())
    return cut(text + ".", ALT_TEXT_MAX) if text else ""


def with_slide(state: Any, generation_id: Any, entry: dict) -> dict:
    """The chat's :data:`SLIDES_KEY` with ``entry`` for the image ``generation_id``."""
    kept = dict((state or {}).get(SLIDES_KEY) or {})
    kept.pop(str(generation_id), None)
    kept[str(generation_id)] = entry
    return dict(list(kept.items())[-MAX_SLIDES_KEPT:])


def remember_slide(state: Any, generation_id: Any, entry: dict) -> None:
    state[SLIDES_KEY] = with_slide(state, generation_id, entry)


def slide_of_media(db, state: Any, user_id: Any, media_id: Any) -> Optional[dict]:
    """The slide a post's image is — read from its file name, the chat photo it was copied
    from (``attach.file_photo_key``; a draft copy's source too) and that photo's generation."""
    from app.models.post_media import PostMedia
    from app.services.chat_attachments.attach import file_photo_key
    from app.services.chat_attachments.registry import registry

    slides = (state or {}).get(SLIDES_KEY) or {}
    if not slides or not media_id:
        return None
    try:
        media_uuid = uuid.UUID(str(media_id))
    except ValueError:
        return None
    row = db.query(PostMedia.file_name, PostMedia.copied_from_id).filter(
        PostMedia.id == media_uuid, PostMedia.user_id == user_id).first()
    if row is None:
        return None
    names = [row.file_name]
    if row.copied_from_id is not None:
        names.append(db.query(PostMedia.file_name).filter(PostMedia.id == row.copied_from_id).scalar())
    keys = {k for k in (file_photo_key(n) for n in names) if k}
    for entry in registry(state):
        try:
            hexed = uuid.UUID(str(entry.get("id"))).hex[:12]
        except ValueError:
            continue
        if hexed in keys and str(entry.get("generation_id") or "") in slides:
            return slides[str(entry["generation_id"])]
    return None


def slide_entry(db, state: Any, user_id: Any, *, replace_media_id: Any = None, slide_of: Any = None) -> Optional[dict]:
    """The slide a redo redraws: the failed slide it retries (``slide_of``), else the image it replaces."""
    entry = ((state or {}).get(SLIDES_KEY) or {}).get(str(slide_of)) if slide_of else None
    if entry is None and replace_media_id:
        entry = slide_of_media(db, state, user_id, replace_media_id)
    return entry


def changed_words(words: Optional[dict]) -> dict:
    return {k: " ".join(str(v).split()) for k, v in (words or {}).items() if k in ("headline", "body", "scene") and v}


def _photo_of(state: Any, generation_id: Any) -> Optional[str]:
    from app.services.chat_attachments.registry import registry

    return next((str(e["id"]) for e in registry(state) if str(e.get("generation_id") or "") == str(generation_id)), None)


def deck_photo_ids(state: Any, carousel_id: Any) -> set[str]:
    """The chat photos of a deck's slides as drawn and redone."""
    slides = (state or {}).get(SLIDES_KEY) or {}
    return {p for g, e in slides.items() if e.get("carousel_id") == carousel_id and (p := _photo_of(state, g))}


def cover_photo(state: Any, carousel_id: Any) -> Optional[str]:
    """The deck's cover as it stands: the chat photo of its newest slide-1 draw that was made."""
    slides = (state or {}).get(SLIDES_KEY) or {}
    for generation_id, entry in reversed(list(slides.items())):
        if entry.get("carousel_id") == carousel_id and entry.get("slide") == 1 and (photo := _photo_of(state, generation_id)):
            return photo
    return None


def slide_references(state: Any, entry: dict, references: list[dict]) -> list[dict]:
    """A slide's redraw's base photos: a follower starts from the deck's cover as it stands (its
    lettering and look), the cover from none of the deck's slides; the user's own photos kept."""
    deck = deck_photo_ids(state, entry.get("carousel_id"))
    kept = [r for r in references if not (r.get("kind") == "chat_photo" and str(r.get("id")) in deck)]
    cover = cover_photo(state, entry.get("carousel_id")) if (entry.get("slide") or 1) > 1 else None
    return [{"kind": "chat_photo", "id": cover}, *kept] if cover else kept


def slide_redraw_prompt(entry: dict) -> Optional[str]:
    """A slide's Regenerate or Try again drawn as the deck drew it, from its words as they stand
    now (``carousel_draw.slide_prompt``); None for a slide kept with no look (drawn before)."""
    from app.agents.graph.pipeline.carousel_draw import slide_prompt

    if not entry.get("style") or not entry.get("headline"):
        return None
    return slide_prompt(entry, entry["style"], (entry.get("slide") or 1) > 1, entry.get("aspect") == "16:9")


def slide_edit_prompt(entry: dict, words: dict, asked: str) -> str:
    """The edit of a slide whose words or scene a redo changes, built in code (as ``carousel_draw``
    builds a slide): every word the slide carries, quoted — the new ones replacing the old — and
    nothing else drawn. ``asked``: the planner's description of any other change."""
    words = changed_words(words)
    parts = []
    for key, name in (("headline", "headline"), ("body", "line")):
        new, old = words.get(key), entry.get(key)
        if new:
            parts.append(f'replace its {name} with exactly "{new}"')
        elif old:
            parts.append(f'keep its {name} "{old}" exactly as it is')
    text = "Edit the first attached image, a carousel slide: " + "; ".join(parts) + "." if parts else \
        "Edit the first attached image, a carousel slide."
    if words.get("scene"):
        text += f" Change the picture behind the words to: {words['scene'].rstrip('.')}."
    asked = " ".join(str(asked or "").split())
    if asked:
        text += f" Other changes asked: {asked.rstrip('.')}."
    return text + (" Draw no other words, numbers or marks; spell every word exactly as written. Keep everything else "
                   "on the slide — its layout, lettering style, palette" + ("" if words.get("scene") else ", picture")
                   + " — as it is.")




_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+")


def fit_line(text: str, limit: int) -> str:
    """``text`` within ``limit`` characters: its whole first sentences that fit, else cut at a
    word (no ellipsis) — an over-long slide line is shortened, never a reason to drop the deck."""
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    kept = ""
    for sentence in _SENTENCE_END.split(text):
        joined = f"{kept} {sentence}".strip()
        if len(joined) > limit:
            break
        kept = joined
    return kept or cut(text, limit)


def _missing_headlines(slides: list) -> list[int]:
    return [n for n, slide in enumerate(slides, 1) if not slide.headline.strip()]


def valid_slides(out: Any, count: Optional[int]) -> Optional[list[dict]]:
    """The writer's slides as drawn — ``[{headline, body, scene}]`` — when it returned exactly
    ``count`` with a headline each; a headline, line or scene too long is shortened to fit
    (:func:`fit_line`, :func:`cut`). None only for the wrong count or a missing headline."""
    slides = getattr(out, "slides", None) or []
    if not count or len(slides) != count or _missing_headlines(slides):
        return None
    return [
        {"headline": cut(slide.headline, HEADLINE_CHARS), "body": fit_line(slide.body, BODY_CHARS),
         "scene": cut(slide.scene, SCENE_CHARS)}
        for slide in slides
    ]


def slides_feedback(out: Any, count: int) -> str:
    """The retry message for slides that do not meet the contract: the wrong count, or which
    slides have no headline."""
    slides = getattr(out, "slides", None) or []
    wrong = []
    if len(slides) != count:
        wrong.append(f"you returned {len(slides)} slides, not {count}")
    if missing := _missing_headlines(slides):
        wrong.append(f"slide {', '.join(map(str, missing))} {'has' if len(missing) == 1 else 'have'} no headline")
    return (
        f"Return \"slides\" with EXACTLY {count} objects, each with a headline (at most {HEADLINE_WORDS} words), "
        f"a body of at most {BODY_WORDS} words or empty, and a scene; and \"slide_style\". Wrong: "
        f"{'; '.join(wrong) or 'the slides'}. Keep `text` as the caption."
    )


def text_slides(out: Any) -> str:
    """Whatever slide copy came back laid out as text slides ("1/N", heading, line); '' with none."""
    slides = [s for s in getattr(out, "slides", None) or [] if s.headline.strip()]
    total = len(slides)
    if total < MIN_SLIDES:
        return ""
    return "\n\n".join(
        f"{n}/{total}\n{s.headline.strip()}" + (f"\n{s.body.strip()}" if s.body.strip() else "")
        for n, s in enumerate(slides, 1)
    )


FALLBACK_NOTE = ("The slides could not be written for drawing, so they are text in the caption — nothing "
                 "was drawn or charged.")


def stage(state: Any, post_id: Any, norm: Any, out: Any, slides: Optional[list[dict]]) -> None:
    """Keep this turn's carousel post for its draw (``carousel_draw``): its slides, look,
    count and network; text mode or a fallback keeps only the mode."""
    mode = getattr(norm, "slide_mode", "")
    if not post_id or not mode:
        return
    entry: dict = {"mode": mode if (mode != "draw" or slides) else "text",
                   "count": getattr(norm.plan, "slides", None), "network": norm.content_platform}
    if entry["mode"] == "draw":
        entry.update(slides=slides, style=cut(getattr(out, "slide_style", ""), STYLE_CHARS))
    if mode == "photos":
        entry["photos"] = list(getattr(norm, "slide_photos", None) or [])
    state[STAGE_KEY] = {**(state.get(STAGE_KEY) or {}), str(post_id): entry}


def staged(state: Any, post_id: Any) -> Optional[dict]:
    entry = (state.get(STAGE_KEY) or {}).get(str(post_id))
    return entry if isinstance(entry, dict) else None


def deck_ids(state: Any) -> set[str]:
    """This turn's posts whose media are slides (drawn or the user's photos)."""
    return {pid for pid, e in (state.get(STAGE_KEY) or {}).items()
            if isinstance(e, dict) and e.get("mode") in ("draw", "photos")}
