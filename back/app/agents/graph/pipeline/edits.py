"""Edit branch: planner resolves which posts to change, dispatch executes.

Content ops (polish, rewrite) stage a pending update — the post-run merge archives
the old copy; translate ops create NEW posts and never touch the original. Both
are the classic semantics, minus the callback machinery.

polish vs rewrite is the difference between "their post, fixed" and "a different
post": same persistence, different writer brief.
"""

import asyncio
import logging
from typing import Any, Optional
from uuid import uuid4

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.edit_briefs import (
    CONTENT_EDIT_OPS,
    KEEP_LANGUAGE,
    PART_BREAK,
    _build_edit_brief,
    _build_shrink_brief,
    _current_text_block,
    _limit_section,
    _longest,
    edit_profile, edit_rules, edit_skills,
)
from app.agents.graph.pipeline.authorization import button_intent, scope_to_selection
from app.agents.shared.selection import stored_ids
from app.agents.graph.pipeline.regeneration import remember_edit_corrections
from app.agents.graph.pipeline.edit_post_ids import (
    OTHER_POSTS_NOTE, dropped_note, others_edited, reference_posts_block,
)
from app.agents.graph.pipeline.edit_planner_recovery import board_choices
from app.agents.graph.pipeline.chat_source import chat_source_block
from app.agents.graph.pipeline.edit_versions import KEEP_EDIT_KEY, refresh_edited_versions
from app.agents.graph.pipeline.network_titles import (
    edited_post_title_rules,
    kept_title_section,
    retitle_on_new_language,
    run_retitle,
    title_brief_section,
    title_copy,
)
from app.agents.graph.pipeline.edit_drafts import write_saved_drafts
from app.agents.graph.pipeline.edit_length import (
    in_band, length_target, relative_band, relative_direction, relative_target, relative_words, target_miss,
    target_section,
)
from app.agents.graph.pipeline.edit_shape import check_shape, shape_feedback, shape_result, shape_section
from app.agents.graph.pipeline import edit_keep
from app.agents.graph.pipeline.edit_piece import piece_replaces_as_polish
from app.agents.graph.pipeline.lean_length import is_network_limit, keeps_room
from app.agents.graph.pipeline import post_media
from app.agents.graph.pipeline.post_photos import take_attach_notes
from app.agents.graph.pipeline.edit_op_conflicts import _split_conflicting_ops, run_in_post_order
from app.agents.graph.pipeline.edit_plan_resolution import NO_POSTS, resolve_edit_plan
from app.agents.graph.pipeline.edit_planner_recovery import (
    _quick_translation_operations,
    edit_planner_payload,
)
from app.agents.graph.pipeline.network_edit import (
    ADDED_ACCOUNTS_KEY, GUIDANCE_KINDS, NO_VERSION, ScopeRefusal, network_scope, note_version,
    take_added_account_notes, scope_brief_note, stage_network_version, version_limit, version_text,
)
from app.agents.graph.pipeline.plan_language import remember_chat_language
from app.agents.graph.pipeline.planner import stored_char_limit
from app.agents.graph.pipeline.schemas import EditOperation
from app.agents.graph.pipeline.thread_fit import over_default_entries
from app.agents.graph.pipeline.turn_headline import edit_done, edited_posts
from app.agents.graph.pipeline.turn_notes import EDIT_WEB_OFF_NOTE, shortfall_notes, shortfall_of
from app.agents.graph.pipeline.same_language import is_same_text, same_language_message
from app.agents.tools.post_language import clean_language, post_language
from app.agents.graph.pipeline.unchanged_edit import (
    MAX_UNCHANGED, is_unchanged, unchanged_feedback, unchanged_result, unchanged_summary,
)
from app.agents.graph.pipeline.writers import (
    FAILURE_REASONS,
    WriterBrief,
    run_writer_attempt,
    writer_model_choice,
    written_slug,
)
from app.agents.model_config import get_active_model_slugs
from app.agents.shared import turn_skills
from app.agents.slug_compat import normalize_model_slug, picked_model_slug, turn_model_slug
from app.agents.generation_turn import turn_char_limit
from app.agents.tools.post_core import (
    check_char_violation,
    format_char_rejection,
    get_post_by_id,
    persist_new_post,
    persist_post_update,
    resolve_char_limit,
)
from app.agents.graph.pipeline.length_cap import NOTHING_CHANGED, TEXT_UNCHANGED, on_main_version, unreachable_length
from app.services import turn_credits
from app.agents.tools.post_limits import (
    content_platform_for_turn, fitting_format, platform_cap_note, platform_caps, set_turn_destination,
    unknown_x_tier_note,
)

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 5
DEFAULT_FAILURE = "something went wrong while editing the post."
# The planner's id matched no board post even after edit_post_ids: no raw UUID to the user.
POST_NOT_FOUND = "I couldn't find that post — tell me its number in the list."


# ---------------------------------------------------------------------------
# Edit context + planner
# ---------------------------------------------------------------------------

async def edit_context_node(ctx: Context, node_input: Any):
    """Build the edit planner's input: full post texts straight from state, their media and the
    user's newest library files read (post_library)."""
    from app.agents.graph.pipeline import post_library

    await asyncio.gather(post_media.load(ctx.state), post_library.load(ctx.state))
    # In a thread: a post's account outside the chat is read from the database.
    return Event(output=await asyncio.to_thread(edit_planner_payload, ctx.state))


# ---------------------------------------------------------------------------
# Edit dispatch
# ---------------------------------------------------------------------------

def _named_writer_slugs(state: Any, post: dict[str, Any]) -> list[str]:
    """The models this edit names: the one its words name or the session's
    (the composer chip's), then the post's own."""
    named = [turn_model_slug(state), normalize_model_slug(post.get("model"))]
    return [slug for slug in named if slug]


def _writer_slug_for_post(state: Any, post: dict[str, Any]) -> Optional[str]:
    """An edit writes with the session's model, the one the chip names;
    the post's own model only when the session has none; then the first
    active row."""
    named = _named_writer_slugs(state, post)
    if named:
        return named[0]
    active = get_active_model_slugs()
    return active[0] if active else None


def _copy_acts(state: Any, writers: list[tuple[str, Optional[str]]]) -> dict[str, dict]:
    """New copies as ``turn_credits`` prices them, ``[(key, the model that writes it)]``: each at its own writer's."""
    picked = picked_model_slug(state)
    acts: dict[str, dict] = {}
    for key, slug in writers:
        acts |= turn_credits.on_subscription(
            turn_credits.post_acts([key], slug), slug, slug is not None and slug == picked)
    return acts


def _same_language(a: Optional[str], b: Optional[str]) -> bool:
    """Two language names that name the same language ("Spanish" / "spanish")."""
    a, b = clean_language(a), clean_language(b)
    return bool(a and b and a.casefold() == b.casefold())


def _stamped_same_language(post: Optional[dict], op: EditOperation) -> bool:
    """A translation into the language the post's own stamp (``post_language``) names: it makes no copy."""
    return op.op == "translate" and bool(post) and _same_language(post_language(post), op.target_language)


async def _run_edit_op(
    ctx: Context,
    op: EditOperation,
    index: int,
    user_char_limit: Optional[int] = None,
    persist: bool = True,
    char_limit_is_max: bool = True,
    references: Optional[list[int]] = None,
    other_posts: bool = False,
) -> dict[str, Any]:
    """Execute one edit op with the bounded char-limit retry loop; ``persist=False`` returns
    the written parts (kind "written") for the thread path to apply. ``char_limit_is_max``
    false: ``user_char_limit`` is a length to reach, not a cap (``edit_length``).
    ``references``: the plan's ``reference_positions``, whose text a content edit's writer reads;
    ``other_posts``: the plan changes another post's content too, edited apart (``OTHER_POSTS_NOTE``)."""
    state = ctx.state
    posts = list(state.get("posts", []))
    post = get_post_by_id(posts, op.post_id)
    if not post:
        # The planner named a post id that is not in state — a hallucinated or
        # stale id. The user's edit is dropped, so this must not stay silent.
        logger.error(
            f"[GRAPH:edit] op {index} targets unknown post {op.post_id} "
            f"(session has {[p.get('id') for p in posts]})",
            extra={"session_id": state.get("_session_id"), "user_id": state.get("_user_id"),
                   "post_id": op.post_id, "failure_kind": "edit_post_not_found"},
        )
        choices = board_choices(state)  # the posts to pick from
        return {"success": False, "reason": f"{POST_NOT_FOUND}\n{choices}" if choices else POST_NOT_FOUND}

    # A translation into the language the post is written in makes no copy: decided by the
    # post's own stamp when it has one (post_language), else by the writer's output below.
    known_language = post_language(post) if op.op == "translate" else None
    if _stamped_same_language(post, op):
        logger.info(f"[GRAPH:edit] op {index}: post already in {op.target_language} (its stamp), no copy")
        return {"success": True, "kind": "same_language", "language": op.target_language, "post_id": op.post_id}

    # May hit the DB for active model slugs — keep it off the event loop.
    slug = await asyncio.to_thread(_writer_slug_for_post, state, post)
    if not slug:
        logger.error(
            "[GRAPH:edit] no model available — the ai_models registry has no active slug",
            extra={"session_id": state.get("_session_id"), "user_id": state.get("_user_id"),
                   "failure_kind": "edit_no_model"},
        )
        return {"success": False, "reason": "no AI model available"}

    if op.op == "retitle":  # the post's title and/or tags alone, its text unchanged
        return await run_retitle(ctx, op, post, slug, index)

    # One network's or account's own version: its own text, limit and
    # staging (network_edit); the shared text and every other account stay as they were.
    scope = await asyncio.to_thread(network_scope, state, post, op)
    if isinstance(scope, ScopeRefusal):
        # Guidance (what would give the post that version, which account, or that it went out),
        # never "Failed:" (edit_finalize).
        return {"success": False, "reason": scope.reason, "failure_kind": scope.kind}
    if op.op == "replace":  # a text the user dictated: stored as they wrote it, no writer
        return _run_replace(state, op, post, scope)
    version = scope is not None
    current_text, thread_parts = version_text(scope) if version else _current_text_block(post)
    is_content_edit = op.op in CONTENT_EDIT_OPS
    if thread_parts:
        # EVERY op that touches a thread must see ALL of it. A content edit used to
        # get part 1 only, while persist_post_update re-saved the ORIGINAL tail: the
        # user asked to fix a typo / change the tone of their thread, parts 2..N came
        # back untouched, and the reply still said "Updated!". Silent half-application
        # is worse than a failure, so the reply shape is verified below.
        current = PART_BREAK.join(thread_parts)
        verb = "Translate every part" if op.op == "translate" else "Apply the instruction to the WHOLE thread"
        notes = (
            f"This is a THREAD of {len(thread_parts)} parts, separated by ---PART BREAK--- below. "
            f"{verb}; return the parts in `parts` (ordered, {len(thread_parts)} entries) and part 1 "
            "in `text`. Keep the same number of parts."
        )
        if is_content_edit:
            notes = f"{notes}\n{KEEP_LANGUAGE}"
    else:
        current = current_text
        notes = KEEP_LANGUAGE if is_content_edit else ""
    notes = f"{notes}\n{scope_brief_note(scope)}".strip() if scope is not None else notes
    if is_content_edit and other_posts:  # a move's or swap's other half is not this writer's
        notes = f"{notes}\n{OTHER_POSTS_NOTE}".strip()

    # A new limit replaces the post's stored limit after a valid edit.
    # Translation copies keep their existing limit behavior.
    # A stored limit the text is over no longer holds (an undo or a hand edit put a longer text
    # back): an edit naming no length is never cut to it, and the post keeps it no more.
    inherited_limit = stored_char_limit(state, post) if is_content_edit else None
    stale_limit = is_content_edit and bool(post.get("requested_char_limit")) and inherited_limit is None
    content_platform = scope.platform if version else content_platform_for_turn(state, post)
    # The post's own account caps it when it is not the chat's main one. A length to
    # reach caps nothing: the network's or the settings' limit stays the cap.
    named_cap = user_char_limit if char_limit_is_max else None
    # The chat's post format holds only a post that already keeps it: its limit with no number beside it, its
    # shape either way.
    card = fitting_format(state, thread_parts or current_text, content_platform)
    limit_card = card if user_char_limit is None else None
    char_limit, char_desc = version_limit(scope, named_cap, limit_card) if version else resolve_char_limit(
        state, named_cap if user_char_limit is not None else inherited_limit,
        content_platform, post, card=limit_card,
    )
    target = length_target(user_char_limit, char_limit_is_max, char_limit)
    # A content edit may ask for more from the chat's source ("add the rest of the list").
    profile = await asyncio.to_thread(edit_profile, state, post, op, scope if version else None)
    # The creator's instructions and skills for the text's account; may read the DB.
    skills_block = await asyncio.to_thread(edit_skills, state, op, post, scope if version else None)
    # The chat's source, and the posts the user named as a model or source for this one.
    source = "\n\n".join(block for block in (chat_source_block(state), reference_posts_block(
        state, references, op.post_id)) if block) if is_content_edit else ""
    base_brief = _build_edit_brief(op, current, notes, source, profile, skills_block, card)
    if is_content_edit:  # its writer reads this turn's skills: the reply names them
        turn_skills.record_used(state, turn_skills.TEXT_KINDS)
    # A post for a network whose post carries a title: a translation copy gets one in
    # its language; an edit of the post itself is asked too, its title kept unless the language changed.
    title_rules = (await asyncio.to_thread(edited_post_title_rules, state, post)
                   if op.op == "translate" or (is_content_edit and not version) else [])
    if title_rules:
        base_brief += "\n\n" + title_brief_section(title_rules)
        if op.title_tags == "none" and (kept := await asyncio.to_thread(kept_title_section, state, post)):
            base_brief += "\n\n" + kept
    source_len = _longest(current_text, thread_parts, content_platform)
    # A limit the user did not name this turn never cuts their own text in silence when one piece of
    # the post changes; a whole-post rewrite (language, tone) is briefed as before.
    keep = persist and edit_keep.is_keep_edit(
        is_content_edit, op.keeps_rest, char_limit, user_char_limit, bool(thread_parts))
    if keep and source_len > char_limit and not version:
        # A Length setting the text is over no longer holds it; its network's limit does (as).
        char_limit, char_desc = edit_keep.fitting_cap(
            platform_caps(state, content_platform, post), source_len) or (char_limit, char_desc)
    # A text already over its limit keeps its whole text over it: only the piece changes.
    stays_over = keep and source_len > char_limit
    network_limit = is_network_limit(char_limit, named_cap, inherited_limit, turn_char_limit(state),
                                     limit_card.max_chars if limit_card else None)
    # "a bit shorter" with no number: a target code sizes from this text, under the hard cap —
    # never over a number the user named, a piece-only edit or a thread (its parts differ).
    # A percentage ("20% shorter") is the planner's number, sized the same way.
    # Whether the reply is code's measured lengths is the planner's fact that the op changes the whole
    # post's length, its target kept or dropped (QA FIX 2: a dropped percent said change_note's
    # "20% longer" on a post that went +36%).
    whole_length = is_content_edit and user_char_limit is None and not op.keeps_rest
    length_ask = relative_direction(op.relative_length, op.relative_percent) or op.dropped_length_ask
    asks_length = whole_length and bool(length_ask)
    sized_here = asks_length and not thread_parts
    relative = relative_words(op.relative_length, op.relative_percent) if sized_here else ""
    asked = relative
    # An unchanged post's reply names the ask: a length ask in code's words, never the note's.
    asked_change = ((relative_words(op.relative_length, op.relative_percent) or length_ask) if asks_length
                    else getattr(op, "change_note", ""))
    band: Optional[tuple[int, int]] = None
    if relative and (sized := relative_target(source_len, op.relative_length, char_limit,
                                              op.relative_percent)) is not None:
        target, band = sized, relative_band(source_len, sized)
        logger.info(f"[GRAPH:edit] op {index}: {relative} on {source_len} chars -> target {target} "
                    f"(band {band[0]}-{band[1]}, cap {char_limit})")
    elif relative:
        logger.info(f"[GRAPH:edit] op {index}: {relative} on {source_len} chars, no room under cap {char_limit}")
    if target is not None:
        base_brief += target_section(target, char_limit, char_desc, content_platform, source_len, bool(thread_parts),
                                     asked=asked if band else "", band=band)
    elif keep:
        base_brief += (edit_keep.over_limit_section(char_limit, char_desc, source_len) if stays_over
                       else edit_keep.keep_limit_section(char_limit, char_desc, content_platform))
    elif char_limit is not None:
        base_brief += _limit_section(char_limit, char_desc, content_platform, source_len, network_limit)
    # The whole post's shape the user named (one sentence, two lines); a piece's is the instruction's.
    shape = op.whole_shape if is_content_edit else ""
    if shape:
        base_brief += shape_section(shape, bool(thread_parts))
    shaped: dict[str, Any] = {}

    feedback = ""
    last_category = ""
    # The user named a limit the post already meets: an unchanged result is the
    # right answer to it, and the reply says so.
    already_fits = user_char_limit is not None and (
        in_band(source_len, target) if target is not None else char_limit is not None and source_len <= char_limit)
    unchanged_seen = 0
    target_fed_back = False  # a length to reach is fed back once, then the result is kept
    # Best (shortest) char-limit-rejected output, for the final shrink attempt.
    best_over: Optional[tuple[str, Optional[list[str]]]] = None
    over_checks = 0  # a keep edit's checks of an over-limit result; its in-limit drop fed back once
    keep_fed_back = False
    # A kept text over the limit is sent back once to shorten what it adds; a move's text is the
    # user's own, so it is refused at once.
    room_fed_back = op.edit_reach == "move"
    room_over_len: Optional[int] = None  # the over-limit length a room feedback answered
    best_fit: Optional[tuple[str, list[str]]] = None  # a keep edit's in-limit result that cut text
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if attempt == MAX_ATTEMPTS and last_category == "char_limit" and best_over is not None and not keep:
            brief = _build_shrink_brief(*best_over, char_limit, char_desc, content_platform, keep=skills_block,
                                        network=network_limit)
        elif feedback:
            brief = (
                f"{base_brief}\n\n## PREVIOUS ATTEMPT REJECTED\n{feedback}\n"
                "Fix this and return the corrected text."
            )
        else:
            brief = base_brief
        run_id = f"edit{index}-try{attempt}"
        try:
            # Scope-isolate each parallel edit's brief (see writers.run_writer_attempt).
            # brief_only: the op's brief alone, never the user's whole message —
            # a multi-op turn ("Add English, Ukrainian translations.") would
            # otherwise reach every op's writer.
            # Only the session model a user picked is theirs; a post's own model
            # is the one it was written on (the composer's default too), and no
            # named model means the first active row: the system's choice.
            with writer_model_choice(slug is not None and slug == picked_model_slug(state)):
                parsed = await run_writer_attempt(ctx, slug, WriterBrief(brief, edit_rules(op, turn_skills.writing_style(state)), "edit"), run_id,
                                                  brief_only=True)
        except Exception:
            # Details go to the log/Analytics only — provider error strings
            # (URLs, model IDs, key fragments) must not reach the chat.
            logger.exception(f"[GRAPH:edit] writer run failed (op {index}, attempt {attempt})")
            if attempt == MAX_ATTEMPTS:
                return {"success": False, "reason": "the AI model failed to respond."}
            continue

        if parsed is None:
            feedback = (
                'Your reply could not be used as a complete post: the JSON may be malformed '
                'or wrapper syntax may have leaked into the post text. Respond ONLY with '
                'a single JSON object without wrapper syntax inside the text: '
                '{"text": "<full text>", "parts": null} (or a parts list for a thread).'
            )
            last_category = "invalid_json"
            continue

        content = (parsed.text or "").strip()
        new_parts: Optional[list[str]] = None
        if parsed.parts:
            cleaned = [p.rstrip() for p in parsed.parts if p and p.strip()]
            if len(cleaned) > 1:
                new_parts = cleaned
                content = cleaned[0]
            elif cleaned:
                content = cleaned[0]

        if not content:
            feedback = "The result was empty. Return the full text."
            last_category = "empty"
            continue

        # Translating a post into its own language returns the post: no copy. With the
        # post's language unknown (no stamp, or its text changed since) the writer's own
        # output is the evidence; a known one was compared before the writer ran.
        if op.op == "translate" and known_language is None and is_same_text(
            PART_BREAK.join(thread_parts) if thread_parts else current_text,
            PART_BREAK.join(new_parts) if new_parts else content,
        ):
            logger.info(f"[GRAPH:edit] op {index}: post already in {op.target_language}, no copy")
            return {"success": True, "kind": "same_language",
                    "language": op.target_language, "post_id": op.post_id}

        # An edit of a THREAD must come back as a thread. The brief asks for it
        # ("Keep the same number of parts") but nothing verified it, so a reply
        # with no `parts` was persisted as a plain single post and reported as
        # created — silently dropping parts 2..N of the user's thread.
        # A content edit is checked on the COUNT too: it overwrites the existing
        # post, so a short reply would delete parts and a long one would invent
        # them. Changing the part count is THREAD_EDIT's job, never this branch's.
        # translate keeps the looser rule (any 2+ parts) it shipped with — it
        # creates a new post, so a mismatch costs nothing that existed before.
        if thread_parts and (not new_parts or (is_content_edit and len(new_parts) != len(thread_parts))):
            returned = len(new_parts) if new_parts else 1
            feedback = (
                f"The post is a THREAD of {len(thread_parts)} parts but you returned {returned}. "
                f"Return EVERY part in `parts` (ordered, exactly {len(thread_parts)} entries) and "
                f"part 1 in `text`. Do not merge, drop or add parts. "
                f"(attempt {attempt}/{MAX_ATTEMPTS})"
            )
            last_category = "wrong_shape"
            continue

        if not thread_parts and new_parts:
            # A single post back as parts is joined and checked as one, never retried for its shape
            # (GPT-6 Luna did it 5 times running, 11; post_runs as W3); a translation too.
            logger.info(f"[GRAPH:edit] op {index}: a single post came back as {len(new_parts)} parts: joined")
            content, new_parts = "\n\n".join(p.strip() for p in new_parts), None

        kept_fit = False  # an earlier in-limit result taken in place of this over-limit one
        if char_limit is not None and not stays_over:
            violation = None
            for text in (new_parts or [content]):
                violation = check_char_violation(text, char_limit, content_platform)
                if violation:
                    feedback = format_char_rejection(
                        violation["length"], violation["over_by"], char_limit, char_desc, attempt,
                        content_platform, room=keeps_room(char_limit, network_limit),
                    )
                    break
            if violation and keep and best_fit is not None:  # an in-limit result is never traded for a refusal
                logger.info(f"[GRAPH:edit] op {index} attempt {attempt}: {violation['length']} chars; "
                            "the earlier in-limit result is kept, its cut named")
                content, new_parts, violation, kept_fit = best_fit[0], None, None, True
            if violation:
                last_category = "char_limit"
                # Show the writer the text it was rejected FOR (the create branch
                # already does this). Without it every retry re-derives from the
                # same brief and lands on the same over-limit result.
                feedback += f"\nYour previous attempt was:\n{content[:2000]}"
                if best_over is None or (_longest(content, new_parts, content_platform)
                                         < _longest(*best_over, content_platform)):
                    best_over = (content, new_parts)
                if keep and over_checks < edit_keep.MAX_OVER_CHECKS:
                    over_checks += 1
                    missing = await edit_keep.check_kept(state, op.instruction, current_text, content)
                    if missing == [] and room_fed_back:  # kept whole, shortened, still over: cannot fit
                        return edit_keep.wont_fit_result(state, op.post_id, violation["length"], char_limit,
                                                         content_platform)
                    if missing == []:  # the user's text whole: shorten only what is added, once
                        room_fed_back, room_over_len = True, violation["length"]
                        feedback += f"\n{edit_keep.room_feedback(char_limit, source_len)}"
                    elif missing:
                        feedback += f"\n{edit_keep.keep_feedback(missing, char_limit)}"
                logger.warning(
                    f"[GRAPH:edit] op {index} attempt {attempt} rejected: "
                    f"{violation['length']} chars, {violation['over_by']} over {char_limit}"
                )
                continue

        # A content edit that hands the post back as it stands is no edit: stage no
        # version (the merge would archive a copy of the same post) and say so.
        # Fed back once; a second identical result is believed.
        if is_content_edit and is_unchanged(current_text, thread_parts, content, new_parts):
            unchanged_seen += 1
            if unchanged_seen >= MAX_UNCHANGED or attempt == MAX_ATTEMPTS:
                logger.info(f"[GRAPH:edit] op {index} ({op.op}): post {op.post_id} unchanged after {attempt} attempt(s)")
                return unchanged_result(op.post_id, already_fits, asked_change)
            feedback = unchanged_feedback(op.instruction)
            last_category = "unchanged"
            continue

        cut: dict[str, Any] = {"cut": best_fit[1]} if kept_fit and best_fit else {}
        result_len = _longest(content, None, content_platform)
        if room_over_len is not None and not kept_fit and edit_keep.token_addition(
                result_len - source_len, room_over_len - source_len):
            # The room left took a token, not the change ("You?" for a closing question): refused.
            return edit_keep.wont_fit_result(state, op.post_id, room_over_len, char_limit, content_platform)
        if keep and not kept_fit and (stays_over or edit_keep.near_limit([source_len, result_len], char_limit)):
            missing = await edit_keep.check_kept(state, op.instruction, current_text, content)
            if missing and not keep_fed_back and attempt < MAX_ATTEMPTS:
                keep_fed_back = True
                best_fit = (content, missing)
                feedback = (f"{edit_keep.keep_feedback(missing, None if stays_over else char_limit)}\n"
                            f"Your previous attempt was:\n{content if stays_over else content[:2000]}")
                last_category = "kept"
                logger.info(f"[GRAPH:edit] op {index} attempt {attempt}: dropped {len(missing)} piece(s) of the post")
                continue
            if missing:  # dropped again: kept, and the reply names exactly what was cut
                cut = {"cut": missing, "cut_over": stays_over}

        if target is not None and not thread_parts and not target_fed_back and attempt < MAX_ATTEMPTS:
            miss = target_miss(_longest(content, None, content_platform), source_len, target, content_platform,
                               asked=asked if band else "", band=band)
            if miss:
                target_fed_back = True
                feedback, last_category = f"{miss}\nYour previous attempt was:\n{content[:2000]}", "target_length"
                logger.info(f"[GRAPH:edit] op {index} attempt {attempt}: missed the target of {target}")
                continue

        if shape and not kept_fit:  # a model checks the shape; a miss is fed back once, then said, never claimed
            verdict = await check_shape(content, new_parts, shape)
            if verdict and not verdict["meets"] and not shaped and attempt < MAX_ATTEMPTS:
                shaped = shape_result(shape, verdict)
                feedback = f"{shape_feedback(shape, verdict)}\nYour previous attempt was:\n{content[:2000]}"
                last_category = "shape"
                logger.info(f"[GRAPH:edit] op {index} attempt {attempt}: {verdict['actual']!r}, not {shape!r}")
                continue
            shaped = shape_result(shape, verdict)

        if op.op == "translate":
            new_post = persist_new_post(
                state, content, new_parts, written_slug(parsed, slug),
                translated_from=op.post_id,
                translation_language=op.target_language,
                content_platform=content_platform,
            )
            if title_rules and title_copy(parsed):  # stored by refresh_edited_versions (edit_versions)
                state[f"_pending_post:{new_post['id']}"] = {**new_post, **title_copy(parsed)}
            logger.info(f"[GRAPH:edit] translation created (op {index}): {new_post['id']}")
            return {"success": True, "kind": "created", "post_id": new_post["id"], "writer": slug, **shortfall_of(parsed)}

        if not persist:
            return {"success": True, "kind": "written", "post_id": op.post_id, "parts": new_parts or [content]}
        # A length asked for: the reply says the post's real length, never the planner's guess;
        # a relative one too ("shorter, about 15%" on a post cut 3%).
        lengths = ({"lengths": [source_len, _longest(content, None, content_platform)]}
                   if (user_char_limit is not None or asks_length) and not thread_parts and not new_parts else {})
        # The reply's words for a length ask are code's, never the planner's note ("20% shorter"
        # on a post cut 8%), and a network's version is named ("now 274" read as the Threads tab).
        said = {**({"length_ask": length_ask} if asks_length else {}),
                **({"network": scope.platform} if scope is not None else {})}
        if relative and lengths:
            logger.info(f"[GRAPH:edit] op {index}: {relative} result {lengths['lengths'][1]} chars "
                        f"(source {source_len}, target {target}, attempt {attempt})")
        if version:
            await asyncio.to_thread(stage_network_version, state, post, scope, new_parts or [content])  # reads accounts
            note_version(state, scope)
            return {"success": True, "kind": "updated", "post_id": op.post_id, **lengths, **said, **shaped, **cut,
                    **shortfall_of(parsed)}
        # For a thread, the NEW parts are persisted (verified above to match the
        # original count) — passing the ORIGINAL parts here is what silently kept
        # parts 2..N. For a single post `new_parts` is dropped: the edit branch
        # never converts a post into a thread (that is THREAD_EDIT).
        persist_post_update(
            state, op.post_id, content, new_parts if thread_parts else None,
            requested_char_limit=named_cap,  # a length to reach is no limit the post keeps,
            # and it ends the cap an earlier turn stored: "add an emoji" after it is no cut
            clear_char_limit=(user_char_limit is not None and not char_limit_is_max)
            or (stale_limit and user_char_limit is None),
            content_platform=content_platform,
            model_slug=written_slug(parsed, slug),
        )
        if language := clean_language(getattr(parsed, "language", None)):
            # The text changed, so the post's language stamp no longer holds; a generation's answer says the
            # language the writer wrote this edit in (``used``).
            from app.agents.generation_facts import note_post

            note_post(state, op.post_id, language=language)
        if keep:  # an account that shows this text word for word follows it by code (edit_versions)
            state[f"_pending_update:{op.post_id}"] = {**state[f"_pending_update:{op.post_id}"], KEEP_EDIT_KEY: True}
        if title_rules:  # the post now in another language: its title follows
            retitle_on_new_language(state, post, op.post_id, parsed, content, new_parts if thread_parts else None,
                                    asked=op.title_tags)
        logger.info(f"[GRAPH:edit] update staged (op {index}, {op.op}, attempt {attempt}): {op.post_id}")
        # A thread part past the built-in default where nothing caps it is said.
        over = over_default_entries(state, op.post_id, new_parts if thread_parts else None,
                                    {p.rstrip() for p in new_parts or []}) if char_limit is None else []
        return {"success": True, "kind": "updated", "post_id": op.post_id,
                **({"over_default": over} if over else {}), **lengths, **said, **shaped, **cut, **shortfall_of(parsed)}

    if unchanged_seen:
        # A valid result was the post itself; later tries failed otherwise.
        return unchanged_result(op.post_id, already_fits, asked_change)
    # Out of attempts. This is a user-visible dead end ("Failed: ...") that used to
    # leave no trace anywhere — log at ERROR so product analytics Error Tracking sees it.
    logger.error(
        f"[GRAPH:edit] op {index} exhausted {MAX_ATTEMPTS} attempts "
        f"(category={last_category or 'unknown'}, op={op.op}, limit={char_limit}, "
        f"source_len={source_len})",
        extra={
            "session_id": state.get("_session_id"),
            "user_id": state.get("_user_id"),
            "post_id": op.post_id,
            "failure_kind": f"edit_{last_category or 'unknown'}",
        },
    )
    return {"success": False, "reason": FAILURE_REASONS.get(last_category, DEFAULT_FAILURE)}


#: The reply when a dictated text is not the user's own words this turn: nothing is stored.
UNQUOTED_TEXT = ("I can only set a text you write out yourself in your message — send the exact words, "
                 "and nothing was changed.")


def _run_replace(state: Any, op: EditOperation, post: dict, scope: Any) -> dict[str, Any]:
    """``op="replace"``: the text the user dictated this turn stored as they wrote it —
    the span of their own message (``turn_quotes.exact_span_this_turn``), never the planner's copy
    and never a writer — as the scoped accounts' own version, else as the post's text (one post).
    A copy that is not their words stores nothing. A text over its network's limit is kept and said."""
    from app.agents.shared.turn_quotes import exact_span_this_turn
    from app.services.post_length import post_length

    span = exact_span_this_turn(state, op.instruction)
    text = (span or "").strip()
    if not text:
        logger.info(f"[GRAPH:edit] dictated text for {op.post_id} is not a span of this turn's message; refused")
        return {"success": False, "reason": UNQUOTED_TEXT, "failure_kind": NO_VERSION}
    if scope is not None:
        stage_network_version(state, post, scope, [text])
        note_version(state, scope)
        platform, limit = scope.platform, scope.limit
    else:
        platform = content_platform_for_turn(state, post)
        limit, _desc = resolve_char_limit(state, None, platform, post)
        persist_post_update(state, op.post_id, text, None, content_platform=platform)
        if len([p for p in post.get("parts") or [] if p and p.strip()]) > 1:  # the dictated text is the whole post
            state[f"_pending_update:{op.post_id}"] = {**state[f"_pending_update:{op.post_id}"], "parts": None}
    length = post_length(platform, text)
    if limit and length > limit:
        from app.agents.shared.networks import network_name

        notes = list(state.get(ADDED_ACCOUNTS_KEY) or [])
        state[ADDED_ACCOUNTS_KEY] = [*notes, f"Your text is {length:,} characters, over {network_name(platform)}'s "
                                     f"{limit:,} limit — I kept it as you wrote it; shorten it before it goes out."]
    logger.info(f"[GRAPH:edit] dictated text staged for {op.post_id} ({'version' if scope else 'post'}, {length} chars)")
    return {"success": True, "kind": "updated", "post_id": op.post_id,
            **({"network": scope.platform} if scope is not None else {})}


def _scope_to_selection(
    state: Any, operations: list[EditOperation], target_quote: Optional[str] = None
) -> list[EditOperation]:
    """Drop ops aimed at posts other than the selected one.

    "Everything the user says applies ONLY to this selected post" was three
    sentences of prompt in three context nodes and nothing in code. A planner
    that ignores it edits posts the user never pointed at — and the user's own
    hand-edited text is what gets overwritten. Enforce the invariant here, where
    it cannot be talked out of.

    Only a FAN-OUT is a violation: a single op on another post is the planner
    resolving an explicit reference ("make the second one shorter" while post 1
    is selected), and a plan whose ``target_quote`` (the user's words naming the
    other posts) appears in this turn's message is not scoped at all. Both
    exemptions live in the shared helper, which the manage branch applies to
    removals on exactly the same terms.
    """
    return scope_to_selection(
        state, operations, lambda op: op.post_id, branch="edit", target_quote=target_quote
    )


def own_instructions(state: Any, operations: list[EditOperation], results: list[dict]) -> dict[str, str]:
    """Each changed post's own instruction, by id (a translation's by its new post's), for its networks' versions:
    "make post 1 shorter and end post 2 with …" told post 1's versions to end so too. {} for a message that asks one
    edit alone, whose exact words the versions keep: one post, in no chat v2 batch of several actions."""
    from app.agents.graph.agent_v2.apply_tool import BATCH_KEY
    from app.agents.shared.constants import RUN_SCOPE_KEY

    batch = state.get(BATCH_KEY) if state.get(RUN_SCOPE_KEY) else None
    actions = (batch.get("actions") if isinstance(batch, dict) else None) or []
    if len({op.post_id for op in operations}) < 2 and len(actions) < 2:
        return {}
    own: dict[str, list[str]] = {}
    for op, result in zip(operations, results):
        if result.get("kind") in ("updated", "created") and op.instruction.strip():
            own.setdefault(str(result["post_id"]), []).append(op.instruction.strip())
    return {post_id: "\n".join(dict.fromkeys(asked)) for post_id, asked in own.items()}


async def edit_dispatch_node(ctx: Context, node_input: Any):
    """Execute an EditPlan: all operations in parallel."""
    quick_operations = _quick_translation_operations(ctx.state)
    if quick_operations is not None:
        logger.info("[GRAPH:edit] quick translate: %d op(s), planner plan ignored", len(quick_operations))
    plan = None
    if quick_operations is None:
        plan, error = await resolve_edit_plan(ctx, node_input)
        if error:
            return Event(output={"updated": 0, "created": 0, "failed": 0, "error": error})
    if quick_operations == []:
        if not ctx.state.get("posts"):
            return Event(output={"updated": 0, "created": 0, "failed": 0, "error": NO_POSTS})
        return Event(output={"updated": 0, "created": 0, "failed": 0,
                             "error": "Translations in the requested language already exist for every original post."})
    set_turn_destination(
        ctx.state,
        plan.destination_platform if plan and quick_operations is None else None,
        plan.destination_quote if plan and quick_operations is None else None,
    )
    operations = quick_operations if quick_operations is not None else list(plan.operations)
    if quick_operations is not None or plan.scope != "all":  # "all my posts" keeps every post
        operations = _scope_to_selection(ctx.state, operations, plan.target_quote if plan else None)
    operations = piece_replaces_as_polish(ctx.state, operations)  # one piece is never the whole new text
    runnable, rejected = _split_conflicting_ops(operations)
    user_limit = plan.user_char_limit if plan and quick_operations is None else None
    references = list(plan.reference_positions) if plan and quick_operations is None else []
    is_max = bool(plan is None or plan.char_limit_is_max)
    logger.info(f"[GRAPH:edit] executing {len(runnable)} edit op(s) "
                f"(reach {','.join(op.edit_reach for _index, op in runnable)}), {len(rejected)} rejected"
                + (f"; length {user_limit} as a {'cap' if is_max else 'target'}" if user_limit else ""))
    # A length the post's network cannot take is refused before a writer runs: no charge.
    # A ceiling ("keep it under 300") is no length to reach: the cap holds it.
    target = None if is_max else user_limit
    if refusal := unreachable_length(ctx.state, target, [op for _index, op in runnable]):
        # What the turn already did to the post's media (a photo on or off, an image to draw) is said
        # with it, never "Nothing was changed".
        media = take_attach_notes(ctx.state)
        if media:
            refusal = " ".join([*media, refusal.replace(NOTHING_CHANGED, TEXT_UNCHANGED)])
        return Event(output={"updated": 0, "created": 0, "failed": 0, "error": refusal})
    # A translation's copy is a new post: its price is reserved with the message's, before a writer runs.
    # One into the language the post's stamp names makes no copy and reserves none.
    posts_now = ctx.state.get("posts") or []
    copies = [op for _index, op in runnable
              if op.op == "translate" and not _stamped_same_language(get_post_by_id(posts_now, op.post_id), op)]
    writers = await asyncio.to_thread(lambda: [
        (f"writer:{uuid4().hex}", _writer_slug_for_post(ctx.state, get_post_by_id(posts_now, op.post_id) or {}))
        for op in copies])
    hold = await turn_credits.reserve(_copy_acts(ctx.state, writers), chat=True)
    if isinstance(hold, turn_credits.Shortfall):
        return Event(output={"updated": 0, "created": 0, "failed": 0, "error": turn_credits.refusal_line(hold),
                             "error_code": turn_credits.CREDIT_LIMIT})
    ctx.state[ADDED_ACCOUNTS_KEY] = None
    planned = [op for _index, op in runnable]

    try:  # an op that raises releases the reservation at once, never held to the turn's end
        results = await run_in_post_order(
            runnable, lambda index, op: _run_edit_op(
                ctx, op, index, user_char_limit=user_limit, char_limit_is_max=is_max, references=references,
                other_posts=others_edited(planned, op.post_id, CONTENT_EDIT_OPS)),
        )
        results.extend(rejected)
        # A change that cannot fit, or a move or swap half that failed any way: nothing changes and no
        # charge; an every-post add stands on the posts it fit, the reply naming the rest.
        refusal, unfit = edit_keep.wont_fit_split(
            ctx.state, results, linked=any(op.edit_reach == "move" for op in planned),
            post_ids=[op.post_id for op in planned])
        if not refusal:
            hold.settle(ctx.state, _copy_acts(ctx.state, [
                (f"post:{r['post_id']}", r.get("writer")) for r in results
                if r.get("success") and r.get("kind") == "created"]))
    finally:
        hold.release()
    if refusal:
        media = take_attach_notes(ctx.state)
        if media:
            refusal = " ".join([*media, refusal.replace(NOTHING_CHANGED, TEXT_UNCHANGED)])
        return Event(output={"updated": 0, "created": 0, "failed": 0, "error": refusal})
    from app.services.sessions.accounts import NETWORK_VERSIONS_KEY

    versions_before = int(ctx.state.get(NETWORK_VERSIONS_KEY) or 0)
    version_notes = await refresh_edited_versions(  # the other networks follow the edit
        ctx, instructions=own_instructions(ctx.state, planned, results))
    version_notes += await write_saved_drafts(ctx.state)  # a saved card's draft follows it (edit_drafts)
    version_notes = take_attach_notes(ctx.state) + version_notes  # chat photos it put on a post (post_photos)
    version_notes = take_added_account_notes(ctx.state) + version_notes  # "and for Bluesky too"

    same_language = same_language_message(results)
    summary = {
        "updated": sum(1 for r in results if r.get("success") and r.get("kind") == "updated"),
        "created": sum(1 for r in results if r.get("success") and r.get("kind") == "created"),
        "failed": sum(1 for r in results if not r.get("success") and not edit_keep.is_unfit(r)),
        "failures": [r.get("reason", "unknown error") for r in results
                     if not r.get("success") and not edit_keep.is_unfit(r)],
        **unchanged_summary(ctx.state, results),
    }
    guidance = [r.get("reason") for r in results if not r.get("success") and r.get("failure_kind") in GUIDANCE_KINDS]
    if guidance:  # a missing version, a which-account ask, a sent one: guidance, never "Failed:" (edit_finalize)
        summary["guidance"] = guidance
    edit_done(ctx.state, [op for _index, op in runnable], results)  # the reply's line (turn_headline)
    # A typed change of a post's text is one more correction of its stored original, for the
    # writers that write from it ("closer to my original", a correction).
    changed = {str(r.get("post_id")) for r in results if r.get("success") and r.get("kind") == "updated"}
    if not button_intent(ctx.state) and (recorded := remember_edit_corrections(
            ctx.state, [op.post_id for op in planned if op.op in CONTENT_EDIT_OPS and str(op.post_id) in changed],
            str(ctx.state.get("_turn_message") or ""))):
        logger.info(f"[GRAPH:edit] correction kept with the original of {recorded}")
    over = [entry for r in results if r.get("success") for entry in r.get("over_default") or []]
    if over:
        summary["over_default"] = over
    if plan and plan.user_char_limit and (summary["updated"] or summary["created"]):
        for op in operations:
            source = get_post_by_id(ctx.state.get("posts") or [], op.post_id)
            if not on_main_version(ctx.state, source, [op.network]):  # another version's own limit
                continue
            platform = content_platform_for_turn(ctx.state, source)
            limit, _desc = resolve_char_limit(ctx.state, plan.user_char_limit, platform, source)
            note = platform_cap_note(ctx.state, plan.user_char_limit, limit, platform, source)
            if note:
                summary["notes"] = [note]
                break
    x_note = unknown_x_tier_note(ctx.state, edited_posts(ctx.state, results))
    if x_note:
        summary["notes"] = [*(summary.get("notes") or []), x_note]
    if shortfall_notes(results):
        summary["notes"] = [*(summary.get("notes") or []), *shortfall_notes(results)]
    if cut := edit_keep.cut_notes(ctx.state, results):  # what a fit cut of the user's text
        summary["notes"] = [*(summary.get("notes") or []), *cut]
    if unfit:  # the posts an every-post add did not fit
        summary["notes"] = [*(summary.get("notes") or []), *unfit]
    if version_notes:
        summary["notes"] = [*(summary.get("notes") or []), *version_notes]
    if plan and plan.web_requested and (summary["updated"] or summary["created"]):
        summary["notes"] = [*(summary.get("notes") or []), EDIT_WEB_OFF_NOTE]
    if summary["updated"] and (dropped := dropped_note(ctx.state)):
        summary["notes"] = [*(summary.get("notes") or []), dropped]  # posts the scope left out
    if same_language:
        if not (summary["updated"] or summary["created"] or summary["failed"]):
            # Nothing made: a clear answer, and the turn is not charged (an error is a no-op).
            logger.info("[GRAPH:edit] done: every translation was the post's own language")
            return Event(output={"updated": 0, "created": 0, "failed": 0, "error": same_language})
        summary["notes"] = [*(summary.get("notes") or []), same_language]
    original_ids = {
        post.get("id") for post in ctx.state.get("posts", [])
        if post.get("id") and not post.get("translated_from")
    }
    if (
        quick_operations is None
        and plan is not None
        and plan.output_language
        and not stored_ids(ctx.state)  # an edit of the ticked posts is never the chat's language
        and original_ids
        and original_ids.issubset({op.post_id for op in operations})
        and all(op.op == "rewrite" for op in operations)
        and summary["updated"] > 0
        and summary["failed"] == 0
    ):
        remember_chat_language(ctx.state, plan.output_language, plan.output_language_quote)
    if (planned and all(op.op == "replace" for op in planned) and summary["updated"] and not summary["failed"]
            and int(ctx.state.get(NETWORK_VERSIONS_KEY) or 0) == versions_before):
        # Only the user's own words went on, no writer ran (no version re-adapted): not billed.
        # A new post asked with it still bills as any create (edit_first).
        from app.agents.graph.pipeline.edit_first import then_branch
        from app.agents.graph.pipeline.usage_state import mark_noop

        if then_branch(ctx.state) != "CREATE":
            mark_noop(ctx.state)
    logger.info(f"[GRAPH:edit] done: {summary}")
    return Event(output=summary)
