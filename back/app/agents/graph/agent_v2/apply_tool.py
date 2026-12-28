"""``apply_actions`` — chat_agent's one mutation tool.

The agent submits every change of the turn as one typed batch (``actions.py``). The tool only checks
it (``validate.py``: refs, numbers, accounts, photos; what the user asked is the agent's own read)
and, when it passes, keeps it in state for the ``executor`` node and sets the turn's languages. A
refusal returns ``{"status": "error", "errors": [{action, field, code, hint}]}``; after
:data:`MAX_ERROR_ROUNDS` refused calls in a turn the agent is told to ask the user instead.

Called with a read tool in the same round, it refuses (``call_alone``): its success ends the turn
with no follow-up model call, so the read's result would reach the agent only after the batch ran.
Refused, the agent sees the read and calls again alone.

A kind whose fields the chat has not loaded (``rare_kinds``) runs nothing: the call loads them and the agent calls
again (``fields_loaded``).

The turn ends on success: :func:`skip_reply_after_actions` (a ``before_model_callback``, the
``tools/handoff.skip_reply_after_spoken_handoff`` pattern) answers the follow-up call with an empty
response; the reply is the batch's ``message`` and each action's result (``executor``), the message
left out when the agent already wrote text beside the call (it is shown once).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools import ToolContext
from google.adk.tools.base_tool import BaseTool
from google.genai import types
from pydantic import ValidationError

from app.agents.graph.agent_v2 import library_videos
from app.agents.graph.agent_v2.actions import MAX_ACTIONS, MAX_MESSAGE_CHARS, NO_KIND_HINT, Batch, with_kinds
from app.agents.graph.agent_v2.click_gate import held_numbers
from app.agents.graph.agent_v2.generation_rules import bind, commit, load_scope
from app.agents.graph.agent_v2.image_held import held_image_errors
from app.agents.graph.agent_v2.video_adapters import person_still_errors
from app.agents.graph.agent_v2.post_credits import over_credits_errors
from app.agents.graph.agent_v2.rare_kinds import load_kinds, loaded_kinds, needed_kinds, schema_for
from app.agents.graph.agent_v2.refs import pin_refs
from app.agents.graph.agent_v2.validate import (
    IDEAS_CODE, STILL_OVER_CODE, check_batch, exact_copies, named_left_out, saved_states,
)

logger = logging.getLogger(__name__)

TOOL_NAME = "apply_actions"
#: The accepted batch of this turn: ``{"turn", "actions": [dict], "message", "said_beside"}``.
BATCH_KEY = "_v2_batch"
#: ``{"turn", "n"}``: this turn's refused calls.
ERROR_ROUNDS_KEY = "_v2_apply_errors"
MAX_ERROR_ROUNDS = 2
#: The turn told of the named items its batch left out: once, and no refused round of its own.
LEFT_OUT_KEY = "_v2_left_out"
#: The turn told how many of its posts the user's credits pay for: once, and no refused round of its own.
OVER_CREDITS_KEY = "_v2_over_credits"

DESCRIPTION = (
    "Make every change of this turn in ONE call, in the order they run: new posts (create), and "
    "edits, threads, schedules, publishing, housekeeping and pictures. Call it alone, after any reads "
    "you need. The changes run right after it and the user sees their results under your message; "
    "you do not reply again. On an error, fix exactly what it names and call again."
)

PARAMETERS = {
    "type": "object",
    "properties": {
        "actions": schema_for(),
        "message": {"type": "string", "description": f"To the user, in the language you answer in: their "
                    f"questions answered, what you are doing now (never that it is done). At most {MAX_MESSAGE_CHARS} "
                    f"characters."},
        "reply_language": {"type": "string", "description": "The language the user wrote in (English name)."},
        "answer_language": {"type": "string", "description": "The language their instructions for you say to "
                            "answer in (English name); empty: none."},
        "language_quote": {"type": "string", "description": "Russian only: one Russian-only word the user wrote."},
    },
    "required": ["actions", "message", "reply_language"],
}


def turn_id(state: Any, invocation_id: Optional[str]) -> str:
    from app.agents.shared.constants import TURN_RECORD_KEY

    turn = state.get(TURN_RECORD_KEY)
    task = turn.get("task_id") if isinstance(turn, dict) else None
    return str(task or invocation_id or "")


def _rounds(state: Any, turn: str) -> int:
    kept = state.get(ERROR_ROUNDS_KEY)
    return int(kept.get("n") or 0) if isinstance(kept, dict) and kept.get("turn") == turn else 0


def _refuse(state: Any, turn: str, errors: list[dict]) -> dict:
    n = _rounds(state, turn) + 1
    state[ERROR_ROUNDS_KEY] = {"turn": turn, "n": n}
    logger.info("[TOOL:apply_actions] refused (round %d): %s", n, [(e.get("action"), e.get("code")) for e in errors])
    if n >= MAX_ERROR_ROUNDS:
        return {"status": "error", "errors": errors, "message": "Do not call apply_actions again this turn: ask "
                "the user, in one short question, for what these errors need."}
    return {"status": "error", "errors": errors}


def _alone(tool_context: ToolContext) -> bool:
    """False when the model's call came with another tool's call in the same response."""
    call_id = getattr(tool_context, "function_call_id", None)
    for event in reversed(list(getattr(tool_context.session, "events", None) or [])):
        calls = event.get_function_calls() if hasattr(event, "get_function_calls") else []
        if any(c.id == call_id for c in calls):
            return all(c.name == TOOL_NAME for c in calls) and len(calls) == 1
    return True  # the call's event is not in the session (yet): nothing to say it is mixed


def _set_languages(state: Any, language: str, quote: str, instructed: str = "") -> None:
    """The turn's reply and post language, as ``route_mapper`` sets them (Russian only when proven). A language
    their instructions for the assistant name answers every reply, the code's lines too; the posts keep the
    message's (ported to v2: only the model's own reply followed it)."""
    from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY, proven_language
    from app.agents.shared.constants import TURN_INTENT_KEY, TURN_READY_TEXT_KEY

    proven = proven_language(state, (language or "").strip(), quote or "")
    if (state.get(TURN_INTENT_KEY) or state.get(TURN_READY_TEXT_KEY)) and state.get(REPLY_LANGUAGE_KEY):
        proven = ""  # a button's label or ready sentence has no words of theirs to tell by (routing.route_mapper)
    state[TURN_LANGUAGE_KEY] = proven
    if proven:
        state[REPLY_LANGUAGE_KEY] = proven
    instructed = (instructed or "").strip()
    if instructed and instructed.casefold() not in {"russian", "ru"}:  # Russian is only ever proven by a quote
        state[REPLY_LANGUAGE_KEY] = instructed


def said_lines(message: Any) -> str:
    """``message`` with its lines kept (an answer may be a list) and room past what was asked for, so a long answer is
    not cut in a word."""
    lines = (" ".join(line.split()) for line in str(message or "").splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()[:3 * MAX_MESSAGE_CHARS]


async def apply_actions(tool_context: ToolContext, actions: Any = None, message: str = "",
                        reply_language: str = "", language_quote: str = "", answer_language: str = "") -> dict:
    state = tool_context.state
    turn = turn_id(state, getattr(tool_context, "invocation_id", None))
    if _rounds(state, turn) >= MAX_ERROR_ROUNDS:
        return {"status": "error", "message": "Too many refused calls this turn: ask the user instead."}
    kept = state.get(BATCH_KEY)
    if isinstance(kept, dict) and kept.get("turn") == turn:
        return {"status": "error", "message": "This turn's changes were already accepted: one call a turn."}
    actions = with_kinds(actions)
    if new := load_kinds(state, needed_kinds(actions)):  # no refused round: nothing in the call was wrong
        return {"status": "fields_loaded", "kinds": new, "message": "Nothing ran yet. apply_actions now lists these "
                "kinds' fields: call it again, with every action of the turn."}
    if not _alone(tool_context):
        return _refuse(state, turn, [{"action": 0, "field": "", "code": "call_alone", "hint": (
            "Call apply_actions alone, in its own step, after the reads you need (their results are below).")}])
    actions, unknown = await library_videos.numbered(state, actions)  # a library video by its id: the chat's Video N
    if unknown:
        return _refuse(state, turn, unknown)
    try:
        batch = Batch.model_validate({"actions": actions if isinstance(actions, list) else []})
    except ValidationError as exc:
        return _refuse(state, turn, [{
            "action": (err["loc"][1] + 1) if len(err["loc"]) > 1 and isinstance(err["loc"][1], int) else 0,
            "field": ".".join(str(x) for x in err["loc"][2:]), "code": "invalid",
            "hint": NO_KIND_HINT if err["type"].startswith("union_tag") else err["msg"],
        } for err in exc.errors()[:8]] if actions else [{"action": 0, "field": "actions", "code": "invalid",
                                                         "hint": f"Give 1-{MAX_ACTIONS} actions."}])
    from app.agents.graph.summaries import earlier_user_messages

    earlier = earlier_user_messages(tool_context.session, getattr(tool_context, "invocation_id", None))
    actions = list(batch.actions)  # every account by its id, as the accounts line gives it
    bound, warnings = bind(state, actions, last=_rounds(state, turn) + 1 >= MAX_ERROR_ROUNDS)
    from app.agents.graph.pipeline.chat_documents import own_text_documents

    documents = await own_text_documents(state, actions)  # a document's text is the user's own too
    errors = bound + check_batch(state, actions, earlier, await load_scope(state), documents,
                                 await saved_states(state, actions))
    errors += await held_image_errors(state, actions)
    errors += await person_still_errors(state, actions)  # a still with a person, on Seedance: plan it again
    if _rounds(state, turn) + 1 >= MAX_ERROR_ROUNDS:
        # Missing ideas are never the user's to answer: the writers run on the topic and the guard.
        # Nor is a part it wrote still over the asked length: the cap step cuts that text itself.
        errors = [e for e in errors if e.get("code") not in (IDEAS_CODE, STILL_OVER_CODE)]
    held = held_on_accounts(errors, len(actions)) if _rounds(state, turn) + 1 >= MAX_ERROR_ROUNDS else []
    left = named_left_out(state, actions) if not held and state.get(LEFT_OUT_KEY) != turn else []
    if left:
        state[LEFT_OUT_KEY] = turn
        logger.info("[TOOL:apply_actions] %d named item(s) left out: asked once", len(left[0]["named"]))
    over = await over_credits_errors(state, actions) if not held and state.get(OVER_CREDITS_KEY) != turn else []
    if over:
        state[OVER_CREDITS_KEY] = turn
    if (left or over) and not errors:
        return {"status": "error", "errors": left + over}
    if errors and not held:
        return _refuse(state, turn, errors + left + over)
    commit(state, warnings)
    _set_languages(state, reply_language, language_quote, answer_language)
    # After outside text, what leaves the chat waits for the user's click (click_gate), decided in code here.
    confirm, placing = held_numbers(state, actions, getattr(tool_context, "invocation_id", None))
    state[BATCH_KEY] = {
        "turn": turn,
        # Board refs pinned to the posts the agent saw: numbers move as the actions run.
        "actions": pin_refs(state, exact_copies(state, actions, earlier, documents)),
        # A held batch's message may name the held step as done, and one whose words a generate_post field beat the
        # choice not used: its actions' own lines are the reply. One that waits for a click was
        # written before the agent knew it would: the agent replies again, knowing (skip_reply_after_actions).
        "message": "" if held or confirm or placing or any(code == "field_over_words" for code, *_rest in warnings) else said_lines(message),
        "said_beside": False,
        "held": held,
        "confirm": confirm,
        "confirm_place": placing,
    }
    logger.info("[TOOL:apply_actions] accepted %d action(s): %s%s", len(actions), [a.kind for a in actions],
                f", held {held}" if held else "")
    if confirm or placing:
        return {"status": "ok", "message": f"Accepted, but action(s) {sorted({*confirm, *placing})} have not run: "
                "they run only when the user presses Approve on the card under your reply (a create's posts are "
                "written now; their scheduling waits). Your message was not "
                "shown. Reply now, in their language: answer what they asked, and say plainly which change waits "
                "for their Approve; nothing that waits is done yet. Call no tool."}
    if held:
        return {"status": "ok", "message": f"Accepted but action(s) {held}: their account is not one of the "
                "user's connected accounts, so they do not run and the user is told so; the rest runs now. Do not "
                "reply again."}
    return {"status": "ok", "message": "Accepted: the changes run now and the user sees their results under "
            "your message. Do not reply again."}


def held_on_accounts(errors: list[dict], total: int) -> list[int]:
    """The actions (1-based) a last-round refusal holds only for an account that names none of the user's
    connected accounts (``unknown_account``), when every error is that and some action has none: the batch then runs without
    them, each said as not done (``executor.HELD_LINE``) and what waits on it skipped — the user's edit is
    never lost to the schedule beside it. Else []: the batch is refused whole."""
    if not errors or any(e.get("code") != "unknown_account" for e in errors):
        return []
    held = sorted({int(e.get("action") or 0) for e in errors})
    return held if 0 not in held and len(held) < total else []


class ApplyActionsTool(BaseTool):
    """``apply_actions`` with its declaration from the batch's own schema; the rare kinds' fields only in a chat that
    loaded them (``rare_kinds``), read from its state at each model call."""

    def __init__(self, loaded: frozenset[str] = frozenset()) -> None:
        super().__init__(name=TOOL_NAME, description=DESCRIPTION)
        self.loaded = loaded

    def _get_declaration(self) -> types.FunctionDeclaration:
        parameters = PARAMETERS if not self.loaded else {
            **PARAMETERS, "properties": {**PARAMETERS["properties"], "actions": schema_for(self.loaded)}}
        return types.FunctionDeclaration(name=self.name, description=self.description,
                                         parameters_json_schema=parameters)

    async def process_llm_request(self, *, tool_context: ToolContext, llm_request: LlmRequest) -> None:
        llm_request.append_tools([ApplyActionsTool(loaded_kinds(tool_context.state))])

    async def run_async(self, *, args: dict[str, Any], tool_context: ToolContext) -> Any:
        return await apply_actions(tool_context, **{k: v for k, v in (args or {}).items() if k in PARAMETERS["properties"]})


def _trailing_results(contents: list[types.Content]) -> int:
    index = len(contents)
    while index > 0 and contents[index - 1].role == "user" and any(
            part.function_response for part in contents[index - 1].parts or []):
        index -= 1
    return index


def batch_accepted(contents: list[types.Content]) -> Optional[bool]:
    """None unless the round just finished holds an ``apply_actions`` success; else whether its
    model turn carried visible text beside the call (read from parts and the status, never words)."""
    start = _trailing_results(contents)
    if start == len(contents) or start == 0:
        return None
    ok = any(part.function_response and part.function_response.name == TOOL_NAME
             and (part.function_response.response or {}).get("status") == "ok"
             for content in contents[start:] for part in content.parts or [])
    if not ok:
        return None
    model_turn = contents[start - 1]
    return any(part.text and part.text.strip() and not part.thought for part in model_turn.parts or [])


def skip_reply_after_actions(callback_context: Any, llm_request: LlmRequest) -> Optional[LlmResponse]:
    """``before_model_callback``: after an accepted batch, end the agent's turn with no follow-up
    call; the executor writes the reply (and leaves out ``message`` when text was shown beside). A batch with an
    action held for the user's click gets the one follow-up call: its reply says what waits."""
    said = batch_accepted(llm_request.contents)
    if said is None:
        return None
    kept = callback_context.state.get(BATCH_KEY)
    if isinstance(kept, dict):
        callback_context.state[BATCH_KEY] = {**kept, "said_beside": said}
        if kept.get("confirm") or kept.get("confirm_place"):
            # Some of it waits for the user's click (click_gate): the agent writes the reply knowing that.
            logger.info("[TOOL:apply_actions] batch accepted, some held for a click: the agent replies")
            return None
    logger.info("[TOOL:apply_actions] batch accepted; no follow-up call (text beside: %s)", said)
    return LlmResponse()


__all__ = ["ApplyActionsTool", "BATCH_KEY", "ERROR_ROUNDS_KEY", "MAX_ERROR_ROUNDS", "TOOL_NAME", "apply_actions",
           "batch_accepted", "held_on_accounts", "skip_reply_after_actions"]
