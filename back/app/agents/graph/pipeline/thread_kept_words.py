"""A thread edit keeps every word of the user's thread unless they ask to change its wording.

QA: "use the web and add the GitHub link for each plugin" on a draft thread took the
thread-edit path, and the planner (who writes every edited part in full) also fixed the
user's own typos ("docsin" -> "docs in", "browsr" -> "browser") under "Updated!". r3 checked
only when the planner flagged an add-only request, and a missed flag (1 of 4 QA runs) let
the fix through silently. So the check is default-on: the planner says when the user asks
to change wording (``ThreadEditPlan.rewrites_wording``), or names a per-part character
limit; every other edit keeps the words of the parts it does not remove. Code compares the
user's own parts, a fixed input, with what the plan would leave (``kept_words``), never the
planner's prose. A plan that drops some is re-planned once with them named; one that still
does leaves that post as the user wrote it, and the reply says so.

A per-part character limit is no wording ask: "make each part under 200" on a
thread whose parts all fit fixed their typos. Only the parts it covers that are over it
may lose words (``thread_caps.cut_parts``); an edit rewording any other part is dropped
in the cap step (``thread_caps.drop_noop_edits``), so a thread that fits is answered
"already fits" and left as written.
"""

from __future__ import annotations

from typing import Any, Optional

from app.agents.graph.pipeline import thread_caps
from app.agents.graph.pipeline.kept_words import missing_words
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.thread_their_words import THEIR_PARTS_KEY, their_parts  # noqa: F401 — read here too
from app.agents.tools.post_core import current_parts

# Changed words listed back to the planner, at most.
_LISTED = 12


def _parts_after(parts: list[str], ops: list[Any], cut: set[int]) -> tuple[list[str], list[str]]:
    """The post's parts whose words the plan must keep (not removed, not ``cut`` to a cap),
    and its parts once ``ops`` ran: edits in place, removed parts gone, added appended
    (their order does not matter: words are compared as a multiset)."""
    planned: list[Optional[str]] = list(parts)
    kept: list[Optional[str]] = [None if index in cut else part for index, part in enumerate(parts, 1)]
    added: list[str] = []
    for op in ops:
        if op.action == "edit" and 1 <= op.index <= len(planned):
            planned[op.index - 1] = op.content or ""
        elif op.action == "remove" and 1 <= op.index <= len(planned):
            planned[op.index - 1] = None
            kept[op.index - 1] = None
        elif op.action == "add":
            added.append(op.content or "")
    return ([part for part in kept if part is not None],
            [part for part in planned if part is not None] + added)


def changed_words(state: Any, plan: ThreadEditPlan,
                  theirs: Optional[dict[str, list[int]]] = None) -> dict[str, list[str]]:
    """Per post id, the user's words the plan's edits would lose (each occurrence counted).

    Empty when the user asks to change wording (``rewrites_wording``). Under a per-part
    cap only the parts it cuts may lose words, and what the cap step drops is not counted.
    A removed part is the user's structural ask, so its words are not counted; a split,
    merge or reorder keeps every word and passes. A number alone ("5", an item's "3") is
    not counted either: adding, cutting or moving items updates a count or renumbers them.

    ``theirs``: ``{post id: [part numbers]}`` whose new text the user's ask fixes (their own words, a piece changed in
    place); None reads ``thread_their_words.their_parts`` (the apply step's), a chat v2 check passes them
    (``validate``)."""
    if theirs is None:
        theirs = their_parts(state, plan)
    if plan.rewrites_wording:
        return {}
    plan = thread_caps.drop_noop_edits(state, plan)
    posts = {p.get("id"): current_parts(p) for p in state.get("posts") or [] if p.get("id")}
    changed: dict[str, list[str]] = {}
    edited = dict.fromkeys(op.post_id for op in plan.operations if op.action == "edit")
    for post_id in edited:
        parts = posts.get(post_id)
        if parts is None:
            continue
        exempt = set(theirs.get(post_id) or [])
        kept, planned = _parts_after(parts, [op for op in plan.operations if op.post_id == post_id],
                                     set(thread_caps.cut_parts(state, plan, post_id, parts)) | exempt)
        missing = [w for w in missing_words("\n".join(kept), planned) if not w.isdigit()]
        if missing:
            changed[post_id] = missing
    return changed


def kept_words_feedback(changed: dict[str, list[str]]) -> str:
    """The re-plan's instruction, naming the user's words the last plan changed."""
    words = list(dict.fromkeys(w for missing in changed.values() for w in missing))[:_LISTED]
    return (
        "\n\n## Re-plan: the user's own words\n"
        f"Your plan changes words of the user's parts ({', '.join(words)}) with "
        "rewrites_wording=false. Read the User message again. If it asks to change the wording "
        "of existing parts (rewrite, rephrase, shorten, fix typos or grammar, translate, change "
        "the tone), set rewrites_wording=true and plan that. A maximum length alone is no "
        "wording change: cut only the parts over it. Otherwise copy every existing part "
        "exactly as it is — typos, spacing and punctuation included — and change only what "
        "was asked. A part whose WHOLE new text the User message itself gives is copied from it "
        "exactly, with their_words=true on its operation."
    )


def keep_changed_posts(plan: ThreadEditPlan, changed: dict[str, list[str]]) -> ThreadEditPlan:
    """The plan without its operations on posts whose words it still changes."""
    if not changed:
        return plan
    kept = [op for op in plan.operations if op.post_id not in changed]
    return plan.model_copy(update={"operations": kept})


KEPT_AS_WRITTEN = (
    "Your thread is unchanged: this edit kept changing words you did not ask to change, so "
    "nothing was applied. Try again, name the exact lines to add, or give a part's "
    "whole new text in quotes."
)
KEPT_SOME_AS_WRITTEN = (
    "One thread was left as it was: the edit kept changing words you did not ask to change there."
)
