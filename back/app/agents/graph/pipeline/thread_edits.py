"""Thread branch: structural edits on multi-part posts.

The planner writes any new part text itself (matching the classic root, which
used direct thread tools without calling a writer); a deterministic apply node
executes the operations through the same core functions the classic tools use.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.agents.context import Context
from google.adk.events import Event
from google.adk.workflow import RetryConfig

from app.agents.shared.event_authors import THREAD_PLANNER_NAME as THREAD_PLANNER_NAME
from app.agents.shared.constants import NO_REPLAN_KEY, scoped_run_id
from app.agents.graph.pipeline.edit_first import edit_planner_line
from app.agents.graph.pipeline.edit_versions import board_revisions, changed_since, refresh_edited_versions
from app.agents.graph.pipeline.edit_drafts import write_saved_drafts
from app.agents.graph.pipeline.chat_source import chat_source_block
from app.agents.graph.pipeline.edit_briefs import edit_writing_state
from app.agents.shared.preference_helpers import build_writer_preferences_display
from app.agents.graph.pipeline.plans import coerce_plan
from app.agents.graph.pipeline.edit_planner_recovery import sole_post_note
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline import thread_caps
from app.agents.graph.pipeline.thread_fit import over_default_entries
from app.agents.graph.pipeline.thread_rewrites import written_by_edit_writer
from app.agents.graph.pipeline.edit_post_ids import snap_thread_post_ids
from app.agents.graph.pipeline.thread_shorten import shortened_plan
from app.agents.graph.pipeline.thread_profile import PROFILE_KEY, planned_in_profile
from app.agents.graph.pipeline.thread_kept_words import (
    KEPT_AS_WRITTEN, KEPT_SOME_AS_WRITTEN, changed_words, keep_changed_posts, kept_words_feedback,
)
from app.agents.graph.pipeline.thread_numbering import renumber_threads
from app.agents.graph.pipeline.thread_spacing import single_spaced_plan
from app.agents.graph.pipeline.thread_their_words import THEIR_PARTS_KEY, over_limit, their_parts, their_texts, with_their_text
from app.agents.graph.pipeline.thread_one_op import (
    doubled_parts, doubled_reply, one_op_per_part, without_repeats,
)
from app.agents.graph.pipeline.thread_turn_outcome import (
    ADD_KNOWN_FEEDBACK, BETWEEN_POSTS, changed_nothing, nothing_planned, parts_of, web_ask_said,
)
from app.agents.graph.pipeline.turn_headline import thread_done
from app.agents.graph.pipeline.turn_notes import EDIT_WEB_UNCHANGED
from app.agents.graph.summaries import build_posts_summary
from app.agents.model_config import fast_model
from app.agents.shared import turn_skills
from app.agents.tools.in_progress import add_in_progress_update
from app.agents.graph.pipeline.thread_planner_prompt import _THREAD_PLANNER_INSTRUCTION
from app.agents.shared.post_guidelines import style_override
from app.agents.graph.pipeline.network_rules import named_platform_over_lines, no_thread_refusal
from app.agents.tools.post_limits import set_turn_destination, turn_destination
from app.services import turn_credits
from app.agents.tools.post_core import (
    current_parts,
    get_post_by_id,
    thread_add_part_core,
    thread_edit_part_core,
    thread_delay_part_core,
    thread_part_length,
    thread_part_limit,
    thread_remove_part_core,
    thread_reorder_parts_core,
)

logger = logging.getLogger(__name__)

THREAD_PLANNER_MODEL = fast_model(tier="writing")  # the writing tier on a local subscription



# ---------------------------------------------------------------------------
# Thread context + planner
# ---------------------------------------------------------------------------

def thread_context_node(ctx: Context, node_input: Any):
    """Build the thread planner's input: full thread parts straight from state."""
    state = ctx.state
    limit = thread_part_limit(state)
    limit_line = (
        f"Per-part character limit for this platform: {limit} characters."
        if limit is not None
        else "No per-part character limit configured."
    )
    if not state.get("selected_post_id") and len(state.get("posts") or []) > 1:
        post_limits = [
            f"{post.get('id')}: {thread_part_limit(state, post.get('id')) or 'none'}"
            for post in state.get("posts") or [] if post.get("id")
        ]
        limit_line += " Per-post limits (post id: characters): " + "; ".join(post_limits)
    over_lines = []
    for post in state.get("posts") or []:
        post_limit = thread_part_limit(state, post.get("id")) if post.get("id") else None
        if post_limit is None:
            continue
        lengths = [thread_part_length(state, post["id"], part) for part in current_parts(post)]
        over_lines.extend(
            f"post {post['id']} part {j}: {length} characters (limit {post_limit})"
            for j, length in enumerate(lengths, 1) if length > post_limit
        )
    if over_lines:
        limit_line += "\nParts ALREADY OVER their per-part limit: " + "; ".join(over_lines)
    limit_line += named_platform_over_lines(state)
    for post in state.get("posts") or []:
        waits = post.get("part_delays") or []
        if len(waits) > 1:
            limit_line += f"\nPost {post.get('id')} waits (seconds AFTER previous part): " + "; ".join(
                f"part {i}: {wait or 0}" for i, wait in enumerate(waits, 1) if i > 1)
    sel = state.get("selected_post_id")
    from app.agents.shared.selection import selected_ids

    several = [] if sel else selected_ids(state)
    sel_note = (f"SELECTED POST ID: {sel} — a message naming no other post applies ONLY to this post "
                "(per CRITICAL rule).\n\n" if sel else "NO SELECTION in thread context.\n\n")
    if len(several) > 1:  # several ticked
        sel_note = (f"SELECTED POST IDS: {', '.join(several)} — a message naming no other post applies ONLY to "
                    "these posts (per CRITICAL rule).\n\n")
    source = chat_source_block(state)
    source_section = f"{source}\n\n" if source else ""
    # The planner writes the parts it edits or adds: it reads the creator's instructions for
    # the thread's account and this turn's skills.
    # No selection: the sole thread post (``sole_post_note``) is the one edited (R2-06).
    posts = state.get("posts") or []
    selected = get_post_by_id(posts, sel) if sel else (posts[0] if len(posts) == 1 else None)
    skills = build_writer_preferences_display(edit_writing_state(state, selected))
    skills_section = f"{skills}\n\n" if skills else ""
    if turn_skills.active_skills(state, turn_skills.TEXT_KINDS):
        turn_skills.record_used(state, turn_skills.TEXT_KINDS)
    payload = (
        f"{sel_note}"
        f"{sole_post_note(state)}"
        f"{build_posts_summary(state, full_text=True)}\n\n"
        f"{limit_line}\n\n"
        f"{skills_section}"
        # Its fixed text keeps BASE_FORMATTING for the cache; the user's Writing style sets it aside here.
        f"{style_override(turn_skills.writing_style(state))}"
        f"{source_section}"
        f"Recent conversation:\n{state.get('_turn_tail', '(no prior conversation)')}\n\n"
        # A new post asked with this change is written after it (edit_first).
        f"{edit_planner_line(state)}"
        f"User message:\n{state.get('_turn_message', '')}"
    )
    return Event(output=payload)


async def thread_context(ctx: Context, node_input: Any):
    """The graph's ``thread_context``: :func:`thread_context_node` in a thread — the account's
    writing profile it reads comes from the database (the turn loop is shared)."""
    from app.services.loop_safe_locks import run_off_loop

    return await run_off_loop(thread_context_node, ctx, node_input)


def create_thread_planner() -> Agent:
    return Agent(
        name=THREAD_PLANNER_NAME,
        model=THREAD_PLANNER_MODEL,
        mode="single_turn",
        description="Plans structural edits to multi-part thread posts.",
        instruction=_THREAD_PLANNER_INSTRUCTION,
        output_schema=ThreadEditPlan,
        retry_config=RetryConfig(max_attempts=2),
    )


def coerce_thread_plan(raw: Any) -> Optional[ThreadEditPlan]:
    return coerce_plan(raw, ThreadEditPlan)


# ---------------------------------------------------------------------------
# Deterministic apply
# ---------------------------------------------------------------------------

def _apply_order_key(op: Any) -> tuple[int, float]:
    """Order operations so sequential application honors the planner's 1-based
    indices, which all reference the ORIGINAL thread shown to the planner.

    The core functions mutate the part list in place, so a naive in-order apply
    shifts every later index once a part is added/removed/reordered (e.g.
    remove 4 then remove 5 fails because the thread is now only 4 parts long).
    To keep the original indexing valid we run:
      1. edits first — length- and position-preserving, indices match originals,
      2. removes high-index-first — shrinking the tail never shifts a lower index,
      3. adds high-position-first — inserting near the tail never shifts a lower
         position; appends (position 0) come last in emit order,
      4. reorders LAST — a reorder shuffles every position, so any index-based
         op after it would silently target the wrong part. Its permutation
         (also in original indices) is translated to current positions by
         ``thread_apply_node`` right before the core call.
    """
    action = op.action
    if action == "delay":
        return (4, 0.0)
    if action == "edit":
        return (0, 0.0)
    if action == "remove":
        return (1, -float(op.index))
    if action == "add":
        return (2, -float(op.position) if op.position else float("inf"))
    # reorder
    return (3, 0.0)


def _translate_reorder(tags: list[Optional[int]], order: list[int]) -> list[int]:
    """Map a permutation of ORIGINAL 1-based indices to CURRENT positions.

    ``tags[i]`` is the original index of the part now at position ``i + 1``
    (``None`` for parts added this turn, which the planner's permutation can't
    reference). Removed originals are skipped; added parts keep their relative
    order at the end. A reorder-only plan has identity tags, so the translated
    permutation equals ``order`` byte-for-byte — including staying invalid for
    a malformed ``order``, which the core function then rejects as before.
    """
    translated: list[int] = []
    seen: set[int] = set()
    for orig in order:
        if orig in seen:
            continue
        seen.add(orig)
        if orig in tags:
            translated.append(tags.index(orig) + 1)
    covered = set(translated)
    translated.extend(
        pos for pos in range(1, len(tags) + 1)
        if pos not in covered and tags[pos - 1] is None
    )
    return translated


def _keep_parts_on_shortfall(plan: ThreadEditPlan) -> ThreadEditPlan:
    """A plan that reports a shortfall deletes nothing.

    A gap in the source is answered by saying so, never by losing content: the
    planner once answered "make it 12" (the video names 10) with an edit that
    blanked the last part, and the thread lost items 8-10 under "Updated!".
    """
    if not plan.shortfall:
        return plan
    kept = [op for op in plan.operations
            if op.action != "remove" and not (op.action == "edit" and not op.content.strip())]
    if len(kept) != len(plan.operations):
        logger.warning(
            f"[GRAPH:thread] shortfall plan: dropped {len(plan.operations) - len(kept)} "
            f"removing operation(s) of {len(plan.operations)}"
        )
        plan = plan.model_copy(update={"operations": kept})
    return plan


def _with_posts(state: Any, post_ids: set) -> dict:
    """The state's keys a media snapshot reads, its board cut to ``post_ids``."""
    return {"_user_id": state.get("_user_id"),
            "posts": [p for p in state.get("posts") or [] if isinstance(p, dict) and p.get("id") in post_ids]}


async def thread_apply_node(ctx: Context, node_input: Any):
    """Execute ThreadEditPlan operations sequentially through the core functions; a web ask
    the edit could not run is said on every outcome."""
    from app.agents.graph.pipeline import media_undo
    from app.agents.graph.pipeline.thread_part_media import PART_ORIGIN_KEY, rehome_shadows, removed_media_lines
    from app.agents.graph.pipeline.thread_part_versions import carry_versions

    plan = coerce_thread_plan(node_input)
    before = board_revisions(ctx.state)  # the thread core writes posts in place (edit_versions)
    parts_before = {str(p.get("id")): [str(t) for t in current_parts(p)]
                    for p in ctx.state.get("posts") or [] if isinstance(p, dict) and p.get("id")}
    # The touched cards' media before: a part removed takes its media off, and undo puts them back.
    touched = {op.post_id for op in (plan.operations if plan else []) if op.action in ("remove", "add", "reorder")}
    media_before = await media_undo.snapshot(_with_posts(ctx.state, touched)) if touched else None
    ctx.state[PROFILE_KEY] = ""  # set by planned_in_profile for this plan's re-plans
    ctx.state[PART_ORIGIN_KEY] = None
    v2_parts = ctx.state.get(THEIR_PARTS_KEY)
    try:
        event = await _apply_plan(ctx, plan)
    except BaseException:
        ctx.state[THEIR_PARTS_KEY] = v2_parts
        raise
    finally:
        ctx.state[PROFILE_KEY] = ""
    try:
        # Each part's media stay with it on the card post when parts were removed, added or moved.
        await rehome_shadows(ctx.state)
        # An edit that only moves words between parts carries each adapted version with it: no writer.
        carried, notes = await carry_versions(ctx.state, parts_before, bool(plan and plan.rewrites_wording))
        notes += await refresh_edited_versions(
            ctx, direct_ids=[i for i in changed_since(ctx.state, before) if str(i) not in carried
                        and current_parts(get_post_by_id(list(ctx.state.get("posts") or []), i))
                        != parts_before.get(str(i))],
            moved_ids=list(ctx.state.get(PART_ORIGIN_KEY) or {}), parts_before=parts_before)
        notes += await write_saved_drafts(ctx.state)  # a saved card's draft follows it (edit_drafts)
        if media_before is not None and ctx.state.get(PART_ORIGIN_KEY):
            notes += await removed_media_lines(ctx.state, media_before)
            media_after = await media_undo.snapshot(_with_posts(ctx.state, touched))
            if media_after is not None:
                media_undo.record(ctx.state, media_before, media_after, thread=True)
    finally:
        ctx.state[PART_ORIGIN_KEY] = None
        ctx.state[THEIR_PARTS_KEY] = v2_parts
    output = {**event.output, "notes": [*(event.output.get("notes") or []), *notes]} if notes else event.output
    return Event(output=web_ask_said(plan, output))


async def _apply_plan(ctx: Context, plan: Optional[ThreadEditPlan]):
    state = ctx.state
    if plan is None:
        return Event(output={"updated": 0, "failed": 0,
                             "error": "I couldn't plan this thread edit. Please rephrase and try again."})
    if isinstance(hold := await turn_credits.reserve({}, chat=True), turn_credits.Shortfall):
        return Event(output={"updated": 0, "failed": 0, "error": turn_credits.refusal_line(hold),
                             "error_code": turn_credits.CREDIT_LIMIT})
    if plan.between_posts:  # a move or swap with another post changes two posts
        logger.info(f"[GRAPH:thread] between_posts: {len(plan.operations)} op(s) not applied")
        return Event(output={"updated": 0, "failed": 0, "error": BETWEEN_POSTS})
    if plan.error:
        first_error = plan.error
        posts = list(state.get("posts") or [])
        # Re-plan only a refusal that the board's one thread answers: "pick a post" or
        # "no such post" (the planner's error_code). A part past the end stands.
        if (not plan.operations and not state.get("selected_post_id") and len(posts) == 1
                and plan.error_code in ("needs_selection", "post_not_found")):
            post = posts[0]
            post_id = post.get("id")
            if post_id and len(current_parts(post)) > 1:
                part_count = len(current_parts(post))
                feedback = (
                    "\n\n## Recheck against current thread\n"
                    f"You returned error {first_error!r} with no operations. "
                    f"The board has exactly one active thread, id={post_id}, "
                    f"with {part_count} parts. No selection is needed. "
                    "Re-plan the user's request against that thread. Keep an error "
                    "only if its requested part index is outside the shown range "
                    "or it explicitly names a different post id."
                )
                recovered = await _replan(ctx, feedback, "thread-plan-retry", "false-error")
                if recovered and recovered.operations and not recovered.error:
                    plan = recovered
        if plan.error:
            return Event(output={"updated": 0, "failed": 0, "error": first_error})
    plan = with_their_text(state, snap_thread_post_ids(state, plan))  # a model-copied id one group off
    plan = await _plan_adding_known(ctx, plan)
    # A part it adds or expands is planned again in the account's writing profile.
    plan = await planned_in_profile(state, plan, lambda *a: _replan(ctx, *a))
    plan = await one_op_per_part(plan, lambda *a: _replan(ctx, *a))
    plan = _keep_parts_on_shortfall(plan)
    plan = await written_by_edit_writer(ctx, plan)  # a wording rewrite
    plan = await _plan_keeping_words(ctx, plan)
    before_caps = changed_words(state, plan)
    # Nothing is applied until the plan fits every per-part cap.
    plan, outcome, capped = await _plan_within_caps(ctx, plan)
    if outcome is not None:
        return Event(output=outcome)
    # A plan still changing the user's words unasked leaves that post as they wrote it.
    kept_as_written = changed_words(state, plan)
    plan = keep_changed_posts(plan, kept_as_written)
    if kept_as_written and not plan.operations:
        # Only the cap step's shortening changed them: the reply names the limit and the way out.
        by_caps = [v for v in capped if v.post_id in kept_as_written and v.post_id not in before_caps]
        if by_caps and not set(kept_as_written) & set(before_caps):
            return Event(output={"updated": 0, "failed": 0,
                                 "error": thread_caps.shorten_needed_message(state, by_caps)})
        return Event(output={"updated": 0, "failed": 0, "error": KEPT_AS_WRITTEN})
    plan = single_spaced_plan(state, without_repeats(plan))  # no double space at a join
    if doubled := doubled_parts(plan):  # a later re-plan still changes a part twice
        return Event(output={"updated": 0, "failed": 0, "error": doubled_reply(doubled)})
    if not plan.operations:
        # Nothing to change because the source lacks what was asked: the planner's
        # shortfall is the answer; else nothing was changed, said by state.
        return Event(output={"updated": 0, "failed": 0, "error": plan.shortfall or (
            EDIT_WEB_UNCHANGED if plan.web_requested else nothing_planned(state))})
    from app.agents.graph.pipeline.network_rules import delay_refusal

    if refusal := delay_refusal(state, plan) or no_thread_refusal(state, plan):
        return Event(output={"updated": 0, "failed": 0, "error": refusal})
    platform = turn_destination(state)
    # Their own texts: the versions step reads them after the parts changed.
    state[THEIR_PARTS_KEY] = their_parts(state, plan) or None

    # Snapshot each touched post's original 1-based indexing BEFORE any
    # mutation. Successful removes/adds are mirrored into these tag lists so a
    # trailing reorder can be translated from original indices to current
    # positions (see _translate_reorder).
    tags: dict[str, list[Optional[int]]] = {}
    for op in plan.operations:
        if op.post_id and op.post_id not in tags:
            post = get_post_by_id(list(state.get("posts", [])), op.post_id)
            tags[op.post_id] = list(range(1, len(current_parts(post)) + 1)) if post else []

    ok = 0
    ok_by_post: dict[str, int] = {}
    failures: list[str] = []
    shifted: dict[str, None] = {}  # posts a remove, add or reorder changed: renumbered after
    # ONE history snapshot for the whole turn, not one per operation. "Rewrite
    # the thread" emits an operation per part, and each used to archive the
    # thread as it stood mid-rewrite — so undo rewound to a half-edited version
    # the user had never seen. A single stamp makes the first operation on each
    # post archive the true pre-turn state and the rest ride along; restore then
    # takes the whole turn back, because it restores everything sharing the
    # newest archived_at.
    turn_stamp = datetime.now(timezone.utc).isoformat()
    before = parts_of(state, list(tags))
    # Stable sort keeps emit order within each bucket; see _apply_order_key.
    for op in sorted(plan.operations, key=_apply_order_key):
        post_tags = tags.get(op.post_id, [])
        if op.action == "add":
            result = thread_add_part_core(
                state, op.post_id, op.content, op.position, turn_stamp=turn_stamp,
                **({"delay_seconds": op.delay_seconds} if op.delay_seconds is not None else {})
            )
            if result.get("success"):
                # Mirror the core's insert-or-append placement (None = added).
                if op.position and 1 <= op.position <= len(post_tags) + 1:
                    post_tags.insert(op.position - 1, None)
                else:
                    post_tags.append(None)
        elif op.action == "remove":
            result = thread_remove_part_core(
                state, op.post_id, op.index, turn_stamp=turn_stamp
            )
            if result.get("success") and 1 <= op.index <= len(post_tags):
                post_tags.pop(op.index - 1)
        elif op.action == "edit":
            result = thread_edit_part_core(
                state, op.post_id, op.index, op.content, turn_stamp=turn_stamp
            )
        elif op.action == "delay":
            result = thread_delay_part_core(state, op.post_id, op.index, op.delay_seconds, turn_stamp=turn_stamp)
        elif op.action == "reorder":
            translated = _translate_reorder(post_tags, op.order) if post_tags else op.order
            result = thread_reorder_parts_core(
                state, op.post_id, translated, turn_stamp=turn_stamp
            )
            if result.get("success") and post_tags:
                tags[op.post_id] = [post_tags[pos - 1] for pos in translated]
        else:
            result = {"success": False, "error": f"unknown action {op.action!r}"}

        if result.get("success"):
            ok += 1
            ok_by_post[op.post_id] = ok_by_post.get(op.post_id, 0) + 1
            if op.action not in ("edit", "delay"):
                shifted[op.post_id] = None
        else:
            failures.append(result.get("error", "unknown error"))

    if ok and not failures and changed_nothing(state, before, turn_stamp):
        # Operations that left every part as it was are no edit: no "Updated!", no
        # version, no charge (a "split" that re-added a part as it stood).
        logger.info(f"[GRAPH:thread] operations changed nothing: {plan.operations}")
        return Event(output={"updated": 0, "failed": 0, "error": plan.shortfall} if plan.shortfall
                     else thread_caps.already_fits(state, None, set(before)))
    if shifted:
        # Where each part now came from, for its media (thread_part_media; the apply's tags).
        from app.agents.graph.pipeline.thread_part_media import PART_ORIGIN_KEY

        state[PART_ORIGIN_KEY] = {pid: list(tags.get(pid) or []) for pid in shifted}
    # A numbered list stays numbered: the thread as it now stands, same stamp.
    await renumber_threads(ctx, list(shifted), turn_stamp, theirs=their_texts(state, plan))
    if platform:
        # The plan was measured against this platform's cap before it ran:
        # each changed post keeps the platform for follow-up turns.
        for post_id in ok_by_post:
            if get_post_by_id(list(state.get("posts") or []), post_id):
                _persist_platform(state, post_id, platform)

    if plan.shortfall and not ok:
        # The gap is the answer when nothing the plan tried applied: a placeholder op
        # beside it ("edit part 0") must not turn "the video has only 10" into an error.
        logger.info(f"[GRAPH:thread] shortfall plan applied nothing ({failures}): its shortfall answers")
        return Event(output={"updated": 0, "failed": 0, "error": plan.shortfall})
    summary = {"updated": ok, "failed": len(failures), "failures": failures}
    thread_done(state, plan.operations, ok_by_post, len(failures))  # the reply's line (turn_headline)
    # A part written past the built-in default where nothing else caps it is said.
    written = {op.content.rstrip() for op in plan.operations if op.action in ("edit", "add") and op.content}
    over = [entry for post_id in ok_by_post for entry in over_default_entries(
        state, post_id, current_parts(get_post_by_id(list(state.get("posts") or []), post_id)), written)]
    if over:
        summary["over_default"] = over
    notes = []
    if plan.shortfall:
        # A shortfall against the request, said under "Updated!".
        notes.append(plan.shortfall)
    if ok and capped:
        # A platform's per-part limit re-planned what was asked: said, with the way out.
        notes.append(thread_caps.platform_cap_note(state, capped))
    if ok and kept_as_written:
        notes.append(KEPT_SOME_AS_WRITTEN)
    notes = [note for note in notes if note]
    if notes:
        summary["notes"] = notes
    logger.info(f"[GRAPH:thread] done: {summary}")
    return Event(output=summary)


async def _replan(ctx: Context, feedback: str, run_id: str, what: str) -> Optional[ThreadEditPlan]:
    """One re-plan of the turn with ``feedback`` after the context, and the writing profile
    once the turn's plan wrote new wording (``thread_profile``); None when it fails."""
    if ctx.state.get(NO_REPLAN_KEY):  # a chat v2 action: its plan is the agent's, never re-planned
        logger.info(f"[GRAPH:thread] {what} re-plan skipped (no re-plan)")
        return None
    run_id = scoped_run_id(ctx.state, run_id)
    try:
        plan = coerce_thread_plan(await ctx.run_node(
            create_thread_planner(),
            (await thread_context(ctx, None)).output + feedback + (ctx.state.get(PROFILE_KEY) or ""),
            run_id=run_id, override_isolation_scope=run_id,
        ))
        return with_their_text(ctx.state, snap_thread_post_ids(ctx.state, plan)) if plan is not None else None
    except Exception:
        logger.exception(f"[GRAPH:thread] {what} re-plan failed")
        return None


async def _plan_keeping_words(ctx: Context, plan: ThreadEditPlan) -> ThreadEditPlan:
    """A plan that changes the user's words with no ask to (``rewrites_wording``) is
    re-planned once, those words named; what still changes them is left out
    before anything applies."""
    changed = changed_words(ctx.state, plan)
    if not changed:
        return plan
    logger.warning(f"[GRAPH:thread] plan changed the user's words unasked: {changed}")
    retry = await _replan(ctx, kept_words_feedback(changed), "thread-plan-words", "kept-words")
    # The re-plan reads the request again: rewrites_wording=true there is its answer to a
    # missed flag (a real rewrite still applies); false, its words are checked again. One
    # that gives up (no operations) is no answer: the first plan's changed posts are then
    # left as written.
    return plan if retry is None or retry.error or not retry.operations else retry


async def _plan_adding_known(ctx: Context, plan: ThreadEditPlan) -> ThreadEditPlan:
    """A web ask planned with nothing to add is re-planned once to add what the planner
    knows ("no link is known" for all five plugins in 3 of 9 runs)."""
    if not plan.web_requested or plan.operations or plan.error:
        return plan
    logger.warning("[GRAPH:thread] web ask planned with no operations: re-planning once")
    retry = await _replan(ctx, ADD_KNOWN_FEEDBACK, "thread-plan-known", "add-known")
    return retry if retry is not None and retry.operations and not retry.error else plan


async def _plan_within_caps(
    ctx: Context, plan: ThreadEditPlan,
) -> tuple[ThreadEditPlan, Optional[dict], list]:
    """Measure the plan against every per-part cap and re-plan with exact feedback
    until it fits (``thread_caps``). Returns the plan to apply, or the turn's
    outcome when there is nothing to apply: every covered part already fits the
    user's cap, or the last attempt still left parts over (nothing applied); and
    the violations of earlier attempts that a platform's limit, not the user, caused."""
    state = ctx.state
    scope = thread_caps.requested_scope(state, plan)
    best: Optional[list] = None
    capped: list = []
    for attempt in range(1, thread_caps.MAX_PLAN_ATTEMPTS + 1):
        # The planner declared the destination; code keeps it only when this turn names it.
        named = set_turn_destination(state, plan.destination_platform, plan.destination_quote)
        planned = {op.post_id for op in plan.operations}
        plan = thread_caps.drop_noop_edits(state, plan)
        violations = thread_caps.cap_violations(state, plan, scope, named)
        if not violations:
            if not plan.operations and (scope or planned):
                return plan, thread_caps.already_fits(state, scope, planned), []
            return plan, None, capped
        if theirs := over_limit(state, plan, violations):  # the user's own text: never shortened
            return plan, {"updated": 0, "failed": 0,
                          "error": thread_caps.shorten_needed_message(state, theirs, theirs=True)}, []
        capped.extend(v for v in violations if not v.requested)
        if thread_caps.worse(best, violations):
            best = violations
        logger.warning(f"[GRAPH:thread] plan attempt {attempt}: {len(violations)} part(s) over their cap")
        if attempt == thread_caps.MAX_PLAN_ATTEMPTS:
            break
        retry = await _replan(ctx, thread_caps.replan_feedback(violations, attempt),
                              f"thread-plan-cap{attempt}", "length")
        if retry is None or retry.error:
            break
        scope = thread_caps.requested_scope(state, retry) or scope
        plan = retry
    # The planner counts badly: each part its last plan wrote over a cap is shortened by
    # one model call and measured again; only a plan that then fits applies.
    if violations and (shorter := await shortened_plan(state, plan, violations)) is not None:
        if not thread_caps.cap_violations(state, shorter, scope, named):
            capped.extend(v for v in violations if not v.requested)
            return shorter, None, capped
    logger.error(
        f"[GRAPH:thread] plan still over a per-part cap after {attempt} attempt(s): "
        f"{[(v.part, v.length, v.cap) for v in best or []]}",
        extra={"session_id": state.get("_session_id"), "user_id": state.get("_user_id"),
               "failure_kind": "thread_char_limit"},
    )
    return plan, {"updated": 0, "failed": 0, "error": thread_caps.failure_message(state, best or [])}, []


def _persist_platform(state: Any, post_id: str, platform: str) -> None:
    posts = list(state.get("posts") or [])
    post = get_post_by_id(posts, post_id)
    post["content_platform"] = platform
    state["posts"] = posts
    session_id = state.get("_session_id")
    if session_id:
        add_in_progress_update(session_id, {
            "post_id": post_id,
            "content": post.get("post", ""),
            "parts": post.get("parts"),
            "updated_at": post.get("updated_at"),
            "content_platform": platform,
        })
