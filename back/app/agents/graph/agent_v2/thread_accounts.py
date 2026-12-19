"""The accounts a ``thread`` action's post goes to, judged before its batch runs (``validate.check_thread``):
as the batch's earlier ``set_accounts`` leave it, whether its network takes threads, and whether a thread for
the networks the user named also reaches one that takes none. Typed fields, the board and the registry alone decide.
"""

from __future__ import annotations

from typing import Any


def with_accounts_set(state: Any, post: dict, earlier: list) -> Any:
    """``state`` as the board post's earlier ``set_accounts`` in the batch leave its accounts (a copy; ``state`` itself
    with none): resolved by the code the op runs (``accounts_plan.post_after``), read from typed actions alone."""
    from app.agents.graph.agent_v2.actions import ScheduleAction
    from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
    from app.agents.graph.agent_v2.refs import Targets, pin_ref
    from app.agents.graph.pipeline.accounts_plan import post_after
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp

    post_id = str(post.get("id"))
    view = state
    for action in earlier:
        if not (isinstance(action, ScheduleAction) and action.op == "set_accounts"
                and f"id:{post_id}" in [pin_ref(state, ref) for ref in action.targets]):
            continue
        ops = [ScheduleOp.model_validate(op) for op in schedule_ops(action, Targets(board=[post_id]))]
        post = post_after(view, ops, post)
        plain = view.to_dict() if hasattr(view, "to_dict") else dict(view)
        view = {**plain, "posts": [post if str(p.get("id")) == post_id else p for p in plain.get("posts") or []]}
    return view


def no_threads(state: Any, n: int, action: Any, post_id: str, planned: list[dict]) -> list[dict]:
    """``no_threads`` when the plan adds parts to a post whose network takes none: the refusal ``thread_apply`` would
    give (``network_rules.no_thread_refusal``), before anything of the batch runs — an account change alone was left
    on the post."""
    from app.agents.graph.agent_v2.validate import error
    from app.agents.graph.agent_v2.edit_adapters import plan_of
    from app.agents.graph.pipeline.network_rules import no_thread_platform, no_thread_refusal
    from app.agents.shared.networks import network_name
    from app.agents.tools.post_core import get_post_by_id

    if not no_thread_refusal(state, plan_of(action, post_id, planned)):
        return []
    post = get_post_by_id(list(state.get("posts") or []), post_id)
    return [error(n, "target", "no_threads", network=network_name(no_thread_platform(state, post)))]


def not_for_all(state: Any, view: Any, n: int, action: Any, post_id: str, parts: int,
                planned: list[dict]) -> list[dict]:
    """``not_for_all`` when a single post becomes a thread for the networks the user named (``networks``) and
    it stays on an account whose network takes no threads and was not named: only its
    first part would go out there. The batch's own ``set_accounts`` that changes the post's accounts is the agent's
    answer, so none is asked again. No network named: the thread runs and part 1 goes out there."""
    from app.agents.graph.agent_v2.validate import error
    from app.agents.graph.pipeline.accounts_plan import account_networks
    from app.agents.shared.networks import canonical_platform, destination_platforms, network_name
    from app.agents.tools.post_core import get_post_by_id
    from app.agents.tools.post_limits import card_account_ids
    from app.services.post_variants import takes_parts

    named = {canonical_platform(x) for x in action.networks} & set(destination_platforms())
    if not named or parts > 1 or not any(op["action"] == "add" for op in planned):
        return []
    before, after = ([str(c) for c in card_account_ids(s, get_post_by_id(list(s.get("posts") or []), post_id))]
                     for s in (state, view))
    if set(before) != set(after):
        return []
    nets = account_networks(view)
    others = list(dict.fromkeys(network_name(nets[c]) for c in after
                                if nets.get(c) and nets[c] not in named and not takes_parts(nets[c])))
    return [error(n, "networks", "not_for_all", networks=others)] if others else []
