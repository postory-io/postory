"""A thread's wording rewrite is written by the edit writer.

The thread planner (the fast model) writes every edited part itself. On "shorten every
part" or "make it punchier" it wrote near-copies: under 6% shorter, one item cut (
measured it; a prompt nudge did not move it). On "rewrite part 2" it copied the part as it
stood (the turn said it could not make a change), swapped one phrase, or saved its own
aside or stray characters into the user's part under "Updated!". A single post's
rewrite and a thread's translation already go to the account's writer model, whole thread
at once, with its part count and per-part limit checked (``edits._run_edit_op``). This
hands the same writer a thread the planner rewrites, then applies the writer's parts as the
plan's edit ops, so the rest of the thread path (caps, apply, history, reply) is unchanged.

The decision reads the planner's structured plan, never the message's words:
a wording rewrite (``rewrites_wording``), no error, shortfall or character cap, edit ops
only. A thread whose every part the ops cover, or flagged ``covers_every_part`` (the planner
once edited only part 1 of "shorten every part"), takes every part the writer wrote; flagged
with no op at all, every thread in scope does (the selected ones, else the board's sole post). A thread
with named parts takes only the parts the planner's ops target: every other part stays
byte-for-byte as it stood. A structural change, an add-only edit or a capped request keeps
the planner's own texts, as before; so does a part the writer fails on or leaves unchanged.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from google.adk.agents.context import Context

from app.agents.graph.pipeline.edits import _run_edit_op
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation
from app.agents.graph.pipeline.thread_their_words import their_parts
from app.agents.tools.post_core import current_parts
from app.agents.tools.post_limits import set_turn_destination

logger = logging.getLogger(__name__)

# Beside the user's request: given the bare "Shorten every part", the writer trimmed
# 2-24% a part (13% on average, 4 local runs) where the user meant each part cut; a
# number per part gives "about a third shorter" a target it keeps.
WHOLE_THREAD_NOTE = (
    "Carry it out on EVERY part, not only its typos. A shorten cuts each part to about two "
    "thirds of its length ({targets}): filler, hedges, asides and repeats gone, each item "
    "tightened, every item and its point kept. A change of tone or style (punchier, "
    "funnier, more formal) rewrites the phrasing of each part."
)

# The writer gets the whole thread (its parts' context), and is told which of them to change;
# code takes only those parts from its reply.
NAMED_PARTS_NOTE = (
    "Change ONLY {which} of the {count}, carrying the request out on it in full: a rewrite "
    "or rephrase reads clearly different (more than a word or two swapped), while a narrower "
    "ask (a typo, a word, a link) changes only what it names. Keep its point, facts and any "
    "item number. Every other part comes back exactly as it stands, character for character."
)


def _opening(part: str) -> str:
    line = part.strip().splitlines()[0] if part.strip() else ""
    return line if len(line) <= 40 else f"{line[:40].rstrip()}…"


def _instruction(state: Any, post_id: str, indices: Optional[list[int]]) -> str:
    post = next(p for p in state.get("posts") or [] if p.get("id") == post_id)
    parts = current_parts(post)
    if indices is None:
        targets = "; ".join(f"part {i}: {len(part)} -> about {round(len(part) * 2 / 3)} characters"
                            for i, part in enumerate(parts, 1))
        note = WHOLE_THREAD_NOTE.format(targets=targets)
    else:
        which = " and ".join(f'part {i} (it begins "{_opening(parts[i - 1])}")' for i in indices)
        note = NAMED_PARTS_NOTE.format(which=which, count=f"{len(parts)} parts")
    return f'{str(state.get("_turn_message") or "").strip()}\n{note}'


def rewrite_targets(state: Any, plan: ThreadEditPlan) -> dict[str, Optional[list[int]]]:
    """Each thread the plan rewrites in wording, for the edit writer: None takes every part
    the writer writes, a list only those 1-based parts; {} keeps the plan as the planner
    wrote it."""
    if (not plan.rewrites_wording or plan.error or plan.shortfall or plan.char_limit is not None
            or plan.char_limit_parts or any(op.action != "edit" for op in plan.operations)):
        return {}
    parts = {p.get("id"): current_parts(p) for p in state.get("posts") or [] if p.get("id")}
    if not plan.operations:
        return {post_id: None for post_id in _whole_scope(state, plan, parts)}
    covered: dict[str, set[int]] = {}
    for op in plan.operations:
        covered.setdefault(op.post_id, set()).add(op.index)
    targets: dict[str, Optional[list[int]]] = {}
    for post_id, indices in covered.items():
        count = len(parts.get(post_id) or [])
        if count < 2 or not indices <= set(range(1, count + 1)):
            return {}
        fixed = _fixed(state, plan, post_id)
        whole = not fixed and (plan.covers_every_part or indices == set(range(1, count + 1)))
        if whole:
            targets[post_id] = None
        elif indices - fixed:
            targets[post_id] = sorted(indices - fixed)
    return targets


def _whole_scope(state: Any, plan: ThreadEditPlan, parts: dict) -> list[str]:
    """The threads a whole-thread wording ask with no op covers (``covers_every_part``): the selected ones, every
    one of several ticked ("make it shorter" over two ticked threads planned no op and changed
    nothing), else the board's sole post; [] when no part is covered or no thread is in scope."""
    from app.agents.shared.selection import selected_ids

    if not plan.covers_every_part:
        return []
    board = [p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("id")]
    scope = selected_ids(state) or ([str(board[0]["id"])] if len(board) == 1 else [])
    return [i for i in scope if len(parts.get(i) or []) >= 2 and not _fixed(state, plan, i)]


def _fixed(state: Any, plan: ThreadEditPlan, post_id: str) -> set[int]:
    """The parts whose new text the user's ask fixes — their own words, a piece changed in place
    (``thread_their_words.their_parts``): no writer rewrites them ("in part 2 rewrite point 1"
    must not reword the part's other points)."""
    return set(their_parts(state, plan).get(post_id) or [])


async def written_by_edit_writer(ctx: Context, plan: ThreadEditPlan) -> ThreadEditPlan:
    """The plan with each rewritten thread's parts written by the edit writer. A post the
    writer fails on, or hands back unchanged, and a named part it leaves as it stood, keep
    the planner's text — none, for the index-only ops the planner emits for a wording
    rewrite: such an op the writer did not fill is dropped, never applied as an
    empty part."""
    return _without_empty_edits(await _written(ctx, plan))


def _without_empty_edits(plan: ThreadEditPlan) -> ThreadEditPlan:
    kept = [op for op in plan.operations if not (op.action == "edit" and not (op.content or "").strip())]
    if len(kept) == len(plan.operations):
        return plan
    logger.warning(f"[GRAPH:thread] dropped {len(plan.operations) - len(kept)} edit op(s) with no text")
    return plan.model_copy(update={"operations": kept})


async def _written(ctx: Context, plan: ThreadEditPlan) -> ThreadEditPlan:
    targets = rewrite_targets(ctx.state, plan)
    if not targets:
        return plan
    # The writer counts parts against the turn's destination, which the cap check sets later.
    set_turn_destination(ctx.state, plan.destination_platform, plan.destination_quote)
    post_ids = list(targets)
    results = await asyncio.gather(*[
        _run_edit_op(ctx, EditOperation(
            post_id=post_id, op="rewrite", instruction=_instruction(ctx.state, post_id, targets[post_id])),
                     index, persist=False)
        for index, post_id in enumerate(post_ids)
    ], return_exceptions=True)
    written: dict[str, list[str]] = {}
    for post_id, result in zip(post_ids, results):
        if isinstance(result, BaseException):
            logger.error(f"[GRAPH:thread] edit writer raised on {post_id}: {result!r}")
        elif result.get("kind") == "written":
            written[post_id] = result["parts"]
        else:
            logger.warning(f"[GRAPH:thread] edit writer left {post_id} to the planner: {result}")
    if not written:
        return plan
    whole = [post_id for post_id in written if targets[post_id] is None]
    operations = []
    taken: dict[str, list[int]] = {}
    for op in plan.operations:
        if op.post_id in written and op.post_id not in whole and op.index not in _fixed(ctx.state, plan, op.post_id):
            before = current_parts(next(p for p in ctx.state.get("posts") or [] if p.get("id") == op.post_id))
            text = written[op.post_id][op.index - 1]
            if text.rstrip() != before[op.index - 1].rstrip():
                op = op.model_copy(update={"content": text})
                taken.setdefault(op.post_id, []).append(op.index)
        if op.post_id not in whole:
            operations.append(op)
    operations.extend(
        ThreadOperation(action="edit", post_id=post_id, index=index, content=text)
        for post_id in whole for index, text in enumerate(written[post_id], 1)
    )
    if whole:
        logger.info(f"[GRAPH:thread] whole-thread rewrite written by the edit writer: {whole}")
    if taken:
        logger.info(f"[GRAPH:thread] named-part rewrite written by the edit writer: {taken}")
    return plan.model_copy(update={"operations": operations})
