"""A part a thread plan writes over its cap, shortened by one model call.

The thread planner (the fast model) writes a merged or condensed part itself and counts
characters badly: "merge parts 2 and 3" on a free X account came back at 296, 300 and 296
characters over its three plans, each re-plan told the exact excess (``thread_caps``), and
the turn ended "I couldn't shorten it enough". After the last plan, each part that plan
wrote over its cap is shortened here and measured as the platform counts it; the plan
applies when every part fits, else the honest failure stands. A part the plan left as it
stands is never rewritten here: only the plan's own text is.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.tools.thread_limits import thread_part_length

logger = logging.getLogger(__name__)

PURPOSE = "thread_part_shorten"
# Tries a part: each later one is told how long the last came back.
ATTEMPTS = 3

PROMPT = (
    "Shorten this part of a social media thread to at most {cap} characters (aim for about "
    "{aim}). Keep its language, meaning, tone, facts and the examples it names where they "
    "fit; cut filler, hedges, asides and repeats; add nothing new. Return only the shortened "
    "text.{again}\n\n{text}"
)


async def _shorten(state: Any, violation: Any) -> Optional[str]:
    from app.services.llm import get_llm_client
    from app.utils.prompt_data import wrap_user_data

    cap = violation.cap
    # Aimed a quarter under, as the re-plan is (``thread_caps.replan_feedback``): aimed a
    # sixth under, a 306-char part came back at 278-290 for a cap of 280.
    aim = cap - max(cap // 4, 5)
    text, again = violation.text, ""
    for _ in range(ATTEMPTS):
        try:
            result = await get_llm_client().complete_result(
                PROMPT.format(cap=cap, aim=aim, again=again, text=wrap_user_data(text, tag="part")),
                purpose=PURPOSE, max_tokens=800, timeout=30,
            )
        except Exception:
            logger.exception("[GRAPH:thread] part shorten call failed")
            return None
        out = (result.text or "").strip()
        if not out:
            return None
        length = thread_part_length(state, violation.post_id, out)
        if length <= cap:
            return out
        logger.info(f"[GRAPH:thread] part shorten came back at {length} for a cap of {cap}")
        text = out
        again = f" Your last answer was {length} characters: cut about {length - aim} more."
    return None


async def shortened_plan(state: Any, plan: ThreadEditPlan, violations: list) -> Optional[ThreadEditPlan]:
    """``plan`` with each over-cap part it wrote shortened to fit, or None (a part it left
    as it stands is over, or a part could not be brought within its cap)."""
    if not violations or any(not v.written for v in violations):
        return None
    operations = list(plan.operations)
    for violation in violations:
        shorter = await _shorten(state, violation)
        if shorter is None:
            return None
        for i, op in enumerate(operations):
            if op.post_id != violation.post_id:
                continue
            if (violation.part is not None and op.action == "edit" and op.index == violation.part) or (
                    violation.part is None and op.action == "add" and op.content == violation.text):
                operations[i] = op.model_copy(update={"content": shorter})
                break
        else:
            return None
        logger.info(f"[GRAPH:thread] part {violation.part} shortened {violation.length} -> "
                    f"{thread_part_length(state, violation.post_id, shorter)} (cap {violation.cap})")
    return plan.model_copy(update={"operations": operations})
