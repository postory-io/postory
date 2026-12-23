"""Thread mode and the one-tap copilot actions of the post assistant.

The composer's assistant edits a single post, or — with ``parts`` or an
``action`` — the active copy as ordered parts: Improve, Shorten, Make a thread,
Adapt for this network. The action is its button's structured intent, never a
word read from the instruction. Adapt writes for the selected account:
its network's rules come from the registry (``services/networks``) and its style
from its bio and its voice profile (``voice_profile``); Improve and a
typed instruction read the writing profile too (:func:`wants_profile`). Every returned part is measured the way its
network counts (``post_length``): a thread's over-long part is split where it
breaks (``part_split``), and a part still over the cap is named back to the
client — except an Adapt's one post, which is trimmed to the network's cap
(:func:`trim_to_cap`) and whose reply names the cut.

An action's reply is code's, not the model's (``assistant_action_reply``): it names the
real difference between the copy sent and the copy returned — the words changed,
added or removed, the parts and the length — or says nothing needed changing. The
model's own reply claimed "tighter wording" over an added filler line and a
"punchier sentence" over a changed colon. An Adapt of a copy that already fits the
network comes back no longer than it was (:func:`guard_adapt`). An Improve or Adapt
of a copy within its cap never comes back past it (:func:`keep_within_cap`: one retry
with the limit stated, else the copy stays) — Improve made a 277-character X post 283.

``stub_result`` is the local stack's canned answer (``settings.assistant_stub_model``).
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from sqlalchemy.orm import Session

from app.models.social_connection import SocialConnection
from app.schemas.assistant import AssistantEditRequest
from app.services.account_settings import get_resolved_bio
from app.services.assistant_part_scope import scope_block

logger = logging.getLogger(__name__)

# What the parts log keeps between parts (the edit log holds one text column).
LOG_PART_JOIN = "\n\n---\n\n"

PARTS_SYSTEM = (
    "The post can be a thread: you get it as numbered parts and return the full updated "
    "post in `parts`, one string per part, in order, with every part the user did not ask "
    "to change kept as it is. Do not number the parts unless the post already does. When "
    "the user only asks a question or no edit is needed, return an empty `parts` list."
)

NEEDS_CHAT = {
    "type": "boolean",
    "description": "The user asked for something beyond editing this post's words, so it goes on in the chat.",
}

PARTS_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "parts": {"type": "array", "items": {"type": "string"}},
        "needs_chat": NEEDS_CHAT,
    },
    "required": ["reply", "parts", "needs_chat"],
    "additionalProperties": False,
}

_ACTION_BLOCKS = {
    "improve": (
        "Action: Improve. Make the post clearer and more engaging: a sharper opening line, "
        "tighter wording, better flow. Keep the author's meaning, facts, language and style, "
        "and keep the number of parts. Add no new claims, sentences, slogans or sign-offs, and "
        "keep each word's capitalization as written."
    ),
    "shorten": (
        "Action: Shorten. Make every part shorter: drop the least essential words and "
        "sentences, never stop mid-sentence. Keep the meaning, language and the number of parts."
    ),
    "thread": (
        "Action: Make a thread. Turn the post into a thread of several parts, each a complete "
        "thought that reads well on its own. Keep the author's words and every point; add no new content, numbering, "
        "hashtags or emojis. Split only between whole sentences, and only where each part "
        "says something on its own: never split a sentence, never leave a part of a word or "
        "two. A post that is a single sentence or too short to make two such parts stays "
        "one post: return an empty `parts` list."
    ),
    "adapt": (
        "Action: Adapt for {label}. Rewrite the post for {label} and this account: follow the "
        "network's rules below and match the account's style from its bio and recent posts. "
        "Keep the meaning, the facts and the language. A post that already fits the rules stays "
        "as it is or only gets tighter: return an empty `parts` list when nothing needs changing. "
        "Never add sentences, slogans, sign-offs, calls to action or anything else the post does "
        "not already say. Keep each word's capitalization as written (the word after a #tag or "
        "@mention too) unless the network's rules call for a change."
    ),
}

_COUNTING = {
    "x_weighted": " as X counts them (a link counts as 23; most emoji and CJK characters as 2)",
    "graphemes": " (each visible character, an emoji too, counts as 1)",
    "mastodon": " as Mastodon counts them (a link counts as 23; an emoji as 1; @user@server as @user)",
}


@dataclass(frozen=True)
class AccountContext:
    """What the selected account brings to an edit; empty without one (or a foreign id)."""

    bio: str | None = None
    platform: str | None = None
    label: str | None = None
    limit: int | None = None
    counting: str | None = None
    max_links: int | None = None
    can_thread: bool = True
    #: The account's writing profile (:func:`wants_profile`), "" when matching is off.
    voice: str = ""
    #: The creator's writer instructions for the account (the global ones and its own),
    #: read with the profile (:func:`wants_profile`).
    instructions: str = ""


def read_account_context(
    db: Session, user_id: uuid.UUID, connection_id: uuid.UUID, *, with_samples: bool,
) -> AccountContext:
    """The caller's own connection's bio, network rules and (``with_samples``:
    :func:`wants_profile`) writing profile, then end the read: only plain context reaches the model, and a slow completion
    holds no database transaction."""
    from app.services.networks.base import UnsupportedPlatform
    from app.services.networks.registry import get_provider

    try:
        connection = (
            db.query(SocialConnection)
            .filter(SocialConnection.id == connection_id, SocialConnection.user_id == user_id)
            .first()
        )
        if connection is None:
            return AccountContext()
        bio = get_resolved_bio(connection)
        try:
            provider = get_provider(connection.platform)
        except UnsupportedPlatform:
            return AccountContext(bio=bio)
        voice = instructions = ""
        if with_samples:
            from app.agents.shared.fence import fence
            from app.mcp.voice_ops import _writer_instructions
            from app.models.user import User
            from app.services.voice_profile import usable_voice_text

            voice = fence("writing-profile", usable_voice_text(db, connection))
            instructions = _writer_instructions(connection, db.get(User, user_id)) or ""
        return AccountContext(
            bio=bio,
            platform=provider.platform,
            label=provider.label,
            limit=provider.text.advise_limit(connection),
            counting=provider.text.counting,
            max_links=provider.text.max_links,
            can_thread=provider.capabilities.thread != "unsupported",
            voice=voice,
            instructions=instructions,
        )
    finally:
        db.rollback()


#: The actions that write new wording; Shorten and Make a thread keep the author's words.
_PROFILE_ACTIONS = ("improve", "adapt")


def wants_profile(req: AssistantEditRequest) -> bool:
    """Whether the edit writes new wording and so reads the account's writing profile
    (``voice_tools``): Improve, Adapt, or the user's own typed
    instruction — never a one-tap Fix, Translate or Cut to N. Decided by the request's
    fields; a typed fix or translation keeps the words by the block's rule."""
    if req.social_connection_id is None:
        return False
    if req.action is not None:
        return req.action in _PROFILE_ACTIONS
    return req.instruction_typed and not (req.target_char_limit and not is_parts_request(req))


#: Which wins in an assistant edit (the chat's writers: ``PRECEDENCE_LINE``).
_ASSISTANT_PRECEDENCE = (
    "Order when these disagree: the user's instruction > the creator's instructions > the writing "
    "profile > default guidance. The character limit and the language win over all of them. Every "
    "line you write or rewrite follows the creator's instructions, an added line too."
)


def profile_blocks(req: AssistantEditRequest, ctx: AccountContext) -> list[str]:
    """For an edit that writes new wording: the creator's instructions for the account and
    the writing profile's block (Adapt carries its own profile, :func:`parts_extra_blocks`),
    then which wins; none for an edit that keeps the words. An account's "no hashtags" lost
    to a profile with hashtags while only the profile reached it."""
    from app.agents.shared.fence import FENCE_NOTE
    from app.agents.shared.preference_helpers import creator_instructions_block
    from app.agents.tools.voice_tools import rewrite_profile_block

    if not wants_profile(req):
        return []
    blocks = [creator_instructions_block(ctx.instructions)] if ctx.instructions else []
    if req.action != "adapt" and ctx.voice:
        blocks.append(rewrite_profile_block(ctx.voice))
    if blocks or (req.action == "adapt" and ctx.voice):
        blocks.append(f"{_ASSISTANT_PRECEDENCE}\n{FENCE_NOTE}")
    return blocks


def is_parts_request(req: AssistantEditRequest) -> bool:
    return req.parts is not None or req.action is not None


def input_parts(req: AssistantEditRequest) -> list[str]:
    """The parts the edit is about: the picked one alone (``assistant_part_scope``), else all."""
    if req.parts is not None and req.edit_part is not None:
        return [req.parts[req.edit_part - 1]]
    return list(req.parts) if req.parts is not None else [req.post_text or ""]


def part_cap(req: AssistantEditRequest, ctx: AccountContext) -> int | None:
    """Each part's cap: the account's, or the client's (the strictest of a multi-account
    Original, or Cut's N), whichever is lower."""
    caps = [c for c in (ctx.limit, req.target_char_limit) if c]
    return min(caps) if caps else None


def parts_post_block(req: AssistantEditRequest) -> str:
    if req.edit_part is not None:
        return scope_block(req)
    parts = input_parts(req)
    body = "\n".join(f'<part n="{i}">\n{text}\n</part>' for i, text in enumerate(parts, 1))
    return f"Current post ({len(parts)} part{'s' if len(parts) != 1 else ''}):\n{body}"


def parts_extra_blocks(req: AssistantEditRequest, ctx: AccountContext) -> list[str]:
    """The action, the network's rules and the account's style, before the instruction."""
    blocks: list[str] = []
    if req.action:
        label = ctx.label or "this network"
        blocks.append(_ACTION_BLOCKS[req.action].format(label=label))
    cap = part_cap(req, ctx)
    rules: list[str] = []
    if req.action == "adapt" and ctx.label:
        rules.append(f"Network: {ctx.label}.")
    if cap:
        rules.append(f"Every part must fit in {cap} characters{_COUNTING.get(ctx.counting or '', '')}.")
    if req.action == "adapt" and ctx.max_links is not None:
        rules.append(f"At most {ctx.max_links} links in a part.")
    if req.action in {"adapt", "thread"} and not ctx.can_thread:
        rules.append("This network does not publish threads: return exactly one part.")
    if rules:
        blocks.append(" ".join(rules))
    if req.action == "adapt" and ctx.voice:
        blocks.append(
            "This account's writing style. Follow it, never copy the example posts' content:\n"
            + ctx.voice
        )
    return blocks + profile_blocks(req, ctx)


def parse_parts(result: object) -> tuple[str, list[str] | None, bool]:
    """``(reply, parts, schema_miss)``: the non-blank parts the model returned, None
    when it returned none (no edit) or broke the schema."""
    if not isinstance(result, dict):
        return str(result).strip() or "Done.", None, True
    raw_reply = result.get("reply")
    reply = (raw_reply.strip() if isinstance(raw_reply, str) else "") or "Done."
    raw = result.get("parts")
    miss = not isinstance(raw_reply, str) or not isinstance(raw, list)
    parts = [p.strip() for p in raw if isinstance(p, str) and p.strip()] if isinstance(raw, list) else []
    return reply, parts or None, miss


def drop_no_op_parts(new_parts: list[str] | None, before: list[str]) -> list[str] | None:
    """None when the model handed back the copy as it was (outer whitespace aside)."""
    if new_parts is not None and new_parts == [p.strip() for p in before]:
        return None
    return new_parts


def fit_parts(
    parts: list[str], cap: int | None, platform: str | None, *, thread: bool,
) -> tuple[list[str], list[int], list[int]]:
    """``parts`` measured against ``cap``: a thread's over-long part split where it
    breaks (never past the thread maximum), then the 1-based parts still over, and how
    many parts each one given became."""
    pieces = [1] * len(parts)
    if cap is None:
        return parts, [], pieces
    from app.services.post_length import post_length
    from app.services.sessions.part_split import split_part, split_to_fit

    if thread and (fitted := split_to_fit(parts, cap, platform)):
        pieces = [len(split_part(part, cap, platform)) for part in parts]
        parts = fitted
    return parts, [i for i, text in enumerate(parts, 1) if post_length(platform, text) > cap], pieces


def trim_to_cap(parts: list[str], cap: int, platform: str | None) -> list[str]:
    """Each part over ``cap`` cut to its first piece within it, at the most natural
    break (a blank line, a line, a sentence, a word; a hard cut only inside one longer
    word: ``split_part``), measured as ``platform`` counts."""
    from app.services.post_length import post_length
    from app.services.sessions.part_split import split_part

    return [
        text if post_length(platform, text) <= cap else (split_part(text, cap, platform) or [text])[0]
        for text in parts
    ]


def _lengths(parts: list[str], platform: str | None) -> list[int]:
    from app.services.post_length import post_length

    return [post_length(platform, text) for text in parts]


def too_short_to_split(before: list[str]) -> bool:
    """One part under :data:`THREAD_MIN_SPLIT_CHARS`: no two parts worth posting."""
    return len(before) == 1 and len(before[0].strip()) < THREAD_MIN_SPLIT_CHARS


#: The fewest words a part a thread split makes may hold (whitespace-separated).
THREAD_MIN_PART_WORDS = 2

_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")


def thread_needs_no_model(req: AssistantEditRequest) -> bool:
    """A Make a thread the server answers itself, with no model call (and no charge):
    one written part too short to split (:func:`too_short_to_split`) that is a single
    sentence or holds too few words for two parts of :data:`THREAD_MIN_PART_WORDS`.
    Its answer is ``assistant_action_reply.action_reply``'s "too short" — the same the model's split
    would come to through :func:`guard_thread`. An empty post (a thread to write
    from the instruction) always goes to the model."""
    before = input_parts(req)
    if req.action != "thread" or not before[0].strip() or not too_short_to_split(before):
        return False
    text = before[0].strip()
    return len(_SENTENCE_BREAK.split(text)) == 1 or len(text.split()) < 2 * THREAD_MIN_PART_WORDS


def guard_thread(
    req: AssistantEditRequest, before: list[str], new_parts: list[str] | None,
) -> list[str] | None:
    """A Make a thread of a short post that leaves a part below the minimum is no edit,
    whatever the model returned ("Test tweet" came back as two one-word
    parts). A long post's short hook part stays."""
    if (
        req.action == "thread" and new_parts is not None and len(new_parts) > len(before)
        and too_short_to_split(before)
        and any(len(part.split()) < THREAD_MIN_PART_WORDS for part in new_parts)
    ):
        return None
    return new_parts


def guard_adapt(
    req: AssistantEditRequest, ctx: AccountContext, before: list[str], new_parts: list[str] | None,
) -> list[str] | None:
    """An Adapt's parts, or None (no edit) when the copy already fit the network and
    the model handed back a longer one: a copy that fits stays as it is or gets
    tighter, never padded (module docstring). Lengths only, as the network counts."""
    if req.action != "adapt" or new_parts is None:
        return new_parts
    cap = part_cap(req, ctx)
    if not cap or (len(before) > 1 and not ctx.can_thread):
        return new_parts
    old = _lengths(before, ctx.platform)
    if any(length > cap for length in old):
        return new_parts
    return None if sum(_lengths(new_parts, ctx.platform)) > sum(old) else new_parts


#: Actions whose copy, within its cap before, must stay within it.
_KEEP_WITHIN = ("improve", "adapt")


def over_cap(
    req: AssistantEditRequest, ctx: AccountContext, before: list[str], new_parts: list[str] | None,
) -> int | None:
    """The longest new part's length when an Improve of a copy that fit its cap
    (:func:`part_cap`), or any Adapt, ran past it, else None. Lengths only, as the
    network counts (X weighted, Bluesky graphemes: ``post_length``)."""
    cap = part_cap(req, ctx)
    if req.action not in _KEEP_WITHIN or new_parts is None or not cap:
        return None
    if req.action != "adapt" and any(length > cap for length in _lengths(before, ctx.platform)):
        return None
    longest = max(_lengths(new_parts, ctx.platform))
    return longest if longest > cap else None


async def keep_within_cap(
    req: AssistantEditRequest, ctx: AccountContext, before: list[str], new_parts: list[str] | None,
    again: Callable[[str], Awaitable[object]],
) -> tuple[list[str] | None, bool]:
    """``(parts, kept)``: ``new_parts``, or — past the cap — one more call (``again``
    with the limit stated) whose parts fit. When that runs over too, a copy that fit
    stays (None, ``kept`` True: ``assistant_action_reply.over_cap_reply`` says why); an Adapt of a copy
    that never fit answers its best version trimmed to the cap (:func:`trim_to_cap`):
    Adapt is how the post comes to fit, so it never answers past the network's limit
    (X came back 284/280, Bluesky 301/300)."""
    from app.services.llm import LLMError

    longest = over_cap(req, ctx, before, new_parts)
    if longest is None:
        return new_parts, False
    cap = part_cap(req, ctx)
    logger.info("[assistant] %s ran to %d past the %d cap: one retry with the limit stated", req.action, longest, cap)
    block = (
        f"Your last version ran to {longest} characters: past the limit. Every part must fit in {cap} "
        f"characters{_COUNTING.get(ctx.counting or '', '')}. Return a version within it, or an empty "
        "`parts` list to keep the post as it is."
    )
    try:
        _reply, retried, _miss = parse_parts(await again(block))
    except LLMError:
        retried = None
    retried = drop_no_op_parts(guard_adapt(req, ctx, before, retried), before)
    if retried is not None and over_cap(req, ctx, before, retried) is None:
        return retried, False
    if req.action == "adapt" and any(length > cap for length in _lengths(before, ctx.platform)):
        logger.info("[assistant] adapt retry still past the %d cap: its best version fitted to it", cap)
        best = retried or new_parts
        # One post is trimmed; a thread's long part is split where it breaks (fit_parts).
        return drop_no_op_parts(trim_to_cap(best, cap, ctx.platform) if len(best) == 1 else best, before), False
    logger.info("[assistant] %s retry still past the %d cap (or empty): the copy stays", req.action, cap)
    return None, True


#: Under this many characters a one-part post has no two parts worth posting:
#: an unchanged Make a thread on it says the post was too short to split. A
#: longer one the model left as it was gets the neutral unchanged reply.
THREAD_MIN_SPLIT_CHARS = 120

def stub_result(req: AssistantEditRequest, ctx: AccountContext) -> dict[str, Any]:
    """A canned model answer in the schema the request asks for (local stack only)."""
    if is_parts_request(req):
        parts = input_parts(req)
        if req.action == "thread":
            # Split between sentences only, like the real prompt asks; one sentence stays one part.
            text = " ".join(parts)
            sentences = [s for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
            parts = sentences if len(sentences) > 1 else parts
        elif req.action == "shorten":
            parts = [p[: max(1, len(p) * 2 // 3)].rstrip() for p in parts]
        else:
            tag = {"adapt": f"for {ctx.label or 'this network'}", "improve": "improved"}.get(
                req.action or "", "edited")
            parts = [f"{p.strip()} ({tag})" for p in parts]
        return {"reply": f"Stub {req.action or 'edit'}.", "parts": parts}
    text = req.post_text or ""
    if req.target_char_limit:
        return {"reply": "Stub cut.", "candidates": [text[: req.target_char_limit]]}
    return {"reply": "Stub edit.", "new_post_text": f"{text.strip()} (edited)"}
