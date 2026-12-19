"""A part the thread planner writes has single spaces where the user's parts had them.

QA's "merge parts 4 and 5" (run, GPT-6 Luna) saved the merged part as "schedule?  I'm
curious": the planner writes a merge as an ``edit`` with the whole joined text plus a
``remove``, and its join held two spaces. Code never joins the parts, so the planner's text is
cleaned before it applies: in every ``add`` or ``edit`` text, a run of 2+ spaces between two
non-space characters becomes one, and a leading run of spaces goes. A run the user wrote
themselves stays: one whose span (the non-space characters on each side and the spaces) is in
one of that post's parts as it stands, or a leading run the edited part starts with
(``thread_kept_words`` keeps the user's spacing). Characters only, never words;
newlines and tabs are never touched, so paragraphs stay as written.
"""

from __future__ import annotations

import re
from typing import Any

from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.thread_their_words import is_theirs
from app.agents.tools.post_core import current_parts, get_post_by_id

# The non-space characters on each side of an inner run of 2+ spaces, and the run.
_INNER_RUN = re.compile(r"(\S+)( {2,})(?=(\S+))")
_LEADING = re.compile(r"^ +")


def single_spaced(text: str, parts: list[str], part: str = "") -> str:
    """``text`` with each run of 2+ spaces between non-space characters made one space, and
    its leading spaces dropped, unless the user's ``parts`` hold that run in the same span
    (``part``: the part an edit replaces, whose own leading spaces are kept)."""
    def inner(match: re.Match[str]) -> str:
        left, run, right = match.group(1), match.group(2), match.group(3)
        if any(f"{left}{run}{right}" in user_part for user_part in parts):
            return match.group(0)
        return f"{left} "

    cleaned = _INNER_RUN.sub(inner, text)
    leading = _LEADING.match(cleaned)
    if leading and not part.startswith(leading.group(0)):
        cleaned = cleaned[leading.end():]
    return cleaned


def single_spaced_plan(state: Any, plan: ThreadEditPlan) -> ThreadEditPlan:
    """The plan with every ``add`` and ``edit`` text single-spaced against its post's parts."""
    posts = list(state.get("posts") or [])
    operations = []
    changed = False
    for op in plan.operations:
        post = get_post_by_id(posts, op.post_id) if op.action in ("add", "edit") and op.content else None
        if post is None or is_theirs(state, op):  # their spacing too
            operations.append(op)
            continue
        parts = current_parts(post)
        part = parts[op.index - 1] if op.action == "edit" and 1 <= op.index <= len(parts) else ""
        content = single_spaced(op.content, parts, part)
        changed = changed or content != op.content
        operations.append(op.model_copy(update={"content": content}) if content != op.content else op)
    return plan.model_copy(update={"operations": operations}) if changed else plan
