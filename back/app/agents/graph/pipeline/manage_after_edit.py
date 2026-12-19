"""The management step after a completed board edit: current facts and the remaining user request.

The router chooses a verbatim management quote; edit_first validates it and clears it every turn.
Only the completed MANAGE handoff reads it, never another turn or a plain management action.
"""

import json
from typing import Any

from app.agents.graph.pipeline.edit_first import MANAGE_REQUEST_KEY, then_branch
from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY
from app.agents.tools.post_core import current_part_delays, current_parts


def completed_edit(state: Any) -> dict:
    """The completed step and the actual board/draft state; empty outside this turn's MANAGE handoff."""
    if not state.get(EDIT_DONE_KEY) or then_branch(state) != "MANAGE":
        return {}
    return {"completed": True, "current_posts": [
        {"post_id": str(post["id"]), "parts": len(current_parts(post)),
         "part_delays": current_part_delays(post), "saved_draft_id": post.get("saved_draft_id")}
        for post in state.get("posts") or [] if isinstance(post, dict) and post.get("id")
    ]}


def remaining_request(state: Any) -> str:
    """Only a validated quote after completion replaces the original instruction."""
    quote = state.get(MANAGE_REQUEST_KEY)
    if completed_edit(state) and isinstance(quote, str) and quote.strip():
        return quote
    return str(state.get("_turn_message") or "")


def context(state: Any) -> str:
    """Code's completed-edit facts, without putting post text into instructions."""
    facts = completed_edit(state)
    if not facts:
        return ""
    return ("POST CHANGE ALREADY COMPLETED — structured facts from this turn:\n"
            + json.dumps(facts, ensure_ascii=False)
            + "\nThe text, follow-up comments and their waits above are already on the board. "
            "A saved_draft_id of null means the post has not been saved as a draft; "
            "if the remaining instruction asks to leave/save a draft, emit save_to_drafts. "
            "Plan only the remaining management instruction below; never redo or refuse the completed edit.\n\n")
