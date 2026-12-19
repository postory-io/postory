"""From the edit planner's output to the plan dispatch runs — or the answer given instead.

The planner can refuse a post that is on the board, or plan nothing at all while
posts are there. Each gets ONE factual re-plan here, and every dead end its own
message: they are what the user reads (localized in finalize), and an error is
never charged. An image ask for a board post (``edit_image``) is answered the same
way, its card logged under the answer; so are chat photos put on a post
(``post_photos.edit_attach_photos``, step ``edit_attach_photos``).
"""

import asyncio
import logging
from typing import Any, Optional

from google.adk.agents import Agent
from google.adk.agents.context import Context
from google.adk.workflow import RetryConfig

from app.agents.graph.pipeline.edit_first import remember_post_question
from app.agents.graph.pipeline.edit_length import relative_direction
from app.agents.graph.pipeline.edit_image import asked_by_user, edit_image_offer, wants_image
from app.agents.graph.pipeline.edit_planner_prompt import _EDIT_PLANNER_INSTRUCTION
from app.agents.graph.pipeline.post_photos import (
    ATTACH_NOTES_KEY, edit_attach_photos, edit_remove_media, take_attach_notes, wants_photos, wants_removal,
)
from app.agents.graph.pipeline.edit_planner_recovery import (
    all_posts_language_operations,
    board_choices,
    edit_planner_payload,
    empty_plan_feedback,
    false_error_feedback,
    position_not_found,
    referenced_post_id,
    should_retry_false_post_error,
)
from app.agents.graph.pipeline.edit_post_ids import scope_to_named_post, snap_post_ids
from app.agents.graph.pipeline.planner import _quoted_in_forms, char_limit_quoted
from app.agents.shared.turn_quotes import quote_numbers
from app.agents.graph.pipeline.plans import coerce_plan
from app.agents.graph.pipeline.schemas import EditPlan
from app.agents.model_config import fast_model
from app.agents.shared.constants import NO_REPLAN_KEY, scoped_run_id
from app.agents.shared.event_authors import EDIT_PLANNER_NAME
from app.agents.shared.llm_usage import log_model_usage

logger = logging.getLogger(__name__)

EDIT_PLANNER_MODEL = fast_model()

#: Said only after the one re-plan also failed: a fault of ours, never a "rephrase".
UNPARSEABLE_PLAN = "Something went wrong while planning this edit, so nothing was changed. Send it once more and I'll retry."
#: What the planner is told when its answer was no plan at all: its one retry.
UNPARSEABLE_FEEDBACK = ("\n\nYOUR LAST ANSWER WAS NOT A VALID PLAN (it did not match the output schema). "
                        "Answer again with one valid plan for the user's message.")
NO_POSTS = "There are no posts to edit in this chat."
#: The edit planner read a calendar request (``calendar_ask``): the turn goes on to SCHEDULE, this
#: turn only, never a refusal ("…" right after a schedule on X).
TO_SCHEDULE_KEY = "_turn_edit_to_schedule"
UNCLEAR_EDIT = "I couldn't tell which change to make, so nothing was changed. Say what to change and in which post:"
#: ``calendar_ask`` also covers a question about what holds a post back or why it failed:
#: such an ask the router sent here goes on to SCHEDULE's show_issues / explain_failure, never a refusal. Kept
#: beside the planner's instruction (``edit_planner_prompt``) so the SCHEDULE stage owns its words.
ISSUES_ASK_RULE = (
    "\n\nA QUESTION ABOUT WHAT HOLDS A POST BACK OR WHY IT FAILED is never an edit: \"what's wrong with post 1?\", "
    "\"why can't I queue it?\", \"is it ready to go out?\", \"why did it fail on Threads?\" — no operation, "
    "error_code=calendar_ask (code reads the post's checks and its delivery), error a few words in the user's "
    "language. A request to CHANGE the text that also names a problem (\"it's too long for Bluesky, shorten it\") "
    "is still an edit.")
#: An ask that only changes which accounts a post goes to, or puts one back on the shared text, is SCHEDULE's
#: ``set_accounts`` / ``use_shared_text`` (finding c: "and for Bluesky too" on a card
#: on no account edited the shared text). Kept here for the same reason as :data:`ISSUES_ASK_RULE`.
ACCOUNTS_ASK_RULE = (
    "\n\nA REQUEST THAT ONLY CHANGES WHICH ACCOUNTS A POST GOES TO is never an edit: \"make post 2 only for X and "
    "Threads\", \"remove Threads from it\", \"add Bluesky too\", \"and for Bluesky too\", \"post it to no account\", "
    "\"use the shared text again for Threads\" — no operation, error_code=calendar_ask (code ticks or unticks the "
    "card's accounts), error a few words in the user's language. A request that also asks for text — a new or "
    "changed version for an account (\"a shorter version for Bluesky\", \"make it shorter, and a Bluesky version "
    "too\") — is still an edit.")


#: An ask that only sets a post's network settings — a title, tags or a Threads topic alone too — is SCHEDULE's
#: ``set_settings``: one route for "write a title for YouTube" (the fast model writes
#: it, unbilled, and adds the YouTube account a post lacks). Kept here for the same reason as above.
SETTINGS_ASK_RULE = (
    "\n\nA REQUEST THAT ONLY SETS A POST'S NETWORK SETTINGS is never an edit: \"turn on ghost for Threads\", "
    "\"only people I follow can reply on X\", \"add a YouTube title: How we ship weekly\", \"write a title for "
    "YouTube\", \"new tags\", \"add a Threads topic\", \"post it in my <community link> community on X\", \"make "
    "the video private\" — no operation, error_code=calendar_ask (code sets the card's settings), error a few words "
    "in the user's language. A request that also changes the text (\"make it shorter and give it a new title\") is "
    "still an edit.")


def create_edit_planner() -> Agent:
    return Agent(
        name=EDIT_PLANNER_NAME,
        model=EDIT_PLANNER_MODEL,
        mode="single_turn",
        description="Plans edits/translations of existing session posts.",
        instruction=_EDIT_PLANNER_INSTRUCTION + ISSUES_ASK_RULE + ACCOUNTS_ASK_RULE + SETTINGS_ASK_RULE,
        output_schema=EditPlan,
        retry_config=RetryConfig(max_attempts=2),
        after_model_callback=log_model_usage,
    )


def coerce_edit_plan(raw: Any) -> Optional[EditPlan]:
    return coerce_plan(raw, EditPlan)


def _log_extra(state: Any, kind: str) -> dict[str, Any]:
    return {"failure_kind": kind, "session_id": state.get("_session_id"), "user_id": state.get("_user_id")}


async def replan_once(ctx: Context, feedback: str) -> Optional[EditPlan]:
    """The planner's one retry: its first input plus what was wrong with its answer; None under
    NO_REPLAN_KEY (a chat v2 action's plan is the agent's)."""
    if ctx.state.get(NO_REPLAN_KEY):
        return None
    run_id = scoped_run_id(ctx.state, "edit-plan-retry")
    try:
        raw = await ctx.run_node(
            create_edit_planner(),
            await asyncio.to_thread(edit_planner_payload, ctx.state) + feedback,  # reads accounts
            run_id=run_id, override_isolation_scope=run_id,
        )
        return coerce_edit_plan(raw)
    except Exception:
        logger.exception("[GRAPH:edit] planner retry failed")
        return None


async def resolve_edit_plan(ctx: Context, node_input: Any) -> tuple[Optional[EditPlan], Optional[str]]:
    """(the plan to dispatch, None) or (None, the user-facing error instead)."""
    state = ctx.state
    state[ATTACH_NOTES_KEY] = None
    plan = coerce_edit_plan(node_input)
    if plan is None:
        # One re-plan first: a planner's malformed answer is ours, never the user's to rephrase.
        logger.warning(f"[GRAPH:edit] could not parse EditPlan; re-planning once: {str(node_input)[:300]}")
        plan = await replan_once(ctx, UNPARSEABLE_FEEDBACK) if state.get("posts") else None
    if plan is None:
        # Mirrors create_dispatch_node: an unparseable plan kills the turn, so it
        # gets an ERROR (and therefore a product analytics event), not a silent Event.
        logger.error(
            f"[GRAPH:edit] could not parse EditPlan from planner output: {str(node_input)[:300]}",
            extra=_log_extra(state, "edit_unparseable_plan"),
        )
        return None, UNPARSEABLE_PLAN
    plan = asked_by_user(state, plan)  # a skill never makes the turn draw
    if wants_removal(plan):
        # Media off a board post (post_photos): alone, an answer (never charged).
        state[ATTACH_NOTES_KEY] = await edit_remove_media(state, plan)
        if not plan.operations and not wants_photos(plan) and plan.media_request != "generate":
            return None, " ".join(take_attach_notes(state))
    if wants_photos(plan):
        # The chat's photos onto a board post (post_photos): alone, an answer (never
        # charged); beside text ops, their lines join the edit's notes (edits.py).
        lines = [*take_attach_notes(state), *await edit_attach_photos(state, plan)]
        if not plan.operations:
            return None, " ".join(lines)
        state[ATTACH_NOTES_KEY] = lines
    if wants_image(plan):
        # An image for a board post: drawn in this turn (edit_draw), an answer (no chat credits), not a re-plan.
        # The offer reads the board's drafts: in a thread, as below.
        return None, " ".join([*take_attach_notes(state), await asyncio.to_thread(edit_image_offer, state, plan)])
    if plan.media_request == "generate" and plan.operations:
        # "Rewrite post 2 and refresh its image": the text ops run, then the image is drawn
        # (edit_draw), its line among the edit's notes (edits.py reads them).
        offer = await asyncio.to_thread(edit_image_offer, state, plan)
        state[ATTACH_NOTES_KEY] = [*(state.get(ATTACH_NOTES_KEY) or []), offer]
    has_posts = bool(state.get("posts"))
    retried = False
    if has_posts and not plan.operations and not plan.error:
        # Nothing planned, nothing refused, posts on the board: never "no posts".
        retried = True
        recovered = await replan_once(ctx, empty_plan_feedback(state))
        if recovered and (recovered.operations or recovered.error):
            plan = recovered
        logger.info("[GRAPH:edit] empty plan with active posts; retry recovered=%s", plan is recovered)
    # A post named by a place the board does not have: code knows the count.
    not_found = position_not_found(state, plan)
    if not_found:
        remember_post_question(state)  # "which one did you mean?": the pick carries the change
        return None, not_found
    if plan.user_char_limit is not None and plan.length_counts != "post_characters":
        # "at most 5 words" for the first line is no 5-character limit on the post.
        logger.info(f"[GRAPH:edit] length {plan.user_char_limit} counts {plan.length_counts or 'unnamed'}; "
                    "no character limit")
        plan = plan.model_copy(update={"user_char_limit": None})
    if plan.user_char_limit is not None and not char_limit_quoted(
        state, plan.user_char_limit, plan.char_limit_quote
    ):
        # A limit carried over from an earlier turn of the tail is not this turn's.
        logger.info(f"[GRAPH:edit] char limit {plan.user_char_limit} not quoted this turn; dropped")
        plan = plan.model_copy(update={"user_char_limit": None})
    if plan.operations and all(op.op == "retitle" for op in plan.operations):
        # A title or tags alone is a network setting: SCHEDULE's set_settings writes it (one route).
        from app.agents.graph.pipeline.edit_first import then_branch

        if then_branch(state) is None:
            logger.info("[GRAPH:edit] a title or tags alone: on to SCHEDULE's set_settings")
            plan = plan.model_copy(update={"operations": [], "error_code": "calendar_ask",
                                           "error": plan.error or "a title or tags"})
    if plan.error and plan.error_code == "calendar_ask" and not plan.operations:
        from app.agents.graph.pipeline.edit_first import then_branch

        if then_branch(state) is None:  # an edit-first turn already goes on to its own branch
            logger.info("[GRAPH:edit] the planner read a calendar request: on to SCHEDULE")
            state[TO_SCHEDULE_KEY] = True
            return None, plan.error
    if plan.error:
        recovered = None
        if not retried and not plan.operations and has_posts and should_retry_false_post_error(state, plan):
            recovered = await _recover_false_error(ctx, plan)
        if recovered is None:
            if plan.error_code in ("needs_selection", "post_not_found", "out_of_range"):
                remember_post_question(state)  # a "which post?" answered next turn carries the change
            return None, plan.error
        plan = recovered
    if not plan.operations:
        if not has_posts:
            return None, NO_POSTS
        logger.error("[GRAPH:edit] planner planned nothing for the active posts after a retry",
                     extra=_log_extra(state, "edit_planner_empty_plan"))
        choices = board_choices(state)
        remember_post_question(state)
        return None, f"{UNCLEAR_EDIT}\n{choices}" if choices else UNCLEAR_EDIT.rstrip(":") + "."
    # A post id the model miscopied: resolved from the board, never by text; then
    # only the post the user named, when they named one.
    return scope_to_named_post(state, snap_post_ids(state, _this_turns_relative_lengths(state, plan))), None


async def _recover_false_error(ctx: Context, plan: EditPlan) -> Optional[EditPlan]:
    """Re-plan a refusal of a post that is on the board; None keeps the refusal."""
    state = ctx.state
    recovered = await replan_once(ctx, false_error_feedback(state, plan.error))
    if recovered:
        recovered = snap_post_ids(state, recovered)
    logger.warning(
        "[GRAPH:edit] planner error with active posts; retry recovered=%s",
        bool(recovered and recovered.operations),
        extra=_log_extra(state, "edit_planner_false_error"),
    )
    expected_post_id, _ = referenced_post_id(state, plan)
    if recovered and recovered.operations and (
        expected_post_id is None
        or all(op.post_id == expected_post_id for op in recovered.operations)
    ):
        return recovered
    candidate = recovered if recovered and recovered.output_language else plan
    fallback = all_posts_language_operations(state, candidate)
    if fallback:
        return candidate.model_copy(update={"operations": fallback, "error": ""})
    return None


def _percent_in_quote(percent: int, quote: str) -> bool:
    """A percent agrees with its quote: a quote with digits holds the number, as the user put it
    ("20% shorter" -> -20) or as its complement ("to 80% of its length" -> -20, "to 130%" -> 30); a
    quote in words ("twenty percent longer") passes on its span alone — the model read the words,
    QA FIX 2."""
    numbers = quote_numbers(quote)
    return not numbers or abs(percent) in numbers or 100 + percent in numbers


def _this_turns_relative_lengths(state: Any, plan: EditPlan) -> EditPlan:
    """An op's ``relative_length`` ("a bit shorter") or ``relative_percent`` ("20% shorter")
    sets a target only when its quote is a span of this turn's message, a percent agrees with
    the quote's digits (:func:`_percent_in_quote`) and no character number is named: the user's number
    always wins. A dropped target keeps the op's length change (``dropped_length_ask``): its reply is
    still code's measured lengths, never change_note (QA FIX 2)."""
    ops = []
    for op in plan.operations:
        if not (op.relative_length or op.relative_percent):
            ops.append(op)
            continue
        asked = op.relative_length or f"{op.relative_percent:+d}%"
        if plan.user_char_limit is not None:
            failed = "a character number named"
        elif not _quoted_in_forms(state, op.relative_length_quote):
            failed = f"quote {op.relative_length_quote!r} is not a span of this turn's message"
        elif op.relative_percent and not _percent_in_quote(op.relative_percent, op.relative_length_quote):
            failed = f"quote {op.relative_length_quote!r} holds another number"
        else:
            failed = ""
        if failed:
            logger.info(f"[GRAPH:edit] relative length {asked}: {failed}; target dropped")
            direction = relative_direction(op.relative_length, op.relative_percent)
            op = op.model_copy(update={"relative_length": "", "relative_percent": 0})
            op._dropped_length_ask = direction
        elif op.relative_percent and op.relative_length:
            op = op.model_copy(update={"relative_length": ""})  # the user's percent wins over the words
        ops.append(op)
    return plan.model_copy(update={"operations": ops})

