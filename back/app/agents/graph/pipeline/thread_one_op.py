"""One edit or remove per thread part.

Local runs: the thread planner emitted two ``edit`` ops for the same
part; the apply node ran both in turn, the second replaced the first, and an item the first
had added was lost under "Updated!". Two removes of one part are worse: the second removes
the part that slid into its place. Code counts the plan's ops per part, a structured fact:
an exact repeat is dropped (nothing is lost); two different ops of one part
are re-planned once with the parts named, and a plan that still holds them is not applied.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Awaitable, Callable, Optional

from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan

logger = logging.getLogger(__name__)

# Ops whose second copy on one part loses content: an edit replaces the first edit's text,
# a remove takes the next part.
_ONE_PER_PART = ("edit", "remove")

DOUBLED_PART = (
    "Your thread is unchanged: this edit planned two different changes to {parts}, and "
    "applying both would have lost one. Try again, or ask for one change at a time."
)


def without_repeats(plan: ThreadEditPlan) -> ThreadEditPlan:
    """The plan with exact repeats of an op dropped: the same change twice loses nothing."""
    seen: set[str] = set()
    kept = []
    for op in plan.operations:
        key = op.model_dump_json()
        if key not in seen:
            seen.add(key)
            kept.append(op)
    return plan if len(kept) == len(plan.operations) else plan.model_copy(update={"operations": kept})


def doubled_parts(plan: ThreadEditPlan) -> list[tuple[str, int]]:
    """(post id, 1-based part) of every part the plan edits or removes more than once."""
    counts = Counter((op.post_id, op.index) for op in plan.operations if op.action in _ONE_PER_PART)
    return [key for key, count in counts.items() if count > 1]


def one_op_feedback(doubled: list[tuple[str, int]]) -> str:
    """The re-plan's instruction, naming the parts the last plan changed twice."""
    named = "; ".join(f"post {post_id} part {index}" for post_id, index in doubled)
    return (
        "\n\n## Re-plan: one operation per part\n"
        f"Your plan has more than one edit or remove operation for the same part ({named}). "
        "Code applies them in turn, so the later one replaces the earlier and its change is lost. "
        "Emit at most ONE operation per part: one edit whose content holds every change you make "
        "to that part, or one remove."
    )


def doubled_reply(doubled: list[tuple[str, int]]) -> str:
    """The turn's reply when the plan still changes a part twice: nothing was applied."""
    indices = sorted({index for _, index in doubled})
    parts = (f"part {indices[0]}" if len(indices) == 1
             else "parts " + ", ".join(str(i) for i in indices[:-1]) + f" and {indices[-1]}")
    return DOUBLED_PART.format(parts=parts)


Replan = Callable[[str, str, str], Awaitable[Optional[ThreadEditPlan]]]


async def one_op_per_part(plan: ThreadEditPlan, replan: Replan) -> ThreadEditPlan:
    """The plan with one op per part: repeats dropped, a part changed twice re-planned once.
    A re-plan that fails or gives up keeps the first plan, which the apply then refuses."""
    plan = without_repeats(plan)
    doubled = doubled_parts(plan)
    if not doubled:
        return plan
    logger.warning(f"[GRAPH:thread] plan changes a part more than once: {doubled}")
    retry = await replan(one_op_feedback(doubled), "thread-plan-one-op", "one-op")
    if retry is None or retry.error or not retry.operations:
        return plan
    return without_repeats(retry)
