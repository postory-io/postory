"""A numbered thread stays numbered after a remove, add or reorder.

"remove part 4" of a thread whose parts read hook, "1.", "2.", "3.", "4." left 1, 2, 4.
Round 1 had the planner flag the thread numbered and write the renumbering edits itself:
QA found it unreliable and harmful. The flag was missed ("remove part 4": no re-plan), the
edits were written in post-reorder positions but ran on the original indices ("swap parts
4 and 5" undid the swap under "Updated!"), and they disturbed other words (the kept-words
guard refused "add a part after part 2").

So the renumbering runs AFTER the structural ops applied, on the thread as it now stands:
one small model call is given the parts in order and returns each part whose list numbers
or "n/N" counters must change, with only those changed. Code never reads or rewrites a
number (the model reads the text); it accepts a part's new text only when
nothing but digits changed — the same word multiset as the part, digits aside (the
kept-words check), and every other character identical — and leaves any other part as it
is. Accepted texts are applied as edits under the turn's ``turn_stamp`` (one undo for the
whole turn), with no second charge. A thread with no numbering comes back unchanged; a
failed call keeps the structural result (fail open).

Round 3: the model's index is not trusted. QA's "remove part 4" on hook, 1.–4. got back
index 3 with "3. Loom" (the list number, not the part, the hook being part 1); the check
rightly refused it against "3. Slack" and "4. Loom" stayed. Each returned text now goes to
the one part it differs from by digits only (``match_parts``); the index only breaks a tie
when several parts match; a text matching no part, or only parts already taken, is dropped.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Sequence

from google.adk.agents import Agent
from google.adk.agents.context import Context
from google.adk.workflow import RetryConfig
from pydantic import BaseModel, Field

from app.agents.graph.pipeline.kept_words import missing_words
from app.agents.graph.pipeline.plans import coerce_plan
from app.agents.model_config import fast_model
from app.agents.shared.constants import NO_REPLAN_KEY, scoped_run_id
from app.agents.shared.event_authors import THREAD_RENUMBER_NAME
from app.agents.tools.post_core import current_parts, get_post_by_id, thread_edit_part_core

logger = logging.getLogger(__name__)

_DIGITS = re.compile(r"\d+")

RENUMBER_INSTRUCTION = """You keep a thread's numbering in sequence. The user has just removed,
added or reordered parts of this thread; its parts are shown below in their NEW order, the
order the user wants: it is final, never undo or change it.

If the parts (or list items inside them) carry list numbers ("1.", "2)", "#3", "Tip 4") or
counters ("1/5", "(2/5)") that no longer run in sequence in this order, return each part whose
numbers must change: its index (as shown) and ITS OWN text — the text shown under that index —
with ONLY its numbers changed so they count up in this order (and a total such as "/5" matches
the new number of parts). Never move text from one part to another: after a swap shown as
"--- part 4 --- 4. Loom" and "--- part 5 --- 3. Slack", part 4 becomes "3. Loom" and part 5
"4. Slack". Every other character stays exactly as it is — words, typos, spacing, emoji,
punctuation, line breaks. A part with no number, or whose number is already right, is left
out. A thread with no numbering, or a User request that asks to keep the numbers as they are:
return no parts."""


class RenumberedPart(BaseModel):
    index: int = Field(description="The part's 1-based index as shown (its new position).")
    content: str = Field(description="The part's full text with only its numbers changed.")


class ThreadRenumber(BaseModel):
    parts: list[RenumberedPart] = Field(
        default_factory=list, description="Only the parts whose numbers change; empty when none do.",
    )


def create_thread_renumberer() -> Agent:
    return Agent(
        name=THREAD_RENUMBER_NAME,
        model=fast_model(),
        mode="single_turn",
        description="Renumbers a thread's list numbers after parts moved.",
        instruction=RENUMBER_INSTRUCTION,
        output_schema=ThreadRenumber,
        retry_config=RetryConfig(max_attempts=2),
    )


def _payload(state: Any, parts: list[str]) -> str:
    shown = "\n\n".join(f"--- part {i} ---\n{part}" for i, part in enumerate(parts, 1))
    return (f"User request:\n{state.get('_turn_message', '')}\n\n"
            f"Thread parts in their new, final order ({len(parts)} parts):\n\n{shown}")


def only_numbers_changed(old: str, new: str) -> bool:
    """True when ``new`` is ``old`` with only digits changed: the kept-words check (no word
    lost or added, digits aside) and every non-digit character identical. Compares text as
    data; it never reads what a number means."""
    old, new = old.rstrip(), new.rstrip()
    if not new.strip() or new == old:
        return False
    words_kept = not [w for w in missing_words(old, [new]) if not w.isdigit()] and not [
        w for w in missing_words(new, [old]) if not w.isdigit()]
    return words_kept and _DIGITS.sub("", old) == _DIGITS.sub("", new)


def match_parts(parts: list[str], texts: list[RenumberedPart]) -> dict[int, str]:
    """Each returned text -> the 1-based index of the one current part it differs from by
    digits only; the model's index breaks a tie between several such parts. A text matching
    no part, several without its index among them, or a part an earlier text took is dropped."""
    taken: dict[int, str] = {}
    for item in texts:
        hits = [i for i, part in enumerate(parts, 1) if only_numbers_changed(part, item.content)]
        if len(hits) > 1:
            hits = [item.index] if item.index in hits else []
        if hits and hits[0] not in taken:
            taken[hits[0]] = item.content.rstrip()
    return taken


async def renumber_threads(ctx: Context, post_ids: list[str], turn_stamp: str, theirs: Sequence[str] = ()) -> None:
    """Renumber each post whose parts a remove, add or reorder shifted this turn, in place; a part that is one of
    ``theirs`` (the text the user gave for it) keeps its numbers."""
    for post_id in post_ids:
        try:
            await _renumber(ctx, post_id, turn_stamp, theirs)
        except Exception:
            logger.exception(f"[GRAPH:thread] renumber of {post_id} failed: the structural edit stands")


async def _renumber(ctx: Context, post_id: str, turn_stamp: str, theirs: Sequence[str]) -> None:
    state = ctx.state
    post = get_post_by_id(list(state.get("posts") or []), post_id)
    if not post:
        return
    parts = list(current_parts(post))
    if state.get(NO_REPLAN_KEY):  # a chat v2 action: no hidden model pass, the parts left as they are
        logger.info(f"[GRAPH:thread] renumber of {post_id} skipped (no re-plan)")
        return
    run_id = scoped_run_id(state, "thread-renumber")
    out = coerce_plan(await ctx.run_node(
        create_thread_renumberer(), _payload(state, parts),
        run_id=run_id, override_isolation_scope=run_id,
    ), ThreadRenumber)
    if out is None:
        logger.warning(f"[GRAPH:thread] renumber of {post_id}: unparseable output, left as is")
        return
    matched = {i: text for i, text in match_parts(parts, out.parts).items() if parts[i - 1] not in theirs}
    failed = []
    for index, content in matched.items():
        result = thread_edit_part_core(state, post_id, index, content, turn_stamp=turn_stamp)
        if not result.get("success"):
            failed.append(index)
            logger.warning(f"[GRAPH:thread] renumber of {post_id} part {index}: {result.get('error')}")
    dropped = len(out.parts) - len(matched)
    if dropped or failed:
        logger.warning(f"[GRAPH:thread] renumber of {post_id}: {dropped} of {len(out.parts)} texts matched "
                       f"no part of their own (claimed {[p.index for p in out.parts]}), parts {failed} failed; "
                       "the rest left as they are")
