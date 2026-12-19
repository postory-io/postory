"""A post whose text code made, saved: a thread fitted to its hard per-part cap, the user's
own text kept whole.

Cut out of ``post_runs`` on the 500-line rule: what the writer loop saves when
the parts come from code rather than a writer's accepted attempt — the attempt
closest to fitting split where it breaks, or the user's own text kept word for
word (``kept_words``) — and how far an attempt runs over the cap, which picks the
closest one.
"""

import logging
from typing import Any, Optional

from google.adk.agents.context import Context

from app.agents.graph.pipeline.held_text import kept_over, mark_said
from app.agents.graph.pipeline.schemas import NormalizedPlan, WriterOutput
from app.agents.graph.pipeline.thread_fit import fit_note, split_to_fit
from app.agents.graph.pipeline.turn_notes import shortfall_of
from app.agents.graph.pipeline.writers import written_slug
from app.agents.tools.post_core import check_char_violation, persist_new_post

logger = logging.getLogger(__name__)


def cap_overflow(norm: NormalizedPlan, out: WriterOutput) -> int:
    """How many characters, summed over its parts, ``out`` runs past the hard cap."""
    from app.agents.graph.pipeline.post_runs import _saved_output  # post_runs imports this module

    content, parts = _saved_output(norm, out)
    return sum(
        (check_char_violation(text, norm.char_limit or 0, norm.content_platform) or {}).get("over_by", 0)
        for text in (parts or [content])
    )


def split_thread(
    ctx: Context, slug: str, norm: NormalizedPlan, index: int, out: Optional[WriterOutput],
) -> Optional[dict[str, Any]]:
    """Save the thread closest to fitting with its long parts split to the cap:
    every item kept, the reply says what differs. None when it cannot be split."""
    if out is None or norm.char_limit is None:
        return None
    from app.agents.graph.pipeline.post_runs import _saved_output  # post_runs imports this module

    content, parts = _saved_output(norm, out)
    fitted = split_to_fit(parts or [content], norm.char_limit, norm.content_platform)
    if not fitted or len(fitted) < 2:
        return None
    logger.warning(
        f"[GRAPH:dispatch] post {index}: every attempt ran over {norm.char_limit} per part — "
        f"saved split to fit ({len(parts or [content])} -> {len(fitted)} parts)"
    )
    return save_parts(ctx, slug, norm, index, fitted, out, split=True)


def save_parts(
    ctx: Context, slug: str, norm: NormalizedPlan, index: int, parts: list[str],
    out: Optional[WriterOutput], split: bool,
) -> dict[str, Any]:
    """Save a thread fitted to the cap by code; its note says what differs from the request.

    ``out`` None: the parts are the user's own text kept word for word, in the
    language they wrote it in — not the plan's (an account's or an earlier turn's),
    so no language is stamped and the result is marked ``own_text``: the reply names
    no language that did not write it.
    """
    from app.agents.graph.pipeline.post_runs import _written_language  # post_runs imports this module

    post = persist_new_post(
        ctx.state, parts[0], parts, written_slug(out, slug),
        requested_char_limit=norm.plan.user_char_limit,
        planned_ordinal=index,
        content_platform=norm.content_platform,
        language=_written_language(norm, out) if out is not None else None,
        slot=norm.replace_slot,
    )
    note = fit_note(norm.thread_parts, len(parts), norm.char_limit or 0, split, norm.keep_wording)
    if out is None:
        return {"success": True, "post_id": post["id"], "fit_note": note, "own_text": True}
    return {"success": True, "post_id": post["id"], "fit_note": note, **shortfall_of(out)}


def save_whole(ctx: Context, slug: str, norm: NormalizedPlan, index: int) -> dict[str, Any]:
    """Save the user's own text as one post exactly as written (``kept_words.keeps_whole``); past its network's limit
    its note says where it is held. No writer, so no language is stamped (:func:`save_parts`)."""
    text = norm.plan.source_text.strip()
    post = persist_new_post(
        ctx.state, text, None, written_slug(None, slug),
        requested_char_limit=norm.plan.user_char_limit,
        planned_ordinal=index,
        content_platform=norm.content_platform,
        slot=norm.replace_slot,
    )
    note, held = kept_over(ctx.state, norm, text)
    mark_said(ctx.state, post["id"], held)
    return {"success": True, "post_id": post["id"], "own_text": True, **({"fit_note": note} if note else {})}
