"""One post saved to drafts for several accounts is one save.

"Save it as a draft for @alice and @alice.bsky.social": the manage planner emits one
``save_to_drafts`` op per account. Each op saved the SAME draft, re-pointing it, so the
draft ended on the last account while the reply named every one. The ops of one post_id
are merged here before the save into a :class:`MergedSave`, saved once on the union of
the accounts they name (:func:`op_accounts.save_on_named_accounts`). A single op, a text
save (no post_id) and every other action pass through unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence


@dataclass(frozen=True)
class MergedSave:
    """Several ``save_to_drafts`` ops of one post, saved as one."""

    ops: tuple
    action: str = "save_to_drafts"
    list: str = "board"

    @property
    def post_id(self) -> str:
        return self.ops[0].post_id


def merge_draft_saves(ops: Sequence[Any]) -> list[Any]:
    """``ops`` with every post's several ``save_to_drafts`` folded into one :class:`MergedSave`
    at the first one's place; the rest in their order."""
    saves: dict[str, list[Any]] = {}
    for op in ops:
        if op.action == "save_to_drafts" and op.post_id:
            saves.setdefault(op.post_id, []).append(op)
    out: list[Any] = []
    for op in ops:
        group = saves.get(op.post_id) if op.action == "save_to_drafts" and op.post_id else None
        if not group or len(group) == 1:
            out.append(op)
        elif op is group[0]:
            out.append(MergedSave(tuple(group)))
    return out


async def save_draft_op(state: Any, op: Any) -> dict:
    """Run a save op: a merged one on every account its ops name, else the one it names."""
    from app.agents.graph.pipeline.op_accounts import save_on_named_account, save_on_named_accounts

    if isinstance(op, MergedSave):
        return await save_on_named_accounts(state, op.ops)
    return await save_on_named_account(state, op)
