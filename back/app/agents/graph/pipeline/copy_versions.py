"""A copy made for another network fits it (tester1).

"Duplicate post 1 for LinkedIn" put the copy on LinkedIn (``MoreOps.op_duplicate``,
``studio_post_ops.retarget``) with the X post's words. Here the copy's text is rewritten
as that network's version — the writer every extra account's version comes from
(``versions.build_versions``: its brief, the network's limit and writing notes, a thread
joined where the network takes none) — and written onto the copy's draft
(``edit_drafts.write_saved_drafts``). Same network as the source: nothing to rewrite.

A copy alone is a free turn, its rewrite too. One in a turn that owes its message is billed as a version, so it is
reserved first: short of credits the copy keeps the source's words, fitted by code, and the reply
says why.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

COPY_REFUSED_LINE = "I didn't rewrite the copy for its network, so it keeps the original's words."


def _accounts(state: Any, ids: list[str]) -> list[tuple[str, str, dict]]:
    """``(id, platform, context)`` of each account the user owns, in order (worker thread)."""
    from uuid import UUID

    from app.agents.graph.pipeline.destination_account import _load_context
    from app.agents.shared.networks import canonical_platform
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection

    db = SessionLocal()
    try:
        rows = {str(c.id): c for c in db.query(SocialConnection).filter(
            SocialConnection.id.in_([UUID(str(i)) for i in ids])).all()}
    finally:
        db.close()
    return [(i, canonical_platform(rows[i].platform), _load_context(state, i)) for i in ids if i in rows]


async def fit_copies(ctx: Any, state: Any, results: list[dict]) -> str:
    """Each retargeted copy's text as its new network's version (module docstring); the line the reply owes of
    a rewrite the credits did not cover, else ""."""
    from app.agents.graph.pipeline.edit_drafts import write_saved_drafts
    from app.agents.graph.pipeline.edit_versions import _writer_slug
    from app.agents.graph.pipeline.network_titles import title_keys
    from app.agents.graph.pipeline.post_format_rules import version_format
    from app.agents.graph.pipeline.versions import _model_writer, account_instructions, build_versions, version_count
    from app.agents.shared.networks import join_parts
    from app.services import turn_credits
    from app.services.post_variants import PARTS_OVERRIDE_KEY
    from app.services.sessions.accounts import NETWORK_VERSIONS_KEY

    board, fitted, refused = {str(p.get("id")): p for p in state.get("posts") or []}, 0, ""
    # Each copy is judged as the turn stood before the copies: in a free turn a first copy's versions never
    # make the next copy owe the message.
    owes = turn_credits.owes_message()
    for r in results:
        params, post = r.get("params") or {}, None
        if r.get("code") == "duplicated" and params.get("retargeted") and params.get("source_account"):
            post = board.get(str(r.get("session_post_id")))
        target = (r.get("connection_ids") or [None])[0]
        if post is None or not target:
            continue
        accounts = await asyncio.to_thread(_accounts, state, [str(params["source_account"]), str(target)])
        slug = await asyncio.to_thread(_writer_slug, state, post) if len(accounts) == 2 else None
        if not slug or accounts[0][1] == accounts[1][1]:
            continue
        card, format_limit = version_format(
            state, [[p for p in post.get("parts") or [] if p] or [post.get("post") or ""]], accounts[0][1])
        source = {**post, "per_connection_settings": {}}
        hold: Any = turn_credits.Hold()
        if owes and (count := version_count(source, accounts, account_only=account_instructions(state, shared=False))):
            hold = await turn_credits.reserve({}, versions=count)
        paid = isinstance(hold, turn_credits.Hold)
        refused = refused if paid else f"{COPY_REFUSED_LINE} {turn_credits.refusal_line(hold)}"
        try:
            outcome = await build_versions(
                source, accounts, write=_model_writer(ctx, slug), adapt=paid,
                run_id=f"copy{post['id']}-version", instructions=account_instructions(state),
                account_only=account_instructions(state, shared=False),
                request=str(state.get("_turn_message") or ""), card=card, format_limit=format_limit)
            turn_credits.add_versions(outcome.charged)
        finally:
            if paid:
                hold.release()
        entry = outcome.settings.get(str(target)) or {}
        titled = {k: v for k, v in entry.items() if k in title_keys(accounts[1][1])}
        if titled:  # a copy for a network whose post carries a title gets its version's
            settings = dict(post.get("per_connection_settings") or {})
            post["per_connection_settings"] = {**settings, str(target): {**(settings.get(str(target)) or {}), **titled}}
        parts = entry.get(PARTS_OVERRIDE_KEY)
        if not parts:
            if titled:
                post["updated_at"] = datetime.now(timezone.utc).isoformat()
                fitted += 1
            continue
        post.update(post=join_parts(parts) if len(parts) == 1 else parts[0], parts=parts if len(parts) > 1 else None,
                    is_thread=len(parts) > 1, updated_at=datetime.now(timezone.utc).isoformat())
        state[NETWORK_VERSIONS_KEY] = int(state.get(NETWORK_VERSIONS_KEY) or 0) + outcome.charged
        fitted += 1
    if fitted:
        state["posts"] = list(board.values())  # re-assigned: the delta carries it
        await write_saved_drafts(state)  # onto the copy's draft (behind its saved revision now)
        logger.info("[GRAPH:schedule] %d copy(ies) rewritten for their network", fitted)
    return refused


__all__ = ["fit_copies"]
