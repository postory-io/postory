"""`hand_off_to_writer` — the Post assistant's way to start the writer pipeline.

The consultant never writes finished posts. When the user asks for posts now, or the
conversation has converged on concrete ideas, it calls this tool with a self-contained
brief. The posts workflow's ``handoff_map`` node reads ``_handoff_brief`` right after
the agent's reply and routes the turn into the CREATE pipeline (planner -> writers),
so the posts land on the board exactly like a direct "write 3 posts about X" would.
"""

import logging
from typing import Any, Optional

from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.tools import ToolContext
from google.genai import types

logger = logging.getLogger(__name__)

HANDOFF_BRIEF_KEY = "_handoff_brief"
# How many posts the hand-off agreed on (0 = none named). Read only beside this
# turn's brief: the brief is cleared every turn, so a count never outlives it.
HANDOFF_POST_COUNT_KEY = "_handoff_post_count"
MAX_BRIEF_CHARS = 6000


async def hand_off_to_writer(brief: str, tool_context: ToolContext, post_count: int = 0) -> dict:
    """Hand the conversation over to the post writer.

    Call this ONLY when posts should be written now: the user asked for them, accepted
    your offer, or the discussion has settled on concrete ideas. ``brief`` must be
    self-contained — topic, the angles/ideas agreed on, any facts you found, tone, and
    how many posts — because the writer does not see this conversation.

    Args:
        brief: Everything the writer needs, in plain text.
        post_count: How many posts you and the user agreed on (1 when they took one
            idea or asked for one post); 0 when no number was agreed.
        tool_context: ADK tool context (session state).
    """
    from app.agents.graph.pipeline.reply_redraft import is_redraft_turn

    if is_redraft_turn(tool_context.state):
        # Recreate on a reply card asks for new reply drafts, never posts.
        return {"status": "error", "message": (
            "No posts this turn: the user pressed Recreate on your reply card. Propose new reply "
            "drafts with propose_replies instead.")}
    text = (brief or "").strip()[:MAX_BRIEF_CHARS]
    if not text:
        return {"status": "error", "message": "The brief is empty — describe what to write."}
    tool_context.state[HANDOFF_BRIEF_KEY] = text
    try:
        count = int(post_count or 0)
    except (TypeError, ValueError):
        count = 0
    tool_context.state[HANDOFF_POST_COUNT_KEY] = max(count, 0)
    logger.info("[TOOL:hand_off_to_writer] brief=%d chars post_count=%s", len(text), post_count)
    return {
        "status": "ok",
        "message": (
            "The posts are written right after your reply; do not write them yourself. "
            "Unless your reply beside this call already said so, tell the user in one or "
            "two lines, in their language and in the first person, that you are writing "
            "them now. Never name an internal agent, tool or \"writer\"."
        ),
    }


def _tool_results_start(contents: list[types.Content]) -> int:
    """Index of the trailing run of tool results (the tool round just finished)."""
    index = len(contents)
    while index > 0 and contents[index - 1].role == "user" and any(
        part.function_response for part in contents[index - 1].parts or []
    ):
        index -= 1
    return index


def handoff_line_shown(contents: list[types.Content]) -> bool:
    """True when this model call follows a successful ``hand_off_to_writer`` round
    whose model turn already carried a visible line (a non-thought text part beside
    the call): that line is the turn's announcement, and a reply now would repeat it.
    Read from the request's parts and the tool's status, never
    from the words."""
    start = _tool_results_start(contents)
    if start == len(contents) or start == 0:
        return False
    model_turn = contents[start - 1]
    if model_turn.role != "model":
        return False
    parts = model_turn.parts or []
    called = any(
        part.function_call and part.function_call.name == hand_off_to_writer.__name__
        for part in parts
    )
    said = any(part.text and part.text.strip() and not part.thought for part in parts)
    if not (called and said):
        return False
    return any(
        part.function_response
        and part.function_response.name == hand_off_to_writer.__name__
        and (part.function_response.response or {}).get("status") == "ok"
        for content in contents[start:]
        for part in content.parts or []
    )


def skip_reply_after_spoken_handoff(
    callback_context: Any, llm_request: LlmRequest
) -> Optional[LlmResponse]:
    """``before_model_callback``: after a hand-off whose call already came with its
    line, end the turn without the follow-up model call — an empty response emits no
    event, so the chat shows that one line, then the posts. A hand-off with no text
    beside it still gets its follow-up call, which writes the one line."""
    if handoff_line_shown(llm_request.contents):
        logger.info("[TOOL:hand_off_to_writer] line already shown beside the call; no follow-up reply")
        return LlmResponse()
    return None
