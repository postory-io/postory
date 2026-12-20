"""The one fast post formatter: Haiku's prompt, schema and parse, for every surface.

Every formatter of a post goes through here — the in-modal assistant
(``/api/assistant/edit``, ``assistant_edit``), the Calendar card's Fix & format, the
chat's Format button, the agent's format actions and MCP / API v1 — so the rules and
the model never desync. No billing, no BackgroundTasks,
no DB session in the model call: a caller that charges reserves and settles itself
(``assistant_credit``).

The contract other modules import:

- :func:`format_texts` — every text of one post (the main text, each thread part, each
  network's version) formatted in parallel, each on its own: a thread's part
  boundaries never move. Per text, ``new_text`` is None when nothing changed
  (:func:`drop_no_op`), and ``over_limit`` marks a text whose formatted length, as its
  network counts it (``post_length``), passes ``char_limit``: it keeps its original
  text, never cut. Raises ``LLMError`` when the model call fails.
- :func:`format_rules` — the rules to format by: the instructions of the user's own
  enabled default skill Fix & Format (:data:`POST_FORMAT_SLUG`); turned off, :data:`FIX_ONLY_INSTRUCTIONS` —
  the fixes alone, no formatting rule of ours (off is never applied); :func:`user_format` with the skill they are from, for a
  turn that names it.
- :data:`POST_FORMAT_INSTRUCTIONS` — the built-in rules (the default skill's
  instructions, ``skill_defaults``; so this module never imports it).
- :data:`QUICK_ACTIONS` — ``format`` (layout only, words unchanged), ``grammar``
  (fixes only, layout unchanged), ``fix-format`` (both): a structured key, never read
  from an instruction's words.

The assistant's own pieces (:func:`build_prompt`, :func:`parse_result`,
:func:`parse_cut`, :func:`complete`, the schemas) live here too, so its edits and a
format are one model call shape.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Literal, Optional, get_args

from app.agents.shared.post_guidelines import EDITOR_EM_DASH_RULE
from app.schemas.assistant import AssistantChannel, AssistantEditRequest, QuickAction
from app.services import assistant_parts as parts_mode
from app.services import assistant_reply
from app.services.llm import get_llm_client
from app.services.llm.openrouter import llm_attribution
from app.services.post_length import post_length

logger = logging.getLogger("app.api.routes.assistant")

MODEL = "claude-haiku-5-5"

#: The default skill whose instructions are the format rules (``format_rules``): Fix & Format.
POST_FORMAT_SLUG = "fix-format"

QUICK_ACTIONS: tuple[str, ...] = get_args(QuickAction)

# The one rule set: the composer assistant's Fix & format rules (its list rule wins
# over the chat writers' "a list only when asked") with the editor's
# dash rule (EDITOR_EM_DASH_RULE: an editor adds no em dash and keeps the author's).
# The writers' own BASE_FORMATTING (post_guidelines) is for writing new text.
POST_FORMAT_INSTRUCTIONS = """\
Fix grammar, spelling, punctuation and typos. Keep the meaning, tone, voice and language: \
never translate, and leave what is already right as it is.

Formatting:
- If the post is 1-2 sentences, no line breaks: make it a one-liner.
- If the post is 3+ sentences, break it into paragraphs with line breaks.
- Use frequent line breaks (white space is your friend).
- Use "-" in lists, not bullet points.
- No hashtags or emojis unless the user asks for them.
- Don't use "→", use "->" instead.
- Never add an em dash (—) the author did not write: use a hyphen, comma, colon or a new \
sentence instead. Keep one the author wrote.
- No markdown formatting."""

#: What a format runs on when the user turned Fix & Format off: the fix the action is, no layout,
#: emoji, arrow or dash rule of ours.
FIX_ONLY_INSTRUCTIONS = """\
Fix grammar, spelling, punctuation and typos. Keep the meaning, tone, voice, language and layout as the author \
wrote them: never translate, and leave what is already right as it is."""

SYSTEM_PROMPT = (
    "You are a social-media post writer assistant embedded in a post editor. The user "
    "is composing a single post and asks you for quick edits (format, fix grammar "
    "and typos, rewrite, shorten, expand, translate and similar). Apply the instruction to the "
    "post and return the full updated post. Preserve the author's voice, language, "
    "meaning, and intent. Do not invent new content or add hashtags, emojis, or links unless the user "
    "asks for them. Change only what is asked. When the instruction is itself a full revised "
    "version of the post, it is the author's new text: make it the post, fixing only what they "
    "ask, so their wording wins over the current text. When a selection is provided, edit "
    "only that portion and return the entire post with just that portion updated. If "
    "the user only asks a question or no edit is needed, leave the post unchanged and "
    "set new_post_text to null. Always give a short, friendly reply describing what "
    "you did, naming only changes actually present in new_post_text. Return the post text "
    "only: never wrap it in quotes or code fences. " + EDITOR_EM_DASH_RULE
)

# Said beside SYSTEM_PROMPT by the composer's assistant, which edits words alone.
CHAT_RULE = (
    "You only change the words of this post. You cannot make, add, change or look at images or videos, "
    "search the web, read links, schedule or publish, pick channels, or see or change other posts. Asked for "
    "any of that, do the part that is an edit of the words, if there is one, set needs_chat to true, and "
    "say in the reply in one sentence that it can be done in the Postory chat, with this post open there. "
    "Never claim it is done. needs_chat is false for every request you can fulfil yourself, a question you can "
    "answer from the post too."
)

# The reply's language is the model's read of the instruction, and the length it states
# is code's count (assistant_reply).
RESPONSE_SCHEMA = assistant_reply.with_reply_fields({
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "new_post_text": {"type": ["string", "null"]},
        "needs_chat": parts_mode.NEEDS_CHAT,
    },
    "required": ["reply", "new_post_text", "needs_chat"],
    "additionalProperties": False,
}, length=True)
PARTS_SCHEMA = assistant_reply.with_reply_fields(parts_mode.PARTS_SCHEMA)

# The lean answer of a format whose caller shows no model reply (the chat card's Format,
# the agent's format, the /fix-format skill, MCP and API): the text alone, no reply,
# language or length fields (perf, 11-29: 553 completion tokens for a
# three-sentence post with thinking and the reply fields, 3.2 s).
FORMAT_SCHEMA = {
    "type": "object",
    "properties": {
        # Written first, so the no-thinking call counts before it writes (without
        # it a 3-sentence text often came back one block or null). Code never reads it.
        "sentences": {
            "type": "integer",
            "description": "How many sentences the current post has, counted before you write.",
        },
        "new_post_text": {
            "type": ["string", "null"],
            "description": "The full updated post. A paragraph break is a blank line (\\n\\n).",
        },
    },
    "required": ["sentences", "new_post_text"],
    "additionalProperties": False,
}

# Without thinking Haiku skipped "3+ sentences -> paragraphs" on the default rules: a card
# text, MCP thread parts and a clean REST text came back one block or "unchanged".
# The layout is stated as a check it makes, with one worked example.
LAYOUT_RULE = (
    "When the action formats, layout is part of the change: count the post's sentences first "
    "(the sentences field) and read what the format rules say for that count. Where they ask for "
    "paragraphs or line breaks, write them as real newlines, a paragraph break being a blank line "
    "(\\n\\n): under such a rule a post of 3 or more sentences has at least two paragraphs, never "
    "one block, even when its words need no fix. A post in one block that the rules ask to split "
    "does not follow them, so it is never null."
)

LAYOUT_EXAMPLE = (
    "Example, Fix & format under rules that split 3+ sentences into paragraphs.\n"
    "Post: \"We moved to a new office. The team loves the light. Come visit us next week.\"\n"
    "Answer: {\"sentences\": 3, \"new_post_text\": \"We moved to a new office.\\n\\nThe team loves "
    "the light.\\n\\nCome visit us next week.\"}"
)

FORMAT_SYSTEM_PROMPT = (
    "You fix and format a social-media post for its author. Apply the action to the post and "
    "return the full updated post in new_post_text. Go through the format rules one by one and "
    "apply each that the action covers. " + LAYOUT_RULE + " Preserve the author's voice, language, "
    "meaning, and intent. Do not invent new content or add hashtags, emojis, or links unless the "
    "format rules ask for them. Set new_post_text to null only when the post already follows every "
    "rule the action covers, its layout too. Return the post text only: never wrap it in quotes or "
    "code fences. " + EDITOR_EM_DASH_RULE + "\n\n" + LAYOUT_EXAMPLE
)

# "Cut to N" is one call. Haiku at low effort cannot hit a character count
# without counting it out in thinking; asked for one answer it either overshoots
# (~2 s) or counts (5-12 s), and a re-cut doubled the wait. So it writes three
# versions of shrinking length, loosely sized, and code picks the one that fits
# (11-04: 12 of 12 fit in one call, no chopped sentences).
CUT_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "candidates": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["reply", "candidates"],
    "additionalProperties": False,
}

# The instruction each quick action sends (the edit log's and the prompt's last line).
QUICK_INSTRUCTIONS = {
    "format": "Format this post.",
    "grammar": "Fix grammar in this post.",
    "fix-format": "Fix and format this post.",
}

# Each action is stated after the rules and bounds them: a Format of a post with
# typos changes no word, though the rules open with "Fix grammar" (live run 11-29).
_ACTION_BLOCKS = {
    "format": (
        "Action: Format. Apply only the layout part of the format rules above: line breaks, "
        "paragraphs, list markers and symbols. Keep every word exactly as written, its spelling, "
        "capitalization and punctuation inside sentences too: fix no typo and reword nothing, "
        "even where the rules ask for fixes."
    ),
    "grammar": (
        "Action: Fix grammar. Fix all spelling, grammar, punctuation mistakes and typos. Keep the "
        "meaning, tone, voice and language unchanged. Do not reformat: keep the line breaks, "
        "paragraphs and lists exactly as they are; of the format rules above, follow only what "
        "they say about fixing the text."
    ),
    "fix-format": (
        "Action: Fix & format. Fix all spelling, grammar, punctuation mistakes and typos, then "
        "lay the post out by the format rules above: its line breaks and paragraphs too, not the "
        "words alone. Keep the meaning, tone, voice and language unchanged."
    ),
}


def rules_block(rules: str) -> str:
    """The format rules as the prompt states them: the user's own, so they win."""
    return (
        "Format rules. They are the user's own and count as the user's ask: where they differ "
        "from the default guidance (an emoji, a hashtag, a list), follow them:\n"
        "\"\"\"\n" + rules.strip() + "\n\"\"\""
    )


def format_blocks(req: AssistantEditRequest, rules: Optional[str]) -> list[str]:
    """The user's format rules, then a quick action's block, which bounds them; the
    rules alone for Cut's format tail (``format_rules`` on the request); none for any
    other edit."""
    blocks: list[str] = []
    if (req.quick_action or req.format_rules) and rules:
        blocks.append(rules_block(rules))
    if req.quick_action:
        blocks.append(_ACTION_BLOCKS[req.quick_action])
    return blocks


def wants_rules(req: AssistantEditRequest) -> bool:
    """Whether the edit reads the user's format rules (a structured field)."""
    return bool(req.quick_action or req.format_rules)


@dataclass(frozen=True)
class UserFormat:
    """The rules a format runs on, and the user's skill they are from (``turn_skills.skill_entry``;
    None: the built-in rules)."""

    rules: str
    skill: Optional[dict] = None


def formatter_rows(db: Any, user: Any) -> list:
    """The user's enabled Fix & Format skill as rows (the default on :data:`POST_FORMAT_SLUG`): one or none.
    Another skill, one of the user's own on that slug (``is_default`` false) or one turned off is none."""
    from app.models.skill import Skill

    return (
        db.query(Skill)
        .filter(
            Skill.user_id == getattr(user, "id", user),
            Skill.slug == POST_FORMAT_SLUG,
            Skill.is_default.is_(True),
            Skill.enabled.is_(True),
        )
        .all()
    )


def user_format(db: Any, user: Any, chosen: Optional[list[str]] = None) -> UserFormat:
    """What the user's texts are formatted by: their own Fix & Format skill's instructions
    (:func:`formatter_rows`), its ``@slug`` elements put in as they are now; turned off,:
    data:`FIX_ONLY_INSTRUCTIONS`; no such row at all (a user never seeded), the built-in
    :data:`POST_FORMAT_INSTRUCTIONS`.

    ``chosen``: None — the format was called (a Format button, MCP, the API). A list — a chat turn formats on
    the user's words alone, these the skill ids they called on it: with "Use automatically" off and the skill
    not among them, the fixes alone."""
    from app.agents.shared.turn_skills import skill_entry
    from app.models.skill import Skill
    from app.services.element_text import expand_entries

    row = next(iter(formatter_rows(db, user)), None)
    if row is None:
        off = db.query(Skill.id).filter(Skill.user_id == getattr(user, "id", user), Skill.slug == POST_FORMAT_SLUG,
                                        Skill.is_default.is_(True), Skill.enabled.is_(False)).first()
        return UserFormat(FIX_ONLY_INSTRUCTIONS if off is not None else POST_FORMAT_INSTRUCTIONS)
    if chosen is not None and not row.auto_apply and str(row.id) not in chosen:
        return UserFormat(FIX_ONLY_INSTRUCTIONS)
    if not (row.instructions or "").strip():
        return UserFormat(POST_FORMAT_INSTRUCTIONS)
    entry = expand_entries(db, getattr(user, "id", user), [skill_entry(row, auto=True)])[0]
    return UserFormat(entry["instructions"], entry)


def format_rules(db: Any, user: Any) -> str:
    """:func:`user_format`'s rules alone."""
    return user_format(db, user).rules


def cut_block(post_text: str, limit: int) -> str:
    """The cut's length guidance: the cap, and three loosely sized versions."""
    return (
        f"Length: the post is {len(post_text)} characters now; the result must fit in "
        f"{limit} characters. Write 3 complete versions of the result, longest first, each "
        "a finished post that follows the instruction and its formatting: the first a bit "
        f"shorter than {limit} characters, the second clearly shorter, the third about two "
        "thirds of the first. Drop whole phrases and the least essential sentences; never "
        "stop mid-sentence. Estimate roughly and write straight away: do not count "
        "characters or words. Put the versions in `candidates`; in `reply`, say in one "
        "short sentence what you cut, without mentioning the versions."
    )


def parse_cut(result: object, limit: int) -> tuple[str, Optional[str], bool]:
    """``(reply, picked text, schema_miss)``: the longest version within ``limit``,
    else the shortest one."""
    if not isinstance(result, dict):
        return parse_result(result)[0], None, True  # logs the schema miss
    reply = parse_result({"reply": result.get("reply"), "new_post_text": None})[0]
    candidates = result.get("candidates")
    miss = not isinstance(candidates, list) or not isinstance(result.get("reply"), str)
    texts = [c for c in candidates if isinstance(c, str) and c.strip()] if isinstance(candidates, list) else []
    if not texts:
        return reply, None, miss
    fitting = [t for t in texts if len(t) <= limit]
    return reply, max(fitting, key=len) if fitting else min(texts, key=len), miss


def channels_block(channels: list[AssistantChannel]) -> str:
    """Where the post is published and what each channel takes: the composer's
    ticked channels, so a rewrite never runs past the strictest one unasked."""
    named = ", ".join(
        f"{c.label} ({c.char_limit} characters)" if c.char_limit else c.label for c in channels
    )
    return (
        f"The post is published to: {named}. Unless the user asks otherwise, keep the post "
        "within the smallest of these limits."
    )


def build_prompt(
    req: AssistantEditRequest,
    account_bio: Optional[str] = None,
    *,
    post_block: Optional[str] = None,
    extra_blocks: list[str] | tuple[str, ...] = (),
) -> str:
    """The prompt's blocks; a parts request passes its own post block and its action,
    rules and style blocks (``assistant_parts``), which sit just before the instruction."""
    parts: list[str] = []
    if account_bio:
        parts.append(
            "The post is authored by this account. Use the bio only as context for the "
            "author's voice and audience; do not paste it into the post:\n"
            "\"\"\"\n" + account_bio + "\n\"\"\""
        )
    parts.append(post_block or "Current post text:\n\"\"\"\n" + (req.post_text or "") + "\n\"\"\"")
    if req.selected_text:
        parts.append(
            "The user selected this part of the post. Apply the change only to it:\n"
            "\"\"\"\n" + req.selected_text + "\n\"\"\""
        )
    if req.history:
        convo = "\n".join(f"{m.role}: {m.content}" for m in req.history)
        parts.append("Earlier in this conversation:\n" + convo)
    if req.target_char_limit and post_block is None:
        parts.append(cut_block(req.post_text or "", req.target_char_limit))
    if req.channels:
        parts.append(channels_block(req.channels))
    if post_block is not None or not req.target_char_limit:
        # A "Cut to N" reply is never shown: each caller says the cut's real length itself.
        parts.append(assistant_reply.reply_language_block(req))
    parts.extend(extra_blocks)
    parts.append("User instruction: " + req.instruction)
    return "\n\n".join(parts)


def parse_result(result: object) -> tuple[str, Optional[str]]:
    """Normalize the LLM payload into ``(reply, new_post_text)``."""
    # Gemini can occasionally ignore the schema and hand back a bare string.
    if not isinstance(result, dict):
        # The edit is silently dropped but the credit is still settled as
        # "success", so nothing else marks this — only the hard schema miss is
        # logged; a legitimate `new_post_text: null` is a normal answer.
        logger.error(
            "Post assistant returned a non-dict payload (type=%s) — schema ignored",
            type(result).__name__,
            extra={"failure_kind": "post_assistant_schema_miss"},
        )
        return str(result).strip(), None
    # The keys can be present with non-string values (another schema miss). Both
    # fields degrade instead of raising: a non-string `reply` would blow up on
    # `.strip()`, and a non-string `new_post_text` would either break the
    # "Cut to N" loop or fail AssistantEditResponse validation — a 500 on a route
    # the user hit from inside an open modal, where "no change" is the right answer.
    raw_reply = result.get("reply")
    reply = (raw_reply.strip() if isinstance(raw_reply, str) else "") or "Done."
    new_post_text = result.get("new_post_text")
    if not isinstance(new_post_text, str) or not new_post_text.strip():
        new_post_text = None
    return reply, new_post_text


def drop_no_op(new_post_text: Optional[str], post_text: Optional[str]) -> Optional[str]:
    """``None`` when the model's text is the current post (outer whitespace aside):
    a returned-but-identical post is no edit, so the outcome is ``unchanged`` and no
    client records a no-op change."""
    if new_post_text is not None and new_post_text.strip() == (post_text or "").strip():
        return None
    return new_post_text


async def complete(
    prompt: str,
    *,
    system: str,
    schema: dict,
    user_id: Any = None,
    props: Optional[dict[str, Any]] = None,
    timers: Optional[dict[str, float]] = None,
    thinking: bool = True,
) -> object:
    """The one model call: Haiku at the ``post_assistant`` purpose's effort (low), the
    OpenRouter fallback the client already has. ``max_tokens`` must comfortably hold the
    FULL post returned: too low truncates the JSON and the edit silently fails.
    ``thinking`` False for a format (a quick action, :func:`format_texts`): mechanical
    work that thinking only slows."""
    with llm_attribution(user_id=user_id, props=props, timers=timers):
        return await get_llm_client().complete(
            prompt,
            system=system,
            schema=schema,
            max_tokens=8192,
            temperature=0.3,
            purpose="post_assistant",
            model=MODEL,
            thinking=thinking,
        )


@dataclass(frozen=True)
class FormattedText:
    """One text's outcome: ``new_text`` None when unchanged (or kept for its limit)."""

    new_text: Optional[str] = None
    #: Formatted, it ran past ``char_limit``: the original stays.
    over_limit: bool = False


@dataclass(frozen=True)
class FormatResult:
    texts: list[FormattedText]
    #: Always "": the lean answer carries no reply (each caller writes its own line).
    reply: str
    #: Any answer broke the schema (logged by :func:`parse_result`).
    schema_miss: bool = False

    @property
    def changed(self) -> bool:
        return any(t.new_text is not None for t in self.texts)

    @property
    def over_limit(self) -> list[int]:
        """The 0-based indexes of the texts kept for their limit."""
        return [i for i, t in enumerate(self.texts) if t.over_limit]


async def _gather_or_cancel(calls: list) -> list:
    """Every call's answer; the first failure cancels the rest and is raised."""
    tasks = [asyncio.ensure_future(c) for c in calls]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        raise


async def format_texts(
    texts: list[str],
    rules: str,
    *,
    action: Literal["format", "grammar", "fix-format"] = "fix-format",
    char_limit: Optional[int] = None,
    platform: Optional[str] = None,
    reply_language: Optional[str] = None,
    user_id: Any = None,
    props: Optional[dict[str, Any]] = None,
) -> FormatResult:
    """Format every text of one post in parallel, one Haiku call per non-blank text.

    ``rules``: :func:`format_rules`. ``char_limit`` / ``platform``: the network's cap
    and how it counts (``post_length``). The answer is the text alone (:data:`FORMAT_SCHEMA`),
    with thinking off; ``reply_language`` is accepted for callers and unused (no reply).
    ``props``: the caller's extra ``llm_call`` properties.
    """
    if action not in _ACTION_BLOCKS:
        raise ValueError(f"unknown format action {action!r}")

    async def one(text: str) -> tuple[FormattedText, bool]:
        if not text.strip():
            return FormattedText(), False
        req = AssistantEditRequest(post_text=text, instruction=QUICK_INSTRUCTIONS[action],
                                   quick_action=action, target_char_limit=char_limit or None)
        result = await _one_call(req, rules, user_id, props)
        new_text = result.get("new_post_text") if isinstance(result, dict) else None
        miss = not isinstance(result, dict) or (
            new_text is not None and not isinstance(new_text, str))
        if miss:
            logger.error(
                "Post format answer broke its schema (type=%s)", type(result).__name__,
                extra={"failure_kind": "post_assistant_schema_miss"},
            )
        new_text = new_text if isinstance(new_text, str) and new_text.strip() else None
        new_text = drop_no_op(new_text, text)
        if new_text is not None and char_limit and post_length(platform, new_text) > char_limit:
            return FormattedText(over_limit=True), miss
        return FormattedText(new_text=new_text), miss

    outcomes = await _gather_or_cancel([one(t) for t in texts])
    return FormatResult(
        texts=[t for (t, _m) in outcomes], reply="",
        schema_miss=any(m for (_t, m) in outcomes),
    )


def format_prompt(req: AssistantEditRequest, rules: str) -> str:
    """The lean format prompt: the post, the rules, the action, its instruction."""
    limit = []
    if req.target_char_limit:  # the network's cap: a blank line that would pass it is one newline
        limit = [f"Keep the post within {req.target_char_limit} characters, a newline counting as one: "
                 "where blank lines between paragraphs would pass it, use single line breaks."]
    return "\n\n".join([
        "Current post text:\n\"\"\"\n" + (req.post_text or "") + "\n\"\"\"",
        *format_blocks(req, rules),
        *limit,
        "User instruction: " + req.instruction,
    ])


async def _one_call(
    req: AssistantEditRequest, rules: str, user_id: Any, props: Optional[dict[str, Any]] = None,
) -> object:
    """One text's model call (``req``: its text and quick action)."""
    from app.config import settings

    if settings.assistant_stub_model:  # a local stack only; production never sets it
        return {"new_post_text": f"{(req.post_text or '').strip()} (edited)"}
    return await complete(
        format_prompt(req, rules), system=FORMAT_SYSTEM_PROMPT, schema=FORMAT_SCHEMA,
        user_id=user_id, props=props, thinking=False,
    )
