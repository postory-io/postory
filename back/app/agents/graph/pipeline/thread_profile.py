"""The thread planner writes a part it adds or expands in the account's writing profile.

Gave the profile to every writer of new wording (``voice_tools``), the edit writer's
thread rewrites included, but the thread planner writes the text of the parts it adds, and of
an expansion it keeps for itself, in the same call that plans them. Code cannot know before
that call whether the plan adds anything, and the profile (~1.5k characters) is not worth
sending on every thread turn. So a plan that holds new wording is planned once more with the
profile of each such thread's account; that block then rides every later re-plan of the turn
(caps, kept words), which ``thread_edits._replan`` reads from ``PROFILE_KEY``.

New wording, read off the structured plan: an ``add`` op with text, or, on a
``rewrites_wording`` plan the edit writer does not take (``thread_rewrites.rewrite_targets``,
whose own brief already carries the profile), an ``edit`` that makes its part clearly longer
in words (an expansion). A remove, reorder, split or merge, a fix, a translation and a cut
keep the user's words and get no profile, as in S4. A split is read off the plan's shape: an
``edit`` that shortens a part plus the ``add`` ops in the slot right after it, together no
expansion of that part (word counts, never word matching), so its adds are no new wording.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional

from app.agents.graph.pipeline.thread_rewrites import rewrite_targets
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.thread_their_words import is_theirs
from app.agents.tools.post_core import current_parts, get_post_by_id
from app.agents.tools.voice_tools import post_voice_profile, rewrite_profile_block

logger = logging.getLogger(__name__)

#: The turn's profile section for the thread planner, set by :func:`planned_in_profile`;
#: ``thread_edits`` clears it when a thread edit starts.
PROFILE_KEY = "_thread_planner_profile"

# An edit is an expansion when its text has this many more words than the part, and at least
# a quarter more: a typo fix ("docsin" -> "docs in") or a translation stays under it.
_MIN_MORE_WORDS = 4
_MIN_GROWTH = 1.25

PROFILE_FEEDBACK = (
    "\n\n## Re-plan: new wording in the creator's writing profile\n"
    "Your plan writes new wording: a part you add, or a part you expand. Plan the same request "
    "again and write that new wording in the creator's writing profile below. Every other part, "
    "and every word of the user's your plan keeps, stays exactly as it is."
)


def _expands(op: Any, parts: list[str]) -> bool:
    if not 1 <= op.index <= len(parts):
        return False
    before, after = len(parts[op.index - 1].split()), len((op.content or "").split())
    return after - before >= _MIN_MORE_WORDS and after >= before * _MIN_GROWTH


def _slot_after(op: Any, parts: list[str]) -> int:
    """The 1-based part an ``add`` lands right after (0 appends after the last)."""
    return (op.position - 1) if op.position else len(parts)


def _split_adds(ops: list[Any], parts: list[str]) -> set[int]:
    """The ids (``id(op)``) of the ``add`` ops that, with an ``edit`` shortening the part
    right before their slot, split that part: the edit and those adds hold no more words
    than an expansion would add to it."""
    split: set[int] = set()
    for edit in ops:
        if edit.action != "edit" or not 1 <= edit.index <= len(parts):
            continue
        adds = [op for op in ops if op.action == "add" and _slot_after(op, parts) == edit.index]
        if not adds:
            continue
        before, kept = len(parts[edit.index - 1].split()), len((edit.content or "").split())
        added = sum(len((op.content or "").split()) for op in adds)
        if kept < before and kept + added - before < _MIN_MORE_WORDS:
            split.update(id(op) for op in adds)
    return split


def new_wording_posts(state: Any, plan: Optional[ThreadEditPlan]) -> list[str]:
    """The ids of the posts whose new wording the planner writes itself: a part it adds, or
    an expansion on a wording plan the edit writer leaves to it. [] for every other plan, a
    split of a part included."""
    if plan is None or plan.error or not plan.operations:
        return []
    by_writer = bool(rewrite_targets(state, plan))
    posts = list(state.get("posts") or [])
    found: dict[str, None] = {}
    splits: dict[str, set[int]] = {}
    for op in plan.operations:
        post = get_post_by_id(posts, op.post_id)
        if post is None or is_theirs(state, op):  # the user's own text is no new wording
            continue
        if op.post_id not in splits:
            splits[op.post_id] = _split_adds(
                [o for o in plan.operations if o.post_id == op.post_id], current_parts(post))
        if op.action == "add" and (op.content or "").strip() and id(op) not in splits[op.post_id]:
            found[op.post_id] = None
        elif (op.action == "edit" and plan.rewrites_wording and not by_writer
              and _expands(op, current_parts(post))):
            found[op.post_id] = None
    return list(found)


def profile_section(state: Any, post_ids: list[str]) -> str:
    """The profile block of each thread's account, or "" when none has a usable profile (the
    switch off, under the 10-post gate: ``post_voice_profile`` reads "")."""
    posts = list(state.get("posts") or [])
    by_profile: dict[str, list[str]] = {}
    for post_id in post_ids:
        profile = post_voice_profile(state, get_post_by_id(posts, post_id))
        if profile:
            by_profile.setdefault(profile, []).append(post_id)
    if len(by_profile) == 1:
        return f"\n\n{rewrite_profile_block(next(iter(by_profile)))}"
    return "".join(
        f"\n\nFor post {', '.join(ids)}:\n{rewrite_profile_block(profile)}"
        for profile, ids in by_profile.items()
    )


Replan = Callable[[str, str, str], Awaitable[Optional[ThreadEditPlan]]]


async def planned_in_profile(state: Any, plan: Optional[ThreadEditPlan], replan: Replan) -> Optional[ThreadEditPlan]:
    """The plan, re-planned once with the profile when it writes new wording and the thread's
    account has one. A re-plan that fails or gives up keeps the first plan."""
    post_ids = new_wording_posts(state, plan)
    # In a thread: the account's writing profile is read from the database.
    section = await asyncio.to_thread(profile_section, state, post_ids) if post_ids else ""
    if not section:
        return plan
    state[PROFILE_KEY] = section
    logger.info(f"[GRAPH:thread] new wording in {post_ids}: re-planning in the writing profile "
                f"({len(section)} characters, sent with every re-plan of this turn)")
    retry = await replan(PROFILE_FEEDBACK, "thread-plan-profile", "profile")
    return retry if retry is not None and retry.operations and not retry.error else plan
