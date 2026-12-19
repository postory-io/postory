"""The "Fix & Format" skill's fast path.

When the user chose their default Fix & Format skill for this turn — a chip or a typed
``/fix-format``, resolved into ``TURN_SKILLS_KEY`` (``services/sessions/turn_skills``); never a
router's or a ``use_skill`` pick — ``posts_entry`` (the old graph) and ``agent_entry``
(agent v2) first make ONE fast call (``post_format.complete``, Haiku) that reads the message and
returns a verdict with the formatted text (:data:`VERDICT_SCHEMA`):

- ``message_text`` — the message is the text to format: a new post on the board with the model's
  formatted text, placed as a created post is placed (``format_turn.format_text_post``, no second
  model call: its text is handed over as already formatted);
- ``board_post`` — "format post 2": those board posts formatted in place
  (``edit_adapters.run_format`` → ``format_post.format_board_post``: every text, thread part and
  account version, a saved draft written against the version read before the model call);
- ``other`` ("write a post about X", a question) — the turn goes on to the agent as today, the skill
  its guidance; the fast call is absorbed in the turn's price.

The skill is a structured fact (its id among the turn's chosen skills, a default on one of
``post_format.POST_FORMAT_SLUG``); what the user meant is read by the model, never matched in code.

Billing (``format_turn``'s turn bill): a fast-path turn books one post-assistant reservation —
``success`` when a text changed, ``free`` when none did, ``failed`` on a model error or a Stop; its
``AgentRequest`` is ``noop``. One timing line a handled turn: ``[GRAPH:skill-format] … verdict_ms=…
received_to_board_ms=…`` (the send's ``started_at`` to the board written).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid as uuid_mod
from typing import Any, Callable, Optional

from google.adk.events import Event

from app.agents.generation_turn import generation_id
from app.agents.shared.constants import TURN_RECORD_KEY
from app.agents.shared.post_guidelines import EDITOR_EM_DASH_RULE
from app.agents.shared.turn_skills import TEXT_KINDS, TURN_SKILLS_KEY, record_used

logger = logging.getLogger(__name__)

MESSAGE_TEXT = "message_text"
BOARD_POST = "board_post"
OTHER = "other"
TARGETS = (MESSAGE_TEXT, BOARD_POST, OTHER)

#: A board post's preview the verdict reads (its number and opening words are enough to name it).
_PREVIEW_CHARS = 200

VERDICT_SCHEMA = {
    "type": "object",
    "properties": {
        "target": {"type": "string", "enum": list(TARGETS)},
        "post_refs": {"type": "array", "items": {"type": "integer"}},
        # The ask around the user's text, copied as typed: code cuts it off the message, so the text the
        # formatted one is held against is the user's own (a text that only lost its ask is unchanged, free).
        "ask": {"type": ["string", "null"]},
        "new_text": {"type": ["string", "null"]},
    },
    # No reply field: each outcome's line is code's (the create's, ``format_post.reply_line``), and a
    # reply only slows the call (post_format's lean answer, perf).
    "required": ["target", "post_refs", "ask", "new_text"],
    "additionalProperties": False,
}

SYSTEM = (
    "You are the fast formatter of a social-media post app. The user sent a chat message with "
    "their \"Fix & Format\" skill chosen. Decide what the message asks for and set `target`:\n"
    f"- \"{MESSAGE_TEXT}\": the message is (or holds) the user's own text to fix and format — a post "
    "draft they pasted or typed, maybe with a short ask around it (\"format this:\"). Put that whole "
    "text in `new_text`, without the ask around it, fixed and formatted by the action and format rules "
    "below: go through the rules one by one, the line-break and paragraph rules too. Keep the author's "
    "voice, language and meaning; never write new content. Copy the ask around the text, character for "
    "character as typed, into `ask` (\"Format this:\"); null when the message is the text alone.\n"
    f"- \"{BOARD_POST}\": the message asks to format or fix the spelling of posts already on the board "
    "(\"format post 2\", \"fix the typos in it\" — \"it\" or no post named means the selected post, "
    "else the only one). Put their board numbers in `post_refs`; `new_text` null.\n"
    f"- \"{OTHER}\": anything else — write a new post about a topic, rewrite, shorten or translate, a "
    "question, a schedule, a saved skill or setting changed or deleted, a mix of a format with any other change. `new_text` null.\n"
    "`post_refs` is [] unless the target is a board post; `ask` is null unless the target is the message's "
    "text. Return the text only: no quotes, code fences "
    "or markdown. " + EDITOR_EM_DASH_RULE
)


# ── Is this turn the skill's? ────────────────────────────────────────────────


def candidate_id(state: Any) -> Optional[str]:
    """The id of the one text skill this turn applies when the user chose it themselves (a chip, a typed
    ``/slug``: a ``TURN_SKILLS_KEY`` entry), else None. A turn with another text skill beside it is the
    agent's, so every skill applies."""
    entries = state.get(TURN_SKILLS_KEY)
    text = [e for e in entries if isinstance(e, dict) and e.get("id") and e.get("kind") in TEXT_KINDS] \
        if isinstance(entries, list) else []
    if len({str(e["id"]) for e in text}) != 1:
        return None
    return str(text[0]["id"])


def _skill_rules(user_id: str, ids: list[str]) -> Optional[str]:
    """The format rules when one of ``ids`` is the user's enabled default Fix & Format skill
    (``post_format.POST_FORMAT_SLUG`` and ``is_default``), else None (one query, then ``format_rules``)."""
    from app.database import SessionLocal
    from app.models.skill import Skill
    from app.models.user import User
    from app.services.post_format import POST_FORMAT_SLUG, format_rules

    try:
        uid = uuid_mod.UUID(str(user_id))
        wanted = [uuid_mod.UUID(i) for i in ids]
    except ValueError:
        return None
    db = SessionLocal()
    try:
        found = (
            db.query(Skill.id)
            .filter(Skill.user_id == uid, Skill.id.in_(wanted), Skill.slug == POST_FORMAT_SLUG,
                    Skill.is_default.is_(True), Skill.enabled.is_(True))
            .first()
        )
        if found is None:
            return None
        user = db.get(User, uid)
        return format_rules(db, user) if user is not None else None
    finally:
        db.close()


def _has_photos(state: Any) -> bool:
    """This turn sent photos, or its words name a Elements one: the agent puts them on a post (or
    not), so the turn is its own."""
    from app.services.chat_attachments.registry import BY_MESSAGE, turn_photos

    photos = turn_photos(state)
    return bool(photos.sent) or any(p.get("by") == BY_MESSAGE for p in photos.elements)


def _own_request(state: Any) -> bool:
    """A ``generate_post`` request whose fields or sources shape the post: the agent's to bind."""
    from app.agents.generation_turn import fields, sources

    return bool(sources(state) or set(fields(state)) - {"skills", "connection_ids"})


def chosen(state: Any, user_id: str) -> bool:
    """This turn takes the fast path (the skill chosen, no photos): its structured facts alone, for the
    send's credit gate (``sessions.chat``). Blocking."""
    skill_id = candidate_id(state)
    return bool(skill_id and not _has_photos(state) and not _own_request(state)
                and _skill_rules(user_id, [skill_id]) is not None)


# ── The verdict ──────────────────────────────────────────────────────────────


def board_block(state: Any) -> str:
    """The board as the verdict reads it: each post's number, the selected mark, its opening words."""
    from app.agents.graph.pipeline.turn_headline import merged_board

    board = merged_board(state)
    if not board:
        return "The board has no posts."
    from app.agents.shared.selection import stored_ids

    selected = set(stored_ids(state))  # every ticked post
    lines = []
    for n, post in enumerate(board, 1):
        text = " ".join(str(post.get("post") or "").split())
        text = text[:_PREVIEW_CHARS] + ("…" if len(text) > _PREVIEW_CHARS else "")
        mark = " (selected)" if str(post.get("id")) in selected else ""
        lines.append(f"Post {n}{mark}: {text}")
    return "The board's posts:\n" + "\n".join(lines)


def build_prompt(message: str, board: str, rules: str) -> str:
    from app.schemas.assistant import AssistantEditRequest
    from app.services.post_format import QUICK_INSTRUCTIONS, format_blocks

    # The rules and the fix-format action block, as every format states them (format_blocks reads no text).
    req = AssistantEditRequest(instruction=QUICK_INSTRUCTIONS["fix-format"], quick_action="fix-format")
    blocks = format_blocks(req, rules)
    return "\n\n".join([
        board, *blocks,
        "The user's message (the action above applies to the text in it when the target is "
        f"{MESSAGE_TEXT}):\n\"\"\"\n" + message + "\n\"\"\"",
    ])


def parse_verdict(result: object) -> tuple[str, list[int], Optional[str], Optional[str]]:
    """``(target, post_refs, new_text, ask)``; a schema miss reads as :data:`OTHER` (the agent's turn)."""
    if not isinstance(result, dict) or result.get("target") not in TARGETS:
        logger.warning("[GRAPH:skill-format] verdict missed the schema (%s)", type(result).__name__)
        return OTHER, [], None, None
    refs = result.get("post_refs")
    refs = [int(r) for r in refs if isinstance(r, int) and not isinstance(r, bool)] if isinstance(refs, list) else []
    text = result.get("new_text")
    text = text.strip() if isinstance(text, str) and text.strip() else None
    ask = result.get("ask")
    ask = ask.strip() if isinstance(ask, str) and ask.strip() else None
    return result["target"], list(dict.fromkeys(refs)), text, ask


def own_text(message: str, ask: Optional[str]) -> str:
    """The user's own text: ``message`` without the ask the model copied out of it, cut by position only
    where the message starts or ends with it exactly; else the whole message (the span is the
    model's, code only slices)."""
    text = message.strip()
    if ask and text != ask:
        if text.startswith(ask):
            return text[len(ask):].strip() or text
        if text.endswith(ask):
            return text[:-len(ask)].strip() or text
    return text


async def verdict(message: str, board: str, rules: str,
                  user_id: str) -> tuple[str, list[int], Optional[str], Optional[str]]:
    from app.config import settings
    from app.services.post_format import complete

    if settings.assistant_stub_model:  # a local stack only; production never sets it
        return MESSAGE_TEXT, [], message.strip(), None
    result = await complete(build_prompt(message, board, rules), system=SYSTEM, schema=VERDICT_SCHEMA,
                            user_id=user_id or None, props={"feature": "skill_format"}, thinking=False)
    return parse_verdict(result)


# ── The turn ─────────────────────────────────────────────────────────────────


def _received_ms(state: Any) -> Optional[int]:
    record = state.get(TURN_RECORD_KEY)
    started = record.get("started_at") if isinstance(record, dict) else None
    return int((time.time() - float(started)) * 1000) if isinstance(started, (int, float)) else None


def _board_ids(state: Any, refs: list[int]) -> list[str]:
    from app.agents.graph.pipeline.turn_headline import merged_board

    board = merged_board(state)
    return [str(board[n - 1].get("id")) for n in refs if 1 <= n <= len(board) and board[n - 1].get("id")]


async def run(ctx: Any, out: dict, wrap: Callable[[Event], Event] = lambda e: e):
    """The fast path, an async generator of the turn's chips and its reply; ``out["handled"]`` True when
    it was the whole turn (the entry node then ends it), else the turn goes on as today."""
    from app.agents.graph import format_turn
    from app.agents.graph.agent_v2.apply_tool import turn_id
    from app.agents.graph.agent_v2.edit_adapters import run_format
    from app.agents.graph.agent_v2.adapters import ActionResult
    from app.agents.graph.format_post import reply_line
    from app.agents.graph.pipeline.usage_state import mark_noop

    state = ctx.state
    out["handled"] = False
    skill_id = candidate_id(state)
    user_id = str(state.get("_user_id") or "")
    message = str(state.get("_turn_message") or "")
    if not skill_id or not user_id or not message.strip() or _has_photos(state) or _own_request(state):
        return
    rules = await asyncio.to_thread(_skill_rules, user_id, [skill_id])
    if rules is None:
        return
    started = time.monotonic()
    try:
        target, refs, new_text, ask = await verdict(message, board_block(state), rules, user_id)
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("[GRAPH:skill-format] the verdict call failed; the agent takes the turn")
        return
    verdict_ms = int((time.monotonic() - started) * 1000)
    post_ids = _board_ids(state, refs) if target == BOARD_POST else []
    if target == BOARD_POST and generation_id(state) is not None:
        target = OTHER  # which posts a generation may change is checked with the agent's batch (generation_rules)
    if (target == MESSAGE_TEXT and new_text is None) or (target == BOARD_POST and not post_ids):
        target = OTHER  # nothing to format by code: the agent reads the turn
    logger.info("[GRAPH:skill-format] verdict target=%s refs=%s verdict_ms=%d", target, refs, verdict_ms)
    if target == OTHER:
        return

    out["handled"] = True
    turn = turn_id(state, getattr(ctx, "invocation_id", None))
    refused = await format_turn.open_bill(state, turn)
    if refused:
        mark_noop(state)
        yield Event(message=refused)
        return
    record_used(state, TEXT_KINDS)  # the skill, bound to this reply (skills_used)
    state[format_turn.BATCH_KEY] = True  # this path bills the turn: the create's dispatch books none
    result: Optional[ActionResult] = None
    try:
        if target == MESSAGE_TEXT:
            # Held against the user's own text, the ask cut off: one that only lost its ask is unchanged, free.
            async for item in format_turn.format_text_post(ctx, own_text(message, ask), formatted=new_text):
                if isinstance(item, ActionResult):
                    result = item
                else:
                    yield wrap(item)
        else:
            state["_turn_intent"] = "EDIT"
            result = await run_format(state, post_ids)
    except Exception:
        # A failure past the model's own (those the format paths answer themselves): said, the credit
        # released unless a text already changed.
        logger.exception("[GRAPH:skill-format] the %s format failed", target)
        format_turn.note(state, [], [], failed=True)
        result = None
    except BaseException:
        format_turn.close_bill_now(state)  # a Stop: the credit released, sync (an awaited hop may never run)
        raise
    finally:
        state[format_turn.BATCH_KEY] = None
    await format_turn.close_bill(state)
    logger.info("[GRAPH:skill-format] target=%s posts=%s ok=%s verdict_ms=%d received_to_board_ms=%s",
                target, (result.post_ids if result else None) or post_ids, bool(result and result.ok),
                verdict_ms, _received_ms(state))
    text = (result.text if result else "") or reply_line("failed", None)
    yield Event(message=text)


__all__ = ["BOARD_POST", "MESSAGE_TEXT", "OTHER", "VERDICT_SCHEMA", "candidate_id", "chosen", "own_text", "parse_verdict", "run"]
