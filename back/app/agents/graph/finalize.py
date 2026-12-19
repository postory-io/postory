"""Deterministic final-response composers for the pipeline branches.

The classic engine forced "Created!"/"Updated!"/"Failed: ..." through
after_model_callback response rewriting; here the branch result is summarized
by plain code, emitted as the run's last user-facing content event — in the
language the user wrote in (``reply_language.localize_reply``; English costs
no call). Billing (``mark_noop``) is decided before and never by the translation.
"""

import asyncio
import logging
from typing import Any
from uuid import UUID

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline import edit_first
from app.agents.graph.pipeline.edit_plan_resolution import TO_SCHEDULE_KEY
from app.agents.graph.pipeline.sticky_language import sticky_language_line
from app.agents.graph.pipeline.thread_fit import over_default_line
from app.agents.graph.pipeline.turn_headline import create_headline, edit_headline, lost_all
from app.agents.graph.pipeline.unchanged_edit import unchanged_message
from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.reply_language import localize_reply, reply_language
from app.agents.graph.manage_finalize import _coerce_summary

logger = logging.getLogger(__name__)

# The platforms whose posts make a creator profile (voice, usual subjects).
_PROFILE_PLATFORMS = ("x", "threads")


async def create_finalize_node(ctx: Context, node_input: Any):
    """Compose the user-facing reply for the creation branch."""
    summary = _coerce_summary(node_input)
    if summary.get("needs_topic"):
        summary = {**summary, "account_gap": await asyncio.to_thread(_account_gap, ctx.state)}
    message, localize = _create_message(ctx, summary)
    if summary.get("created") and not summary.get("error"):  # a new post that won't go out: one line
        from app.agents.graph.pipeline.blocker_line import create_line

        if line := await create_line(ctx.state):
            message = f"{message}\n\n{line}"
    if localize:
        message = await localize_reply(ctx.state, message, verbatim=summary.get("verbatim"))  # create_place's pinned lines
    if summary.get("facts_question") and summary.get("created"):
        # The planner's question, after the draft (dispatch), in whatever language it
        # wrote: into the reply's.
        question = await localize_reply(ctx.state, str(summary["facts_question"]), model_written=True)
        message = f"{message}\n\n{question}"
    # A change to a board post asked with the new post ran first: its reply leads.
    return Event(message=edit_first.create_reply(ctx.state, message))


def _create_message(ctx: Context, summary: dict[str, Any]) -> tuple[str, bool]:
    """(the English reply, whether it still needs localizing)."""
    # Link extraction failure short-circuit — relay the error (classic rule:
    # never web-search as a fallback). No post made → don't charge.
    link_error = summary.get("link_error")
    if link_error:
        mark_noop(ctx.state)
        return str(link_error), True

    # A FORMAT create that named board posts formatted them in place (dispatch, format_turn): its
    # lines; the turn's credit is the format bill's.
    if summary.get("formatted_reply"):
        return str(summary["formatted_reply"]), True

    # Guard error (no account, no model, unparseable request) → nothing made.
    error = summary.get("error")
    if error:
        mark_noop(ctx.state)
        return str(error), True

    # No topic from the user and nothing known about them: ask, don't invent.
    if summary.get("needs_topic"):
        mark_noop(ctx.state)
        return _topic_ask(summary.get("account_gap")), True

    created = summary.get("created", 0)
    failed = summary.get("failed", 0)
    failures = summary.get("failures") or []
    note = summary.get("note") or ""
    archived = summary.get("archived", 0)

    if summary.get("archive_offered"):
        # A typed remove that reached CREATE: nothing archived, the offer's button does it.
        from app.agents.graph.pipeline.archive_offer import offer_text, offered_posts

        mark_noop(ctx.state)
        message = offer_text(ctx.state, offered_posts(ctx.state))
    elif not created and not failed and "archived" in summary:
        # Pure remove via the CREATE backstop (count=0 explicit): nothing was (or
        # should have been) written, so this turn is about the archive only —
        # never a generation failure. `archived == 0` means the target was already
        # gone (e.g. archive_first="selected" with a stale selection): say so
        # instead of blaming the writer. Not billed either way.
        mark_noop(ctx.state)
        message = "Moved to archive." if archived else "There was nothing to remove — that post is already gone."
    elif created and not failed:
        message = create_headline(ctx.state, summary) or "Created!"
    elif created and failed:
        reason = failures[0] if failures else "unknown error"
        message = f"Created {created} post(s) — {failed} failed: {reason}"
    else:
        # Nothing produced (all writers failed) — the user got no post; don't charge.
        mark_noop(ctx.state)
        reason = failures[0] if failures else "something went wrong while generating your post."
        message = f"Failed: {reason}"

    # The notes channel: decisions the turn made on the user's behalf (topic
    # chosen, posts replaced, count clamped, research unavailable). `note` is
    # the legacy single-slot field and is folded in by _turn_notes.
    notes = [n for n in (summary.get("notes") or []) if n]
    if not notes and note:
        notes = [note]
    sticky = summary.get("sticky_language")
    if sticky and created:
        notes.append(sticky_language_line(
            str(sticky), reply_language(ctx.state), summary.get("sticky_account")))
    if notes:
        # One paragraph each: the chat's markdown runs single line breaks together.
        message = message + "\n\n" + "\n\n".join(notes)

    logger.info(f"[GRAPH] create_finalize: {message[:200]}")
    return message, True


def _account_gap(state: Any) -> str:
    """Why the creator profile is empty: "picked" (an account is chosen in this
    chat and simply has nothing yet), "pick" (an X or Threads account is
    connected but none chosen here) or "connect" (none connected)."""
    if state.get("social_connection_id"):
        return "picked"
    user_id = state.get("_user_id")
    if not user_id:
        return "connect"
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.services.plan_limits import paused_connection_ids

    db = SessionLocal()
    try:
        query = db.query(SocialConnection.id).filter(
            SocialConnection.user_id == UUID(str(user_id)),
            SocialConnection.platform.in_(_PROFILE_PLATFORMS),
        )
        paused = paused_connection_ids(db, UUID(str(user_id)))  # not connected to the chat
        if paused:
            query = query.filter(SocialConnection.id.notin_(paused))
        connected = db.query(query.exists()).scalar()
    finally:
        db.close()
    return "pick" if connected else "connect"


def _topic_ask(account_gap: str | None) -> str:
    """The "what should it be about?" reply, its account line fitted to the gap."""
    message = (
        "Happy to write — what should it be about?\n\n"
        "Give me a topic, paste your own notes, or drop a link and I'll turn it into posts."
    )
    if account_gap == "pick":
        return message + (
            " If you pick your X or Threads account in the chat, I'll also read its past posts so the new ones fit it."
        )
    if account_gap == "picked":
        return message
    return message + " If you connect your X or Threads account, I'll also read its past posts so the new ones fit it."


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


async def edit_finalize_node(ctx: Context, node_input: Any):
    """Compose the user-facing reply for the edit branch."""
    summary = _coerce_summary(node_input)

    # Guard error (unparseable edit, nothing to edit, planner error) → nothing done.
    error = summary.get("error")
    if error and ctx.state.get(TO_SCHEDULE_KEY):
        # A calendar request the router sent here ("…" after a schedule): SCHEDULE answers it.
        ctx.state[TO_SCHEDULE_KEY] = False
        ctx.state["_turn_intent"] = "SCHEDULE"
        return Event(route="SCHEDULE")
    if error:
        mark_noop(ctx.state)  # a planner's error is model-written: into the reply's language, English too
        # A new post asked with the edit is still written; the error leads its reply.
        if await edit_first.hand_on(ctx.state, str(error), False, model_written=True):
            return Event(route="CREATE")
        if edit_first.then_branch(ctx.state):
            error = f"{error}\n\n{edit_first.NOT_SAVED_LINE}"
        error = await localize_reply(ctx.state, str(error), model_written=True)
        return Event(message=edit_first.edit_reply(ctx.state, error, False))  # after an open: its reply leads

    updated = summary.get("updated", 0)
    # Every updated post's edit lost to a save made elsewhere: its card keeps the save.
    lost = bool(updated) and lost_all(ctx.state)
    created = summary.get("created", 0)
    failed = summary.get("failed", 0)
    failures = summary.get("failures") or []
    unchanged = summary.get("unchanged", 0)

    # A network the post has no version on: what would give it one, never "Failed:".
    guidance = bool(failed) and len(summary.get("guidance") or []) == failed
    if failed and not (updated or created):
        # Nothing changed — the user got no edit; don't charge.
        mark_noop(ctx.state)
        reason = failures[0] if failures else "something went wrong."
        message = _sentence(reason) if guidance else f"Failed: {reason}"
    elif unchanged and not (updated or created):
        # Every writer handed its post back as it stood: no version was kept,
        # so no "Updated!" and no charge.
        mark_noop(ctx.state)
        message = unchanged_message(summary, alone=True)
    elif created and not updated:
        # Translations produce new posts: the line names each one (turn_headline).
        message = edit_headline(ctx.state) or "Created!"
    elif failed:
        reason = failures[0] if failures else "unknown error"
        headline = edit_headline(ctx.state)
        if guidance:
            message = " ".join(line for line in (headline or ("" if lost else "Updated!"), _sentence(reason)) if line)
        elif headline or lost:
            message = " ".join(line for line in (headline, f"{failed} post(s) failed: {reason}") if line)
        else:
            message = f"Updated — but {failed} post(s) failed: {reason}"
    elif lost:
        # Every edit lost to a save made elsewhere (edit_drafts): no "Updated!", its notes say it.
        message = ""
    else:
        # What changed, post by post; thread parts left past the built-in default.
        headline = edit_headline(ctx.state)
        over = over_default_line(summary.get("over_default") or [], lead="Heads-up: " if headline else "Updated — ")
        message = " ".join(line for line in (headline, over) if line) or "Updated!"

    notes = summary.get("notes") or []
    if notes and (updated or created or unchanged):  # unchanged: a web ask's note too
        message = "\n\n".join([message, *notes] if message else notes)  # a paragraph each, as above
    if unchanged and (updated or created or failed):
        # Mixed turn: name the posts that stayed as they were.
        message += "\n\n" + unchanged_message(summary, alone=False)

    if (updated or created) and not edit_first.then_branch(ctx.state):  # an edited post that won't go out
        from app.agents.graph.pipeline.blocker_line import edit_line

        if line := await edit_line(ctx.state):
            message += f"\n\n{line}"
    logger.info(f"[GRAPH] edit_finalize: {message[:200]}")
    # A save or schedule asked with the edit (pipeline/edit_first.py) runs next and leads with this.
    then = await edit_first.hand_on(
        ctx.state, message, bool(updated or created or unchanged), model_written=bool(failures))
    if then:
        return Event(route=then)
    if edit_first.then_branch(ctx.state):
        message += f"\n\n{edit_first.NOT_SAVED_LINE}"
    message = await localize_reply(ctx.state, message, model_written=bool(failures))
    return Event(message=edit_first.edit_reply(ctx.state, message, bool(updated or created)))
