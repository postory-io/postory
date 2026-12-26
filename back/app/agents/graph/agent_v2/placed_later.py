"""A create's own scheduling (``place`` with ``publish``) that waits for the changes its call makes to the new post.

"A Story from the newest video in my library, tomorrow at 10" is a create with its ``place``, then a library file and
settings on "$1". The create placed its post at once, so the publish check read a post with no video and no post type
and the reply said it can't be scheduled, though the post was whole a second later. A picture the create
draws itself was the same: it is drawn after the placing.

So such a create leaves its posts on the board (``create_place.PLACE_LATER_KEY``), and the executor runs one more step
after the last action that changes them (:func:`plan`): the schedule ops its ``place`` stands for
(``click_gate.placing_actions``), one reply. It waits on those changes as any schedule does (``executor.depends_on``):
a post whose change failed is not sent without it.

Not here: a create whose placing waits for the click (``click_gate``), a carousel (placed once every slide is on it,
``carousel_draw``), and a turn an AI app or the API started (``generation_rules`` has the model schedule last, and
``generation_placing`` queues after the draws).
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Collection, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import ScheduleAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.click_gate import placing_actions, places

#: Schedule ops that change what the post is, not when it goes.
_CHANGES = ("set_accounts", "set_settings", "use_shared_text", "fix_issues")


def _changes(action: dict, ref: str) -> bool:
    """``action`` changes the post ``ref`` ("$N") names."""
    if ref not in [str(r).strip() for r in [*(action.get("targets") or []), action.get("target") or ""]]:
        return False
    kind, op = action.get("kind"), action.get("op")
    return kind in ("edit", "thread", "image", "backdrop") or (kind == "media" and op != "save_to_library") or (
        kind == "schedule" and op in _CHANGES)


def plan(state: Any, actions: list, raw: list[dict], held: Collection[int]) -> dict[int, int]:
    """``{create number: the number of the action its scheduling runs after}`` (1-based) for the creates that wait;
    ``held``: the actions the turn does not run as they are."""
    from app.agents.generation_turn import generation_id
    from app.agents.graph.pipeline.carousel import mcp_run

    if mcp_run(state) or generation_id(state) is not None:
        return {}
    out: dict[int, int] = {}
    for n, action in enumerate(actions, 1):
        if n in held or not places(action) or (action.slides and action.slide_media != "text"):
            continue
        after = max((k for k, later in enumerate(raw, 1) if k > n and _changes(later, f"${n}")), default=0)
        if after or action.image is not None:
            out[n] = after or n
    return out


def sent_later(state: Any, n: int, action: Any, raw: list[dict]) -> bool:
    """A create with no ``place`` whose post a later schedule or publish of the call names: its reply says where the
    post goes, never "when you schedule" above "Scheduled post 1". Not in a chat whose new posts are saved by default."""
    from app.services.studio_placement import PLACEMENT_DEFAULT_KEY

    if action.kind != "create" or action.place is not None or state.get(PLACEMENT_DEFAULT_KEY):
        return False
    return any(f"${n}" in [*(a.get("targets") or []), a.get("target")] and (
        a.get("kind") == "publish" or a.get("kind") == "schedule" and a.get("op") in ("schedule", "next_slot"))
        for a in raw[n:])


def new_posts(state: Any, post_ids: list[str]) -> list[str]:
    """The create's posts as refs, in the board's order: a time each goes to them as the user reads them."""
    board = [str(p.get("id")) for p in state.get("posts") or [] if isinstance(p, dict)]
    return [f"id:{pid}" for pid in sorted(post_ids, key=lambda pid: board.index(pid) if pid in board else len(board))]


def step(refs: list[str]) -> dict:
    """The step as the batch's action: what the executor reads of any schedule (its posts, what it waits on)."""
    return {"kind": "schedule", "op": "schedule", "targets": refs}


async def run(ctx: Any, create: dict, refs: list[str], kept: list[str]) -> AsyncIterator[Union[Event, ActionResult]]:
    """Schedule the posts ``refs`` as ``create``'s ``place`` says, those in ``kept`` alone, each at its own time; a
    post past the times named is asked its time."""
    from app.agents.action_settings import set_named_zone
    from app.agents.graph.agent_v2.calendar_adapters import run_schedule_plan, schedule_ops
    from app.agents.graph.agent_v2.refs import resolve

    wanted = placing_actions(create, [ref[3:] for ref in refs])
    timed = {ref for one in wanted for ref in one["targets"]}
    wanted += [step([ref]) for ref in refs if ref not in timed]
    zone = str((create.get("place") or {}).get("at_zone") or "").strip()
    if zone:
        set_named_zone(ctx.state, zone)  # the reply tells its time there too
    ops: list[dict] = []
    for one in wanted:
        if targets := [ref for ref in one["targets"] if ref in kept]:
            action = ScheduleAction.model_validate({**one, "targets": targets})
            ops += schedule_ops(action, await resolve(ctx.state, targets, {}, on_board=False))
    async for item in run_schedule_plan(ctx, ops, []):
        yield item


__all__ = ["new_posts", "plan", "run", "sent_later", "step"]
