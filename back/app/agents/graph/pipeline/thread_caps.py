"""The per-part length a thread plan must meet, measured before anything is applied.

The thread planner writes every part's text itself, in one shot. A part over the
platform's per-part limit used to fail at apply ("exceeds the 280-character
per-part limit") with nothing changed and nothing re-planned, and a cap the user
asked for ("make it up to 280 characters", "each part 200") was not checked at
all. ``thread_apply_node`` now measures each plan here and
re-plans with this module's feedback until it fits; only then does it apply.

A plan is measured, as the platform counts (``thread_part_length``: X weighs a
link 23), against:
- the platform's per-part limit, for every text it writes;
- the cap the user asked for this turn (``ThreadEditPlan.char_limit``, kept only
  when its quote is this turn's words holding its number), capped too by the
  platform's limit, for every in-scope part it leaves standing;
- a platform named this turn, for every part of a post it changes.
What is in scope is the planner's read (``char_limit_parts``,
``char_limit_post_ids``), never words in the message.
"""

from dataclasses import dataclass
from typing import Any, Optional

from app.agents.graph.pipeline.kept_words import missing_words
from app.agents.graph.pipeline.planner import char_limit_quoted
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.thread_their_words import is_theirs
from app.agents.graph.pipeline.unchanged_edit import unchanged_result, unchanged_summary
from app.agents.shared.constants import NO_REPLAN_KEY
from app.agents.shared.networks import network_name, provider_of
from app.agents.tools.post_limits import counting_note
from app.agents.tools.thread_limits import (
    thread_counting_platform,
    thread_part_cap,
    thread_part_length,
)
from app.agents.tools.post_core import current_parts

# Plans the planner gets for one turn: the first and two re-plans with feedback.
MAX_PLAN_ATTEMPTS = 3

def _name(platform: Optional[str]) -> str:
    """The network's name in a sentence, from the registry."""
    return network_name(platform, "This platform")


@dataclass(frozen=True)
class CapScope:
    """The cap the user asked for this turn and what it covers (empty = all)."""

    limit: int
    parts: tuple[int, ...] = ()
    post_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Violation:
    """One part a plan leaves over its cap."""

    post_id: str
    part: Optional[int]  # 1-based, in the thread the planner saw; None = a part it adds
    length: int
    cap: int
    requested: bool  # the user's cap (True) or the platform's limit (False)
    platform: Optional[str]  # the platform whose limit it is
    counted_as: Optional[str]  # whose counting rule measured it
    text: str
    written: bool  # the plan's own text (True) or the part as it stands (False)


def requested_scope(state: Any, plan: ThreadEditPlan) -> Optional[CapScope]:
    """The plan's cap, when its quote is this turn's words with its number."""
    if plan.char_limit is None or not char_limit_quoted(state, plan.char_limit, plan.char_limit_quote):
        return None
    if plan.length_counts != "post_characters":  # words, or one piece of a part: no cap on it
        return None
    return CapScope(plan.char_limit, tuple(plan.char_limit_parts), tuple(plan.char_limit_post_ids))


def scoped_posts(state: Any, scope: CapScope) -> list[dict]:
    """The posts the cap covers: the selected one; else the ones the planner named; else all. A chat v2 plan
    (``NO_REPLAN_KEY``) names its action's own post: that one alone, whichever is selected."""
    posts = [p for p in state.get("posts") or [] if p.get("id")]
    named = [p for p in posts if p["id"] in scope.post_ids]
    if state.get(NO_REPLAN_KEY) and scope.post_ids:
        return named
    selected = state.get("selected_post_id")
    if selected:
        return [p for p in posts if p["id"] == selected]
    return named or posts


def cut_parts(state: Any, plan: ThreadEditPlan, post_id: str, parts: list[str]) -> set[int]:
    """The 1-based parts of ``post_id`` the user's cap this turn may cut: those it covers
    that are over it, measured as ``cap_violations`` measures them. Empty with no cap."""
    scope = requested_scope(state, plan)
    if scope is None or post_id not in {p["id"] for p in scoped_posts(state, scope)}:
        return set()
    platform_cap, _ = thread_part_cap(state, post_id)
    cap = scope.limit if platform_cap is None else min(scope.limit, platform_cap)
    return {index for index, text in enumerate(parts, 1)
            if (not scope.parts or index in scope.parts) and thread_part_length(state, post_id, text) > cap}


def drop_noop_edits(state: Any, plan: ThreadEditPlan) -> ThreadEditPlan:
    """Edits that hand a part back as it stands are no edit: no version, no charge. Nor,
    under the user's cap, is an edit that changes the words of a part the cap does not cut:
    "make each part under 200" on a thread that fits fixed its typos. The cap
    governs whatever ``rewrites_wording`` says: the planner set it on a bare cap in 3 of 4
    local runs, and its own rule leaves parts within the cap without an op. Code compares
    the part's words, never the message. In a chat v2 plan an edit beside an op that removes or adds a part of
    the same post is one half of it (a merge, a split) and stays: dropped, a merge of two short parts lost the
    second part's text."""
    posts = {p.get("id"): current_parts(p) for p in state.get("posts") or []}
    capped = requested_scope(state, plan) is not None
    cut = {post_id: cut_parts(state, plan, post_id, parts) for post_id, parts in posts.items()} if capped else {}
    restructured = {op.post_id for op in plan.operations if op.action in ("remove", "add")} \
        if state.get(NO_REPLAN_KEY) else set()

    def noop(op: Any) -> bool:
        parts = posts.get(op.post_id)
        if not (op.action == "edit" and parts is not None and 1 <= op.index <= len(parts)):
            return False
        before, after = parts[op.index - 1], op.content or ""
        if after.rstrip() == before.rstrip():
            return True
        if is_theirs(state, op):  # the user gave this part's whole new text
            return False
        return capped and op.post_id not in restructured and op.index not in cut.get(op.post_id, set()) and any(
            not word.isdigit() for word in missing_words(before, [after]))

    kept = [op for op in plan.operations if not noop(op)]
    return plan if len(kept) == len(plan.operations) else plan.model_copy(update={"operations": kept})


def cap_violations(
    state: Any, plan: ThreadEditPlan, scope: Optional[CapScope], named_platform: Optional[str],
) -> list[Violation]:
    """Every part the plan would leave over its cap (empty: it fits)."""
    in_scope = {p["id"] for p in scoped_posts(state, scope)} if scope else set()
    touched = {op.post_id for op in plan.operations}
    found: list[Violation] = []
    for post in state.get("posts") or []:
        post_id = post.get("id")
        if not post_id or (post_id not in in_scope and post_id not in touched):
            continue
        parts = current_parts(post)
        platform_cap, platform = thread_part_cap(state, post_id)
        asked = None
        if scope and post_id in in_scope:
            asked = scope.limit if platform_cap is None else min(scope.limit, platform_cap)
        edits: dict[int, str] = {}
        removed: set[int] = set()
        added: list[str] = []
        for op in plan.operations:
            if op.post_id != post_id:
                continue
            if op.action == "edit" and 1 <= op.index <= len(parts):
                edits[op.index] = op.content
            elif op.action == "remove" and 1 <= op.index <= len(parts):
                removed.add(op.index)
            elif op.action == "add":
                added.append(op.content)

        def measure(part: Optional[int], text: str, written: bool, user_cap: bool) -> None:
            cap = asked if user_cap else platform_cap
            if cap is None:
                return
            length = thread_part_length(state, post_id, text)
            if length > cap:
                # The user's number, unless the platform's lower limit is what binds.
                requested = user_cap and scope is not None and scope.limit == cap
                found.append(Violation(post_id, part, length, cap, requested, platform,
                                       thread_counting_platform(state, post_id), text, written))

        def covered(part: int) -> bool:
            return asked is not None and (not scope.parts or part in scope.parts)

        for index, text in enumerate(parts, 1):
            if index in removed:
                continue
            if index in edits:
                measure(index, edits[index], True, covered(index))
            elif covered(index):
                measure(index, text, False, True)
            elif named_platform and post_id in touched:
                measure(index, text, False, False)
        for text in added:
            measure(None, text, True, asked is not None and not scope.parts)
    return found


def worse(best: Optional[list[Violation]], violations: list[Violation]) -> bool:
    """``best`` is a worse attempt than ``violations`` (more parts over, or by more)."""
    if best is None:
        return True

    def key(found: list[Violation]) -> tuple[int, int]:
        return len(found), sum(v.length - v.cap for v in found)

    return key(violations) < key(best)


def aim(cap: int) -> int:
    """The length a model is told to write a part at for ``cap``: a tenth under the cap was not enough — the planner
    cut 241 to 204-217 over three plans for a cap of 200 —, a quarter under lands it."""
    return cap - max(cap // 4, 5)


def replan_feedback(violations: list[Violation], attempt: int) -> str:
    """What the planner is told after a plan left parts over their cap."""
    lines = [
        f"\n\n## LENGTH CHECK FAILED (attempt {attempt} of {MAX_PLAN_ATTEMPTS}) — nothing was applied",
        "Code measured your plan. Return the WHOLE plan again — every operation, and the same "
        "char_limit, char_limit_quote, char_limit_parts and char_limit_post_ids — with an edit op "
        "for EACH part below that brings it within its cap, keeping its meaning, language and tone:",
    ]
    notes: set[str] = set()
    for v in violations:
        where = f"post {v.post_id} part {v.part}" if v.part else f"post {v.post_id}, the part you add"
        limit = "the user's cap" if v.requested else f"{_name(v.platform)}'s per-part limit"
        source = "your text for it" if v.written else "you left it unchanged; its current text"
        lines.append(
            f"- {where}: {v.length} characters, {v.length - v.cap} over {limit} of {v.cap}. "
            f"Rewrite it in at most {v.cap} characters: remove about {v.length - aim(v.cap)} characters "
            f"(aim for {aim(v.cap)}) by cutting whole clauses and asides, keeping every item it lists; "
            f"{source}:\n{v.text}"
        )
        if counting_note(v.counted_as):
            notes.add(counting_note(v.counted_as).strip())
    lines.extend(sorted(notes))
    return "\n".join(lines)


def failure_message(state: Any, violations: list[Violation]) -> str:
    """The honest reply after the last plan still left parts over their cap (English;
    finalize localizes it). The user never sees ids: posts by their board number."""
    ids = [p.get("id") for p in state.get("posts") or []]
    many = len(ids) > 1
    groups: dict[tuple[int, bool, Optional[str]], list[str]] = {}
    for v in violations:
        where = f"post {ids.index(v.post_id) + 1}, " if many and v.post_id in ids else ""
        what = f"part {v.part}" if v.part else "the new part"
        groups.setdefault((v.cap, v.requested, v.platform), []).append(
            f"{where}{what} is {v.length} characters")
    sentences = []
    for (cap, requested, platform), listed in groups.items():
        subject = (f"You asked for at most {cap} characters per part" if requested
                   else f"{_name(platform)} allows {cap} characters per part")
        sentences.append(f"{subject}, but {', '.join(listed)}.")
    one = len(violations) == 1
    posts = {v.post_id for v in violations}
    sentences.append(
        f"I couldn't shorten {'it' if one else 'them'} enough, so I left "
        f"{'this post' if len(posts) == 1 else 'these posts'} unchanged — try again, or trim "
        f"{'that part' if one else 'those parts'} by hand."
    )
    return " ".join(sentences)


def shorten_needed_message(state: Any, violations: list[Violation], theirs: bool = False) -> str:
    """The reply when only fitting a part to its network's limit would change the user's words, so nothing was
    applied ("merge the last two parts" came to 292 on X's 280, the shortened part lost words and the
    turn said "Your thread is unchanged" with no reason). ``theirs``: the text the user gave for the part is what is
    over (``thread_their_words.over_limit``). English; finalize localizes it."""
    ids = [p.get("id") for p in state.get("posts") or []]
    many = len(ids) > 1
    listed: list[str] = []
    for v in violations:
        where = f"post {ids.index(v.post_id) + 1}, " if many and v.post_id in ids else ""
        line = f"{_name(v.platform)} allows {v.cap} characters per part, and {where}" + (
            f"part {v.part}" if v.part else "the new part") + f" would be {v.length}"
        if line not in listed:
            listed.append(line)
    one = len(listed) == 1
    if theirs:
        return (f"{'; '.join(listed)}. I keep the text you gave word for word, so I left the thread unchanged. "
                f"Send {'it' if one else 'them'} shorter, or ask me in the same message to shorten "
                f"{'it' if one else 'them'} to fit.")
    return (f"{'; '.join(listed)}. Fitting {'it' if one else 'them'} means rewording your text, so I left the "
            f"thread unchanged. Say \"shorten it\" and I'll fit {'it' if one else 'them'}, or keep the parts as "
            "they are.")


def platform_cap_note(state: Any, violations: list[Violation]) -> str:
    """The note under "Updated!" when a platform's per-part limit, not the user, made a
    re-plan shorten parts (English; finalize localizes it). "" when none did."""
    ids = [p.get("id") for p in state.get("posts") or []]
    many = len(ids) > 1
    groups: dict[tuple[int, Optional[str]], list[str]] = {}
    for v in violations:
        if v.requested:
            continue
        where = f"post {ids.index(v.post_id) + 1}, " if many and v.post_id in ids else ""
        what = where + (f"part {v.part}" if v.part else "the new part")
        listed = groups.setdefault((v.cap, v.platform), [])
        if what not in listed:
            listed.append(what)
    sentences = []
    for (cap, platform), listed in groups.items():
        name = _name(platform)
        # A network with a paid tier caps by the account (X: 280 free, 25,000 Premium).
        provider = provider_of(platform)
        account = " on this account" if provider is not None and provider.text.premium_limit else ""
        verb = "stays" if len(listed) == 1 else "stay"
        sentences.append(f"{name} allows {cap} characters per part{account}, so "
                         f"{' and '.join(listed)} {verb} within {cap}.")
    if not sentences:
        return ""
    sentences.append("Ask me to spread it over more parts if you want more room.")
    return " ".join(sentences)


def already_fits(state: Any, scope: Optional[CapScope], planned: set[str]) -> dict[str, Any]:
    """The summary of a plan with nothing left to apply (the reply, no
    version, no charge): every covered part already fits the user's cap, or each edit
    handed its part back as it stands (``planned``: the posts it named)."""
    ids = [p["id"] for p in scoped_posts(state, scope)] if scope else sorted(planned)
    results = [unchanged_result(post_id, scope is not None) for post_id in ids]
    return {"updated": 0, "failed": 0, "failures": [], **unchanged_summary(state, results)}
