"""A post whose user closed its facts ("use only these", "invent nothing") is checked against them.

3 of 3 posts of such a create carried invented details, and their Recreates kept and grew them (the
writer reads the written post as its source, the request never reaches it); lines in the writers' prompts do not
hold. ``closed_facts`` is a bool the model sets on the create (``PostPlan``, agent v2's ``CreateAction``)
when the user's own words say so. Then ``grounding``'s check reads the post against :func:`material`, what the user
said and the writer was given, and the material stays on the post (:data:`CLOSED_FACTS_KEY`): a Recreate takes the
limit from that field alone, never from a planner's reading, and is checked against it. Never set: no call.

``post_runs`` checks every draft and saves the one with the fewest claims; one that still has some is marked on its
board post's fit fact (:func:`mark_unsure`), from which the reply says which post to check (``turn_notes``) and an AI
app's answer its ``fit_note``, until that text is edited.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional, Sequence

from app.agents.graph.pipeline.authorization import button_intent
from app.agents.graph.pipeline.fit_facts import FIT_KEY, text_digest
from app.agents.graph.pipeline.schemas import NormalizedPlan
from app.agents.shared.constants import RECREATE_INTENT
from app.agents.tools.post_language import post_text

logger = logging.getLogger(__name__)

#: On a board post: ``{"material": the text its facts are closed to, "text": the post as the writer left it}``.
CLOSED_FACTS_KEY = "closed_facts"
#: Material past this is not kept (a clipped one would call its own facts invented): that post's Recreate is unchecked.
MAX_MATERIAL_CHARS = 20000


def _stored(post: Any) -> Optional[dict]:
    kept = post.get(CLOSED_FACTS_KEY) if isinstance(post, dict) else None
    return kept if isinstance(kept, dict) and kept.get("material") else None


def _of_post(post: dict) -> str:
    """What a replaced post's facts are closed to: its stored material and what the user changed in its text since
    (an edit's, a hand edit's new sentences); a post with none stored, its own text."""
    now, kept = post_text(post.get("post"), post.get("parts")), _stored(post)
    if kept is None:
        return now
    written = str(kept.get("text") or "")
    added = [s.strip() for s in re.split(r"(?<=[.!?…])\s+|\n+", now) if s.strip() and s.strip() not in written]
    return "\n\n".join([str(kept["material"]), *(["The user's later changes:\n" + "\n".join(added)] if added else [])])


def close_facts(state: Any, norm: NormalizedPlan) -> None:
    """Set ``facts_closed``/``facts_prior`` on this turn's plan (and each board post's own), before anything is
    archived. A replaced post's limit is its stored field; a new one is the plan's, never the Recreate button's."""
    board = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, dict)}
    asked = bool(norm.plan.closed_facts) and button_intent(state) != RECREATE_INTENT

    def put(target: NormalizedPlan, posts: Sequence[dict]) -> None:
        target.facts_closed = asked or any(_stored(p) for p in posts)
        target.facts_prior = "\n\n".join(map(_of_post, posts)) if target.facts_closed else ""

    if norm.board_recreate:
        posts = [board[i] for i in norm.redo_ids if i in board] if norm.redo_ids else list(board.values())
        for item, post in zip(norm.board_recreate, posts):
            put(item, [post])
    else:
        put(norm, [board[i] for i in norm.redo_ids or norm.details_rewrite_ids if i in board])


def material(state: Any, norm: NormalizedPlan, given: Sequence[str]) -> str:
    """The text a closed post's facts come from: the replaced posts' (``facts_prior``), the user's message, the
    task's brief on a new post and what else its writer was ``given``. '' when the facts are open."""
    if not norm.facts_closed:
        return ""
    message = "" if button_intent(state) == RECREATE_INTENT else str(state.get("_turn_message") or "")
    brief = "" if norm.recreate_source_text else str(norm.plan.brief or "")
    kept = norm.recreate_source_text if norm.adds_to_post else ""  # an only-add keeps its post's every word
    blocks = dict.fromkeys(b.strip() for b in (message, brief, kept, *given) if b and b.strip())
    return "\n\n".join(b for b in (norm.facts_prior, *(b for b in blocks if b not in norm.facts_prior)) if b)


def keep_on_post(state: Any, post_id: Any, facts: str) -> None:
    """Keep a closed post's material on it (the pending post of this turn)."""
    post = state.get(f"_pending_post:{post_id}")
    if not facts or not isinstance(post, dict):
        return
    if len(facts) > MAX_MATERIAL_CHARS:
        logger.warning(f"[GROUND] post {post_id}: {len(facts)} characters of closed facts, not kept for its Recreate")
        return
    state[f"_pending_post:{post_id}"] = {**post, CLOSED_FACTS_KEY: {
        "material": facts, "text": post_text(post.get("post"), post.get("parts"))}}


def mark_unsure(state: Any, post_id: Any, claims: int) -> None:
    """Mark a saved closed post (pending this turn) whose text still makes ``claims`` claims past its facts: their
    count and the line for an AI app, beside what code did to fit it."""
    key = f"_pending_post:{post_id}"
    post = state.get(key)
    if not claims or not isinstance(post, dict):
        return
    from app.agents.graph.pipeline.turn_notes import UNSURE_POST_NOTE

    fact = post.get(FIT_KEY) or {"digest": text_digest(post.get("parts") or [post.get("post") or ""])}
    note = " ".join(line for line in (fact.get("note"), UNSURE_POST_NOTE) if line)
    state[key] = {**post, FIT_KEY: {**fact, "note": note, "claims": claims}}


def copy_of(source: Any, text: str) -> dict:
    """The field a translated copy of ``source`` carries, ``text`` the copy as written; {} when its facts are open."""
    kept = _stored(source)
    return {CLOSED_FACTS_KEY: {**kept, "text": text}} if kept else {}


__all__ = ["CLOSED_FACTS_KEY", "close_facts", "copy_of", "keep_on_post", "mark_unsure", "material"]
