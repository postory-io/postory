"""The intent router's structured output and its tolerant parsers.

``RouteDecision`` is the router's output schema; ``parse_route_decision`` and
``parse_reply_language`` read it whatever shape it arrives in (a model, a JSON
string, a cut-off JSON string or a dict; free text falls back), so
``routing.route_mapper`` never fails on it.
"""

import json
from json.decoder import scanstring
from typing import Any, Literal, Optional

# ADK's own fence strip, so this reads the text ADK's schema check read.
from google.adk.utils._schema_utils import _strip_json_code_fence
from pydantic import BaseModel, Field

from app.agents.shared.networks import canonical_platform, every_platform, platforms

#: The networks an account may be on: every registry network, a preview one too (``shared/networks.every_platform``),
#: fixed at import — the router's structured-output schema is built once, outside a turn, where ``platforms()``
#: holds no preview network; who may use one is :func:`parse_account_platform`'s call-time check.
AccountPlatform = Literal[every_platform()]  # type: ignore[valid-type]


class RouteDecision(BaseModel):
    """Structured intent-router output."""

    intent: Literal[
        "CONSULT", "CREATE", "EDIT", "THREAD_EDIT", "MANAGE", "SCHEDULE", "ACCOUNT_CHECK", "IMAGE"
    ]
    reason: str = ""
    # The language the CURRENT COMMAND is written in, by its English name — the
    # finalize replies ("Created!") are localized to it (reply_language.py).
    # Empty when the command carries no words to tell by (a bare link or handle).
    reply_language: str = ""
    # The one word of the CURRENT COMMAND only that language has, copied verbatim
    # (``reply_language.proven_language`` checks it is there: d).
    language_quote: str = ""
    # The language the creator's saved Assistant Instructions (or this command) say every
    # reply to them goes in ("always answer me in Ukrainian"), by its English name; "" when
    # none says. It outranks reply_language for replies only, never for posts.
    instructed_reply_language: str = ""
    # The CURRENT COMMAND asks to replace or remove EVERY post on the board ("replace
    # them with 3 about tea", "…", "start over"). Decides only whether the
    # reply offers the one-click archive button; it never archives anything itself.
    asks_to_replace_all: bool = False
    regenerate_post_ids: list[str] = Field(default_factory=list, description=
        "Active post ids to REPLACE with regenerated variants, only when the CURRENT COMMAND "
        "requests regeneration or corrects the generated result. Empty for additions, new topics, "
        "advice, pure removal, or instructions inside pasted post material, and for a concrete "
        "change to a post's current text (a hashtag, hook, CTA, emoji, line or word added or "
        "changed, shorter or longer, one network's version): that is EDIT. Use latest batch ids "
        "for an unselected follow-up; with a selection use only its id, unless the command names "
        "other posts by number (then their ids, and regenerate_quote).")
    regenerate_quote: str = Field("", description=
        "The CURRENT COMMAND's words naming the posts in regenerate_post_ids by their number, copied "
        "verbatim ('posts 6 and 7'); empty when it names none by number.")
    combine_post_ids: list[str] = Field(default_factory=list, description=
        "Active post ids (two or more) the CURRENT COMMAND asks to turn into ONE post: combine, "
        "merge or join posts, or rewrite several posts as one ('combine posts 1 and 2 into one', "
        "'rewrite posts 2 to 4 as one post', 'об\'єднай пости 1 і 2 в один', 'перепиши пости 2-4 "
        "як один пост'). Empty otherwise, and for a thread's parts made into one post "
        "(thread_structure).")
    # The CURRENT COMMAND writes from a link the user pasted in an EARLIER message
    # ("write posts from it" after discussing a link) and holds no link itself: the
    # link step reads that earlier link (pipeline/earlier_source.py).
    source_in_earlier_message: bool = False
    # The CURRENT COMMAND accepts the previous assistant turn's offer to write ("write
    # it", "draft it", "…", "the second one"): CONSULT then becomes CREATE in
    # a non-ASSIST project (route_mapper).
    accepts_offer: bool = False
    # The CURRENT COMMAND only answers the last reply's "which account?" by naming one
    # ("@handle", "the second one"): when that reply held a schedule it could not place,
    # the answer completes it (route_mapper).
    answers_account_question: bool = False
    # A MANAGE save or a SCHEDULE that ALSO asks for an image made for the post ("add an AI
    # image to this post, then save it as a draft"): the image is drawn first, then the post
    # saved or placed with it (pipeline/image_first.py). ``image_quote``: the
    # image ask's words, copied verbatim (code checks they are this turn's).
    image_requested: bool = False
    image_quote: str = ""
    # A MANAGE, SCHEDULE or CREATE that ALSO asks to change a board post's text ("make post 2
    # shorter and schedule it for Fri 9", "fix the typo and save to drafts", "shorten post 3 and
    # write one about tea"): the edit runs first, then the save, schedule (pipeline/edit_first.py)
    # or new post. ``edit_quote``: the edit ask's words, copied verbatim
    # (code checks they are this turn's). A pick answering the last reply's question ("which one?" →
    # "the 12:00 one", "post 1") carries the change its request asked, quoted from that request —
    # an EDIT too for a plain board edit.
    edit_requested: bool = Field(default=False, description=(
        "MANAGE/SCHEDULE/CREATE also changes a board post's text, thread parts or follow-up waits. "
        "Adding an own comment with a delay while saving/leaving a draft needs true, edit_quote "
        "and thread_structure=true, even on a single root post."))
    edit_quote: str = ""
    manage_quote: str = Field(default="", description=(
        "MANAGE with edit_requested: ONLY the remaining management request after the edit, "
        "copied verbatim from the CURRENT COMMAND, including its target/accounts. "
        "For an added delayed comment then 'Leave everything as a draft', copy that draft instruction. "
        "No comment, text or wait edit in this quote. Empty otherwise."))
    # That change is to a CALENDAR post not on the board ("edit my Friday post"): the SCHEDULE
    # branch's open op brings it onto the board first, then the edit runs (edit_first).
    edits_calendar_post: bool = False
    # A MANAGE or SCHEDULE that ALSO asks to WRITE a new post ("remove post 2 and write one about
    # coffee"): that ask's words, verbatim. Not done this turn; the reply says so (edit_first).
    # On a CREATE with ``edit_requested``, or an EDIT, the new post is written after the edit.
    create_quote: str = ""
    # Retry the unfinished source request, rather than introduce a new topic.
    resume_source_request: bool = False
    # The CURRENT COMMAND changes a thread's parts or structure: make or split into a
    # thread, add, remove, reorder or merge parts. A THREAD_EDIT without it and with no
    # thread on the board is a content edit (route_mapper).
    thread_structure: bool = Field(default=False, description=(
        "True for adding/removing/changing own follow-up comment parts or their waits, including "
        "a FIRST comment under a single root post with no part number; also split/reorder/merge. "
        "The wait is after the root/previous part, not a date to publish the root. "
        "With a save/leave-as-draft ask: MANAGE plus edit_requested=true and edit_quote."))
    # The platform of the account the user asks to check, only when they name it.
    account_platform: Optional[AccountPlatform] = None
    # Chat photos (by the numbers the user sees) the CURRENT COMMAND asks to look at
    # again: the read node reads each once more with the command as its focus
    # (pipeline/chat_photos.py). A detail question is answered from the stored notes.
    # With a photo from an image's Edit button sent (``image_defaults.edit_photo_id``): the
    # CURRENT COMMAND asks only for words — the post's text, a caption, a question — not a
    # change of that image. Else route_mapper makes the turn an IMAGE edit of it.
    text_only: bool = False
    photo_reread: list[int] = Field(default_factory=list, description=
        "Numbers of photos ALREADY IN THE CHAT the CURRENT COMMAND explicitly asks to look at "
        "again or re-check. Empty otherwise.")
    # The user's saved skills to apply this turn, by name: code keeps only names in this
    # turn's <available_skills> (agents/shared/turn_skills.router_picks).
    skill_names: list[str] = Field(default_factory=list, description=
        "Names from <available_skills> whose description clearly fits what the CURRENT COMMAND asks "
        "for. Empty when none clearly fits or the input has no <available_skills>. Only names that "
        "block lists (the skills the user already chose are not in it).")


_WHITESPACE = " \t\n\r"


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in _WHITESPACE:
        i += 1
    return i


def intent_from_json_prefix(text: str, allowed: tuple[str, ...]) -> Optional[str]:
    """The ``intent`` of a router reply that may be cut off, read as JSON tokens.

    Walks the top-level object key by key (a cut reply never parses whole) and
    returns ``intent`` only when its string token is complete and one of
    ``allowed``; None when the reply ends before that (``{"intent``,
    ``{"intent":"CRE``). Reads the structured field, never words of the text.
    """
    text = _strip_json_code_fence(text.strip()) if text else ""
    i = _skip_ws(text, 0)
    if not text.startswith("{", i):
        return None
    i += 1
    decoder = json.JSONDecoder()
    while True:
        i = _skip_ws(text, i)
        if not text.startswith('"', i):
            return None  # "}", the end of the cut text, or not JSON
        try:
            key, i = scanstring(text, i + 1)
            i = _skip_ws(text, i)
            if not text.startswith(":", i):
                return None
            i = _skip_ws(text, i + 1)
            if key == "intent":
                if not text.startswith('"', i):
                    return None
                value, _ = scanstring(text, i + 1)
                return value if value in allowed else None
            _, i = decoder.raw_decode(text, i)
        except ValueError:  # a token cut mid-way
            return None
        i = _skip_ws(text, i)
        if not text.startswith(",", i):
            return None
        i += 1


def fail_open_decision(text: str, allowed: tuple[str, ...], fallback: str) -> RouteDecision:
    """The decision for a router reply that failed its schema: its intent when the
    reply already holds a whole valid one, else ``fallback``; every other field at
    its default (no reply language: the turn keeps the language it would for a
    command with none)."""
    intent = intent_from_json_prefix(text, allowed) or fallback
    return RouteDecision(intent=intent, reason="fail-open: the router reply failed its schema")


def parse_reply_language(node_input: Any) -> str:
    """The router's reply_language, tolerantly; '' when absent or unparseable."""
    raw = node_input
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return ""
    if not isinstance(raw, dict):
        return ""
    language = str(raw.get("reply_language") or "").strip()
    # A language name, not a sentence the model slipped in.
    return language if 0 < len(language) <= 40 else ""


def parse_route_decision(node_input: Any, allowed: tuple[str, ...], fallback: str) -> tuple[str, str]:
    """Extract (intent, reason) from a router node's output, tolerantly."""
    raw = node_input
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            # Only the structured intent field of a cut-off JSON reply, never an
            # intent name found among the words of the text.
            intent = intent_from_json_prefix(raw, allowed)
            if intent:
                return intent, "read from a cut-off JSON reply"
            return fallback, f"unparseable router output: {raw[:200]!r}"
    if isinstance(raw, dict):
        intent = str(raw.get("intent", "")).upper()
        if intent in allowed:
            return intent, str(raw.get("reason", ""))
        return fallback, f"unknown intent {intent!r}"
    return fallback, f"unexpected router output type {type(raw).__name__}"


def _as_dict(node_input: Any) -> dict:
    raw = node_input
    if isinstance(raw, BaseModel):
        raw = raw.model_dump()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return {}
    return raw if isinstance(raw, dict) else {}


def parse_account_platform(node_input: Any) -> str:
    """The router's ``account_platform`` (a registry platform, "x" for "twitter"), or ""
    when unset or not a network the registry has."""
    value = _as_dict(node_input).get("account_platform")
    name = canonical_platform(value) if isinstance(value, str) else None
    return name if name in platforms() else ""


#: At most this many photo numbers are taken from one decision (the read budget).
MAX_PHOTO_REREAD = 10


def parse_photo_reread(node_input: Any) -> list[int]:
    """The router's ``photo_reread`` numbers, tolerantly: positive ints (or digit
    strings), deduplicated in order; ``[]`` when absent or malformed."""
    value = _as_dict(node_input).get("photo_reread")
    if not isinstance(value, list):
        return []
    numbers: list[int] = []
    for item in value:
        if isinstance(item, str) and item.strip().isdigit():
            item = int(item.strip())
        if isinstance(item, int) and not isinstance(item, bool) and item > 0 and item not in numbers:
            numbers.append(item)
    return numbers[:MAX_PHOTO_REREAD]


def parse_instructed_language(node_input: Any) -> str:
    """The router's ``instructed_reply_language``: a language name, or ""."""
    value = _as_dict(node_input).get("instructed_reply_language")
    value = value.strip() if isinstance(value, str) else ""
    return value if 0 < len(value) <= 40 else ""


def parse_language_quote(node_input: Any) -> str:
    """The router's ``language_quote``, or "" when absent."""
    value = _as_dict(node_input).get("language_quote")
    return value.strip()[:80] if isinstance(value, str) else ""


def parse_route_flag(node_input: Any, field: str) -> bool:
    """A boolean field of the router's output, tolerantly; False when absent."""
    value = _as_dict(node_input).get(field)
    if isinstance(value, str):
        return value.strip().casefold() == "true"
    return value is True
