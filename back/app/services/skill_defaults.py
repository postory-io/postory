"""The skills every user starts with, their text owned here (skills work as in
Claude Code — every skill that is on is offered to the model by its name and "when to use", its text loaded only
where it applies; the defaults change with the product).

Fix & Format ("Post format" until), Writing style (the writers' style rules and
cliché bans, attached by code to every post write, ``always``), three source recipes — Post from my thoughts, Post
from YouTube link, Post from link (3 posts from different angles each) — and Viral post.

Each user holds a row per default (``services.skills.ensure_seeded``): on/off is theirs, and while they have not
edited it (``customized`` false) its name, "when to use", instructions, kind and ``always`` follow this module —
a change here reaches every such row on its user's next read (``DEFAULTS_VERSION``), and a new default reaches
every user the same way, no data migration. An edited row is the user's text and stays as they wrote it.

A default may carry ``parts``: reference sections, by topic, that live here alone and load only when a model
asks for one (the chat's ``use_skill`` with ``part``; a single-shot writer's pick, ``services.skill_pick``) —
the hook for a long guide (an AI image and video production guide), as Claude Code's skill reference files.
Its ``instructions`` stay the short body every use reads.

How each is applied (``services.skills`` docstring): Fix & Format by every format action, by its slug; Writing
style by every post writer (``always``); the recipes and Viral post when the model reads that a request fits
their "when to use" (``description``) — a recipe names "several posts", so a request for one post (a feed item,
an AI app's ``generate_post``) fits none. English only.
"""

from __future__ import annotations

import hashlib
import json
from typing import NamedTuple, NotRequired, TypedDict

from app.agents.shared.post_guidelines import WRITING_STYLE_INSTRUCTIONS
from app.services.post_format import POST_FORMAT_INSTRUCTIONS, POST_FORMAT_SLUG
from app.services import skill_defaults_former, video_director

#: The default whose text is the post writers' style rules (``post_guidelines.writer_rules``).
WRITING_STYLE_SLUG = "writing-style"
CREATE_CHARACTER_SLUG = "create-character"
CREATE_LOCATION_SLUG = "create-location"
#: The sheet defaults and the Element category their picture is saved as (the card's Save as …, MCP's ``save_as``).
SHEET_CATEGORIES = {CREATE_CHARACTER_SLUG: "character", CREATE_LOCATION_SLUG: "location"}

#: Create character's text: one row of four — a tight three-quarter face close-up
#: about a third wide, so the face reads large, then the whole body front, profile, back. It goes to the image model
#: after the prompt as it is, so it speaks to it; the chat's agent reads it too, for the shape and for the prompt it
#: writes; the offer to save the sheet as a Character element is code's (``image_draw.sheet_kind``: the card's button
#: and its line; MCP's ``save_as``). The body views keep the head: image models seldom obey "from the neck down", so
#: the one-face variant is only on ask. A photo is the person themself, on any image model, so a video model that
#: takes a reference can show them.
CREATE_CHARACTER_INSTRUCTIONS = (
    "One wide 16:9 character reference sheet of one character, from the photo or the description.\n"
    "- Four tall panels side by side in one row on a flat mid-gray background, none overlapping, no row below. Far "
    "left, the widest, about a third of the sheet: a tight close-up of the head in a three-quarter view, the face "
    "filling the panel from the hair to the chin and the shoulders cut by the frame, so every feature reads (skin, "
    "eyes, brows, lips, hairline). Then three full-length views at the same scale and camera height, the whole "
    "figure from the top of the head to the shoes in frame with space above and below: the front, the left side in "
    "profile, and the back.\n"
    "- The same face, hair, body, clothes and accessories in every view; an item worn on one side stays on that side. "
    "Standing relaxed, arms loose at the sides, hands empty, a neutral expression.\n"
    "- Flat, even light from the front: no shadow side, no rim light, no shadow on the background.\n"
    "- Clothes plain, with no logos or writing. No text, labels, borders or other objects.\n"
    "- From a photo of a person: the character is that very person, recognisable at once. The face exactly as in the "
    "photo in every view: its shape, eyes, brows, nose, mouth, skin, marks, age, and the hair and build; not made "
    "prettier, younger or smoother. What the photo does not show (the body, the back, the rest of the clothes) is "
    "added to fit them. Its pose, background, light and crop are not kept. Several photos of one person: all of them "
    "together say how they look. Only when a new person who is merely like the one in the photo is asked for, the "
    "photo is put in words and not drawn from.\n"
    "- Photographic unless another style is asked (a cartoon, 3D or anime style the same in every view). An animal or "
    "mascot: the same views, its head in the close-ups.\n"
    "- From words: the prompt describes the one character in full: age, build, face, hair, skin, and every garment "
    "head to toe with its colour, material and how it is worn (jacket open, sleeves rolled up). From a photo of a "
    "person: the prompt says only that it is the very person from the photo, the face exactly as in it, then the "
    "clothes, those it shows as they are and those it does not show chosen once; never their face, hair, eyes, skin, "
    "age or build in words, which the model would draw instead of the photo.\n"
    "- The user may ask for another sheet, and theirs wins over these: other views or framing (only the upper body, "
    "large, for videos that show them from the waist up; no back view; more angles of the face), another layout, "
    "background or shape. Only one face (a sheet for Seedance, or asked): the full-length views framed from the neck "
    "down, the head only in the close-up."
)


#: Create location's text: a place drawn from several angles in one 2x2 sheet, with no person in it, to pass as a
#: reference to a video model beside a character sheet. From a photo it is that same shot edited — the people
#: removed, the frame widened — never the place redrawn from a retelling of it, which moves the camera and changes
#: the props.
CREATE_LOCATION_INSTRUCTIONS = (
    "One wide 16:9 location reference sheet of one place, from the photo or the description, with no one in it.\n"
    "- From a photo (their shop, a frame or screenshot of a video, often with a person in it): the photo is the base "
    "to edit, never a place to draw anew. The sheet is that same shot: the camera where it stood, at its height, "
    "angle, distance and lens, and every wall, piece of furniture and prop where and as it is in the photo (a desk "
    "microphone stays a desk microphone). Every person and what only they hold is removed, and what was behind them "
    "filled in as it would be; the seat or spot they used stays, empty, so a new character can be put there from "
    "the same angle. What is not the place goes too: black bars, captions, subtitles, logos, watermarks, buttons. "
    "The frame is widened to the sheet's shape: the photo's view in the middle, more of the same place around it, "
    "most at the sides, carrying on its walls, floor and light, so it can be cut to any format. Other views only "
    "when asked, after this one. The prompt says what to remove, what stays exactly as in the photo and what the "
    "widened part shows; never the whole place again in its own words, which the model draws instead of the photo.\n"
    "- From a description: as many views as the shots need, never more: what the camera will see decides, then the "
    "place. Each view a photograph in its own panel, thin white gaps between, none overlapping:\n"
    "  - one view, the whole sheet: a backdrop the camera faces head-on and never turns from (the wall behind a "
    "talking head, a desk set for a blog, one shelf);\n"
    "  - two views side by side: a place seen from one side (a corner, a counter, a car seat): straight on, and a "
    "three-quarter view;\n"
    "  - four views in a 2x2 grid: a room, a shop or an open place the camera moves or turns in: the widest view from "
    "a corner at a three-quarter angle, straight on toward its main wall or feature, the reverse angle looking back "
    "the other way, a closer view of the spot where the action happens; outdoors the horizon at one height in all.\n"
    "  Unsure: two for a small place, four for a room or outdoors. Say in one line how many views and why.\n"
    "- The same place in every view: walls, floor, furniture and props in the same positions, the same time of day "
    "and the same light from the same sources; what stands on one side stays on that side.\n"
    "- Make it look built: what the walls and floor are made of, seams and scuffs, light fittings you can see, "
    "corners a little darker. No people or animals, no text, labels or borders.\n"
    "- Photographic unless another style is asked (a cartoon, 3D or anime style the same in every view).\n"
    "- From a description, the prompt describes the one place in full: what it is and its size, the materials and "
    "colours, each piece of furniture and prop where it stands, the windows and every light source, and names each "
    "panel's view.\n"
    "- The user's own views, count, layout or shape win over these."
)


class SkillPart(TypedDict):
    """A reference section of a default, loaded by topic: ``key`` (kebab-case), what it covers (``title``),
    when to read it (``when``) and its text."""

    key: str
    title: str
    when: str
    text: str


class DefaultSkill(TypedDict):
    name: str
    slug: str
    description: str
    kind: str
    instructions: str
    #: Attached by code to every piece of work of its kind (general: a post's text; image; video), never chosen.
    always: bool
    parts: NotRequired[tuple[SkillPart, ...]]
    #: The shape an image skill draws in (one of ``images.models.ASPECTS``), where the caller names none: an AI app's
    #: or the API's ``generate_image`` and the Generate image window (``SkillResponse.aspect``). The chat's agent
    #: reads it from the instructions as the skill's shape (``skill_aspect``). Never synced to a user's row: it stays
    #: the default's, by its fixed slug, edited or not.
    aspect: NotRequired[str]


_VIRAL_DESCRIPTION = "Writes a post built to go viral: hook, re-hook, proof. Use when asked for a viral post"


def _viral_text(end: str) -> str:
    """Viral post's instructions with ``end`` as how it ends (its former end: ``FORMER_DEFAULTS``)."""
    return ("Write each post to be read to the end and shared.\n"
            "- Hook: the first line states the strongest concrete thing in the material - a result, a number, "
            "a tension, a claim someone would argue with. Short, on its own line.\n"
            "- Re-hook: the next line gives a reason to keep reading; it never repeats the hook.\n"
            "- Body: one idea, proved with specifics from the material, short lines, no line that can be cut.\n"
            f"- End: {end}. A question or call to action only where it follows from the post, "
            "and it promises nothing the material does not give.\n"
            "- Never bait, and never a number, story or claim the material does not give.")


DEFAULT_SKILLS: list[DefaultSkill] = [
    {
        "name": "Fix & Format",
        "slug": POST_FORMAT_SLUG,
        "kind": "general",
        "description": "Fix grammar, spelling and typos and format the post for easy reading",
        "instructions": POST_FORMAT_INSTRUCTIONS,
        "always": False,
    },
    {
        "name": "Writing style",
        "slug": WRITING_STYLE_SLUG,
        "kind": "general",
        "description": "Postory's style rules for every post it writes: short paragraphs, no emoji or hashtags "
                       "unless asked, no em dashes, no clichés. Turn it off to write by your own rules.",
        "instructions": WRITING_STYLE_INSTRUCTIONS,
        "always": True,
    },
    {
        "name": "Post from my thoughts",
        "slug": "post-from-thoughts",
        "kind": "general",
        "description": "Turns your thoughts or notes into 3 posts: one close to your words, two from new angles. "
                       "Use when asked for several posts from pasted notes or thoughts, not for one post on "
                       "several networks.",
        "instructions": (
            "Write 3 posts from the user's text (their thoughts, notes or a draft).\n"
            "- Post 1 stays close to their text: their words, order and point, only cleaned up.\n"
            "- Posts 2 and 3 take the same idea from two different angles; each works on its own.\n"
            "- Keep their facts, stance and examples. Add no facts of your own."
        ),
        "always": False,
    },
    {
        "name": "Post from YouTube link",
        "slug": "post-from-youtube-link",
        "kind": "general",
        "description": "Turns the video at a YouTube link into 3 posts from different angles. "
                       "Use when asked for several posts from a YouTube video, not for one post on several networks "
                       "(\"posts for all my socials\").",
        "instructions": (
            "Write 3 posts from the YouTube video at the link the user sent, using the notes taken from it.\n"
            "- Find its strongest points: the main idea, a surprising fact or number, a practical takeaway.\n"
            "- Each post builds on a different one and makes sense to someone who hasn't watched the video.\n"
            "- Names, numbers and claims exactly as the video gives them."
        ),
        "always": False,
    },
    {
        "name": "Post from link",
        "slug": "post-from-link",
        "kind": "general",
        "description": "Turns an article or page into 3 posts from different angles. "
                       "Use when asked for several posts from a link, not for one post on several networks "
                       "(\"posts for all my socials\").",
        "instructions": (
            "Write 3 posts from the page at the link the user sent.\n"
            "- Follow how the page is built: a list gives a post covering the list, a story keeps its arc, "
            "a comparison compares.\n"
            "- Each post takes a different angle and makes sense without opening the link.\n"
            "- Facts, names and numbers exactly as the page gives them."
        ),
        "always": False,
    },
    {
        "name": "Viral post",
        "slug": "viral-post",
        "kind": "general",
        "description": _VIRAL_DESCRIPTION,
        "instructions": _viral_text("the strongest fact or consequence in the material, never a slogan that restates "
                                    "what came before"),
        "always": False,
    },
    {
        "name": "Create character",
        "slug": CREATE_CHARACTER_SLUG,
        "kind": "image",
        "description": "Draws one character sheet of a person, animal or mascot, from words or from a photo (an avatar "
                       "of the very person in it): the face close up and the whole body from several sides, to keep "
                       "one hero across images and videos. Use to create or design a character or an avatar, or for a "
                       "character sheet.",
        "instructions": CREATE_CHARACTER_INSTRUCTIONS,
        "always": False,
        "aspect": "16:9",
    },
    {
        "name": "Create location",
        "slug": CREATE_LOCATION_SLUG,
        "kind": "image",
        "description": "Draws one sheet of an empty place to reuse across images and videos: from a photo, that "
                       "shot with every person removed and the frame widened; from words, the angles its shots need. "
                       "Use to create a location, a set or a background to reuse, or for a location sheet.",
        "instructions": CREATE_LOCATION_INSTRUCTIONS,
        "always": False,
        "aspect": "16:9",
    },

]

#: The prefix of an internal skill's id in a turn's catalog and entries: it has no row of its own.
INTERNAL_ID_PREFIX = "internal:"

#: Skills Postory keeps in code, no user's row, never in Settings → Skills: the Home agent's catalog lists them and
#: ``use_skill`` reads them from here, loaded only when needed.
INTERNAL_SKILLS: list[DefaultSkill] = [
    {
        # The Video Director: its parts by topic, the models one made from the video cards
        # (``video_director``, ``videos.model_facts``).
        "name": "Video Director",
        "slug": video_director.VIDEO_DIRECTOR_SLUG,
        "kind": "video",
        "description": video_director.DESCRIPTION,
        "instructions": video_director.INSTRUCTIONS,
        "always": False,
        "parts": video_director.parts(),
    },
]


def internal_catalog() -> list[dict]:
    """The internal skills as a turn's catalog lists them (``skills.catalog``'s shape)."""
    return [{"id": INTERNAL_ID_PREFIX + s["slug"], "slug": s["slug"], "name": s["name"], "kind": s["kind"],
             "description": s["description"], "internal": True,
             "parts": [{"key": p["key"], "title": p["title"], "when": p["when"]} for p in s.get("parts") or ()]}
            for s in INTERNAL_SKILLS]


def internal_entry(skill_id: str, *, auto: bool = True) -> dict | None:
    """The turn's entry of an internal skill by its catalog id (``internal:<slug>``), or None."""
    slug = skill_id[len(INTERNAL_ID_PREFIX):] if str(skill_id).startswith(INTERNAL_ID_PREFIX) else None
    found = next((s for s in INTERNAL_SKILLS if s["slug"] == slug), None)
    if found is None:
        return None
    return {"id": INTERNAL_ID_PREFIX + found["slug"], "slug": found["slug"], "name": found["name"],
            "kind": found["kind"], "instructions": found["instructions"], "auto": auto}


def default_skills() -> list[DefaultSkill]:
    """The defaults every user gets (English only)."""
    return DEFAULT_SKILLS


def default_by_slug(slug: str) -> DefaultSkill | None:
    """The default on ``slug`` now, or None."""
    return next((d for d in default_skills() if d["slug"] == slug), None)


def aspect_of(slug: str) -> str | None:
    """The shape the default on ``slug`` draws in (``DefaultSkill.aspect``), or None."""
    default = default_by_slug(slug)
    return default.get("aspect") if default else None


def parts_of(slug: str) -> tuple[SkillPart, ...]:
    """The reference parts of the default or internal skill on ``slug`` (none for any other skill)."""
    default = default_by_slug(slug) or next((s for s in INTERNAL_SKILLS if s["slug"] == slug), None)
    return tuple(default.get("parts") or ()) if default else ()


def defaults_version() -> str:
    """A short hash of every default's text as shipped now: a user's rows synced to another one are brought to
    it on their next read (``services.skills.ensure_seeded``)."""
    blob = json.dumps(default_skills(), sort_keys=True, default=list)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


class ShippedText(NamedTuple):
    name: str
    description: str
    instructions: str


_FIX_FORMAT_TEXT = (
    "Fix grammar, spelling, punctuation and typos. Keep the meaning, tone, voice and language: never translate, "
    "and leave what is already right as it is.\n\n"
    "Formatting:\n"
    "- If the post is 1-2 sentences, no line breaks: make it a one-liner.\n"
    "- If the post is 3+ sentences, break it into paragraphs with line breaks.\n"
    "- Use frequent line breaks (white space is your friend).\n"
    "- Use \"-\" in lists, not bullet points.\n"
    "- No hashtags or emojis unless the user asks for them.\n"
    "- Don't use \"→\", use \"->\" instead.\n"
    "- Never add an em dash (—) the author did not write: use a hyphen, comma, colon or a new sentence instead. "
    "Keep one the author wrote.\n"
    "- No markdown formatting."
)
_FIX_FORMAT_DESCRIPTION = "Fix grammar, spelling and typos and format the post for easy reading"
_YOUTUBE_DESCRIPTION = "Turns a YouTube video into 3 posts from different angles. Send the video link with it."
_YOUTUBE_LINK_DESCRIPTION = "Turns the video at a YouTube link into 3 posts from different angles. Send the link with it."
_THOUGHTS_TEXT = (
    "Write 3 posts from the user's text (their thoughts, notes or a draft).\n"
    "- Post 1 stays close to their text: their words, order and point, only cleaned up.\n"
    "- Posts 2 and 3 take the same idea from two different angles; each works on its own.\n"
    "- Keep their facts, stance and examples. Add no facts of your own."
)
_LINK_TEXT = (
    "Write 3 posts from the page at the link the user sent.\n"
    "- Follow how the page is built: a list gives a post covering the list, a story keeps its arc, "
    "a comparison compares.\n"
    "- Each post takes a different angle and makes sense without opening the link.\n"
    "- Facts, names and numbers exactly as the page gives them."
)
_YOUTUBE_POINTS = (
    "\n- Find its strongest points: the main idea, a surprising fact or number, a practical takeaway.\n"
    "- Each post builds on a different one and makes sense to someone who hasn't watched the video.\n"
    "- Names, numbers and claims exactly as the video gives them."
)

#: What a default was before, by the slug it has now: each text it shipped with, and the slug it
#: shipped on. Frozen and compared for equality only: a user's row that still carries one of these
#: IS that default (``services.skills._adopt_defaults``), and a row never synced yet that
#: carries one is untouched, so it follows this module from then on (``_sync_defaults``). A change to a
#: default's slug adds what it was here, in the same commit; a text change no longer needs it once every
#: row is synced, but is added all the same while rows synced before ``customized`` existed may wait.
FORMER_DEFAULTS: dict[str, tuple[tuple[str, ShippedText], ...]] = {
    "fix-format": (
        ("post-format", ShippedText("Default post format", _FIX_FORMAT_DESCRIPTION, _FIX_FORMAT_TEXT)),
        ("post-format", ShippedText("Post format", _FIX_FORMAT_DESCRIPTION, _FIX_FORMAT_TEXT)),
    ),
    "post-from-youtube-link": (
        ("post-from-youtube", ShippedText(
            "Post from YouTube", _YOUTUBE_DESCRIPTION,
            "Write 3 posts from the YouTube video the user sent, read from its subtitles." + _YOUTUBE_POINTS)),
        ("post-from-youtube", ShippedText(
            "Post from YouTube", _YOUTUBE_DESCRIPTION,
            "Write 3 posts from the YouTube video the user sent, from the notes on it." + _YOUTUBE_POINTS)),
        ("post-from-youtube", ShippedText(
            "Post from YouTube link",
            "Turns the video at a YouTube link into 3 posts from different angles. Send the link with it.",
            "Write 3 posts from the YouTube video at the link the user sent, using the notes taken from it."
            + _YOUTUBE_POINTS)),
        ("post-from-youtube-link", ShippedText(
            "Post from YouTube link", _YOUTUBE_LINK_DESCRIPTION,
            "Write 3 posts from the YouTube video at the link the user sent, using the notes taken from it."
            + _YOUTUBE_POINTS)),
        ("post-from-youtube-link", ShippedText(
            "Post from YouTube link", "Turns the video at a YouTube link into 3 posts from different angles. "
            "Use when asked for several posts from a YouTube video.",
            "Write 3 posts from the YouTube video at the link the user sent, using the notes taken from it."
            + _YOUTUBE_POINTS)),
    ),
    "post-from-thoughts": (
        ("post-from-thoughts", ShippedText(
            "Post from my thoughts",
            "Turns your thoughts or notes into 3 posts: one close to your words, two from new angles. "
            "Paste your text with it.", _THOUGHTS_TEXT)),
        ("post-from-thoughts", ShippedText(
            "Post from my thoughts",
            "Turns your thoughts or notes into 3 posts: one close to your words, two from new angles. "
            "Use when asked for several posts from pasted notes or thoughts.", _THOUGHTS_TEXT)),
    ),
    "viral-post": (
        ("viral-post", ShippedText("Viral post", _VIRAL_DESCRIPTION, _viral_text("the line worth quoting"))),
    ),
    # Writing style, Create character and Create location as shipped before, frozen in ``skill_defaults_former``.
    **{slug: tuple((slug, ShippedText(name, description, text)) for _digest, name, description, text in versions)
       for slug, versions in skill_defaults_former.FORMER.items()},
    "post-from-link": (
        ("post-from-link", ShippedText(
            "Post from link", "Turns an article or page into 3 posts from different angles. Send the link with it.",
            _LINK_TEXT)),
        ("post-from-link", ShippedText(
            "Post from link", "Turns an article or page into 3 posts from different angles. "
            "Use when asked for several posts from a link.", _LINK_TEXT)),
    ),
}


def default_slugs(default: DefaultSkill) -> tuple[str, ...]:
    """The slugs this default has had, its current one first."""
    former = FORMER_DEFAULTS.get(default["slug"], ())
    return tuple(dict.fromkeys((default["slug"], *(slug for slug, _ in former))))


def shipped_texts(default: DefaultSkill) -> frozenset[ShippedText]:
    """Every text this default has shipped with, its current one too."""
    now = ShippedText(default["name"], default["description"], default["instructions"])
    return frozenset((now, *(text for _, text in FORMER_DEFAULTS.get(default["slug"], ()))))
