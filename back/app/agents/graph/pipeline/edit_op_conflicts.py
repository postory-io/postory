"""Reject concurrent content edits that would overwrite the same pending update."""

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional

from app.agents.graph.pipeline.edit_briefs import CONTENT_EDIT_OPS
from app.agents.graph.pipeline.schemas import EditOperation

logger = logging.getLogger("app.agents.graph.pipeline.edits")

#: Ops that stage ``_pending_update:<post_id>``: the writer's, and a dictated text.
STAGING_OPS = CONTENT_EDIT_OPS | {"replace"}


def _scope_key(op: EditOperation) -> Optional[str]:
    """What an op's text is: None for the shared text, else the accounts or network it names."""
    return getattr(op, "connection_ids", "") or getattr(op, "network", "") or None


def _split_conflicting_ops(
    operations: list[EditOperation],
) -> tuple[list[tuple[int, EditOperation]], list[dict[str, Any]]]:
    """Keep ONE content edit (polish/rewrite/replace) per post and scope; report the rest as failed.

    All ops run concurrently under ``asyncio.gather`` and a content edit stages
    ``_pending_update:<post_id>``, so two of them on the same post overwrite each
    other: the loser's instruction vanishes while the summary still counts it as
    updated. This holds across the two ops as much as within one — a polish and a
    rewrite of the same post collide exactly the same way. Translations are exempt
    — they persist NEW posts, so any number of them on one post can run in parallel
    without colliding.

    One version each is not a collision: "make the LinkedIn
    version longer and the Threads one shorter" names two networks (``EditOperation.network``),
    "shorter, and set the Threads text to: …" the shared text and one network, "just for @a" an
    account (``connection_ids``); each edits its own text, and :func:`run_in_post_order` runs a
    post's ops one after another — the shared text first — so each staging merges onto the last.
    Two ops on the same scope still collide.

    Returns (ops_to_run as (original_index, op), rejected results).
    """
    runnable: list[tuple[int, EditOperation]] = []
    rejected: list[dict[str, Any]] = []
    seen: dict[str, set[Optional[str]]] = {}
    for index, op in enumerate(operations):
        if op.op in STAGING_OPS:
            network = _scope_key(op)
            taken = seen.setdefault(op.post_id, set())
            if network in taken:
                logger.warning(
                    f"[GRAPH:edit] duplicate content edit ({op.op}) on post {op.post_id} — rejected "
                    "(concurrent same-post updates would overwrite each other)"
                )
                rejected.append({
                    "success": False,
                    "reason": (
                        f"post {op.post_id} got more than one change in one request — "
                        "only the first was applied."
                    ),
                })
                continue
            taken.add(network)
        runnable.append((index, op))
    return runnable, rejected


async def run_in_post_order(
    runnable: list[tuple[int, EditOperation]], run: Callable[[int, EditOperation], Awaitable[dict]],
) -> list[dict]:
    """``run`` over ``runnable``, results in its order: posts in parallel, a post's own
    content ops one after another — an edit of the shared text first (it stages the post
    whole), then each network's or account's own version, merged onto it (the
    old main-network-first order pinned the other networks on the main edit's text)."""
    groups: dict[str, list[int]] = {}
    for position, (_index, op) in enumerate(runnable):
        key = op.post_id if op.op in STAGING_OPS else f"#{position}"
        groups.setdefault(key, []).append(position)
    results: list[Optional[dict]] = [None] * len(runnable)

    async def chain(positions: list[int]) -> None:
        ordered = sorted(positions, key=lambda p: (_scope_key(runnable[p][1]) is not None, p))
        for position in ordered:
            results[position] = await run(*runnable[position])

    await asyncio.gather(*[chain(positions) for positions in groups.values()])
    return [r or {"success": False, "reason": "something went wrong while editing the post."} for r in results]
