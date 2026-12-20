"""Agent runner service for processing messages with ADK agents."""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from google.genai import types

from app.config import settings
from app.services import analytics

# NOTE: app.agents.graph is imported lazily inside the functions below —
# graph modules import app.services.* helpers, and this module is imported
# eagerly from app/services/__init__, so a top-level import would be circular.
from app.agents.model_config import refresh_model_configs
from app.agents.shared.constants import MODEL_BEFORE_ONE_OFF_KEY, MODEL_NEXT_KEY
from app.agents.shared.selection import (
    SELECTED_ID_KEY, SELECTED_IDS_KEY, growth_reset_delta, selection_delta, stored_ids,
)
from app.agents.tools.in_progress import clear_in_progress
from app.agents.tools.post_order import place_pending_posts
from app.services.adk_session import (
    get_session_service,
    update_session_state,
    mark_session_busy,
    mark_session_idle,
    APP_NAME,
    STATE_ONLY_SESSION,
)

from app.services.agent_error import AgentError
from app.services.agent_runner_cleanup import (
    sync_thread_shadow_posts,
    validate_restored_shadow_posts,
)
from app.services.agent_run_rescue import (
    RESCUE_CANCELLED as RESCUE_CANCELLED,
    RESCUE_TIMEOUT as RESCUE_TIMEOUT,
    RESCUE_FAILED as RESCUE_FAILED,
    build_rescue_delta as build_rescue_delta,
    format_rescue_message as format_rescue_message,
    rescue_incomplete_run as rescue_incomplete_run,
)
from app.services.agent_tracking import model_id, track_generation
from app.agents.retrying_llm import ROUTE_METADATA_KEY
from app.services.agent_turn_model import AnsweringModel
from app.services.agent_turn_timing import RunClock
from app.services.agent_queued_deltas import flush_queued_deltas_inline
from app.services.agent_runner_cache import (  # noqa: F401 (the runner cache's names, kept here)
    _get_workflow, _runners, _v2_arg, _workflows, get_runner, reset_graphs, reset_runner,
)
from app.services.llm import local_ai
from app.services.loop_safe_locks import run_off_loop
from app.services.sessions.accounts import NETWORK_VERSIONS_KEY
from app.services.sessions.post_updates import merge_post_update

logger = logging.getLogger(__name__)


def agent_v2_turn(state: Any, earlier_turn: bool = False) -> bool:
    """Whether this turn runs agent v2's graph while ``settings.agent_v2_enabled`` is
    on (on for everyone), for a turn acting for its user (``_turn_user``):
    every turn of a Home chat (``studio_source`` "agent"), and every turn after the first of a chat a
    card began (``CARD_SOURCES``: idea, link, draft; ``earlier_turn``: the chat holds a user message
    already), so a follow-up there talks to the same one agent. That first
    turn — the card's, a feed item's or an AI app's generation — and every other chat: today's graph."""
    from app.agents.generation_turn import generation_id
    from app.agents.shared.state_helpers import CARD_SOURCES
    from app.services.networks.registry import acting_user

    if generation_id(state) is not None:  # its rules are v2's: it never runs the older graph
        return acting_user() is not None
    if not settings.agent_v2_enabled or not state:
        return False
    # The chat's own source, never the turn's mode (``state_helpers.get_studio_source``).
    source = state.get("studio_source")
    if source != "agent" and not (source in CARD_SOURCES and earlier_turn):
        return False
    return acting_user() is not None


async def _earlier_turn(user_id: UUID, session_id: str, state: Any) -> bool:
    """``agent_v2_turn``'s turn index, read only where it decides: a card's chat with v2 on."""
    from app.agents.shared.state_helpers import CARD_SOURCES

    if not settings.agent_v2_enabled or not state or state.get("studio_source") not in CARD_SOURCES:
        return False
    from app.services.adk_session_queries import has_user_message

    return await has_user_message(user_id, session_id, get_session_service())


def v2_turn_delta(state: Any, v2: bool) -> dict:
    """The turn's mode for the graph's gates (``state_helpers.AGENT_V2_TURN_KEY``), written with the
    user event only when it changes: a card's chat turns to v2 at its second turn, and back to today's
    graph if the flag goes off."""
    from app.agents.shared.state_helpers import AGENT_V2_TURN_KEY

    return {} if bool((state or {}).get(AGENT_V2_TURN_KEY)) == v2 else {AGENT_V2_TURN_KEY: v2}


#: Agent v2's answering agent (``agent_v2.workflow.CHAT_AGENT_NAME``): its route is the turn's model
#: when no writer ran.
V2_REPLY_AUTHOR = "chat_agent"


def v2_answered_model(
    writers: Optional[dict[str, str]], reply_route: Optional[str], asked: Optional[str]
) -> Optional[str]:
    """The model a v2 turn's request row names (the model that answered): the catalogue row
    of the writer that ran, whatever slug it ran on (an edit writes on the post's model when the
    session has none, ``edits._writer_slug_for_post``) — its route's row, else its node's slug — else the
    agent's own model (its OpenRouter id, no catalogue row: "google/gemini-4-hydrogen"); None when
    neither answered. ``writers`` is each ``writer_*`` author's last route, in the order they answered: posts of one
    turn written by different models (each named in the message) name them all, "grok, sonnet"."""
    from app.agents.gemini_direct import route_model_id
    from app.agents.graph.pipeline.writers import slug_from_writer_name
    from app.agents.model_config import OPENROUTER_ROUTE_PREFIX
    from app.services.agent_turn_model import answered_slug

    if writers:
        rows = [answered_slug(route, own) or own
                for route, own in ((route, slug_from_writer_name(author)) for author, route in writers.items())]
        return ", ".join(dict.fromkeys(row for row in rows if row))[:100] or None
    if reply_route:
        # Either route of the chat agent model names it as OpenRouter does (gemini_direct.route_model_id).
        return route_model_id(reply_route.removeprefix(OPENROUTER_ROUTE_PREFIX))[:100]
    return None


def _turn_user(user_id: UUID) -> Any:
    """Whom a turn acts for, as the networks read it (``registry.acting_user``):
    the user's admin and app-reviewer flags, so a network in preview is a
    provider in their turn. None when unread: public networks only."""
    from types import SimpleNamespace

    from app.database import SessionLocal
    from app.models.user import User

    try:
        db = SessionLocal()
        try:
            row = db.query(User.is_admin, User.is_app_reviewer, User.agent_preferences).filter(User.id == user_id).first()
        finally:
            db.close()
    except Exception:  # noqa: BLE001 — the turn runs on the public networks
        logger.warning("[RUNNER] preview access not read for user %s", user_id, exc_info=True)
        return None
    if row is None:
        return None
    return SimpleNamespace(id=user_id, is_admin=bool(row[0]), is_app_reviewer=bool(row[1]), agent_preferences=row[2])


_UNREAD_USER = object()


async def run_agent(
    session_id: str,
    user_id: UUID,
    message: str,
    run_token: str | None = None,
    turn_outcome: Optional[dict[str, Any]] = None,
    *, acting_user: Any = _UNREAD_USER,
) -> dict[str, Any]:
    """``_run_agent`` acting for its user (``registry.acting_for``), its OpenRouter calls under the chat's
    session id (``llm_routes.openrouter_session``).

    ``turn_outcome`` (the turn worker's ``{task_id, model}``): written, completed, as
    ``_turn_outcome`` into the merge's own state write, so the merge and what the turn
    bills become durable together (``turn_recovery`` bills a turn whose worker died
    after it)."""
    from app.agents.llm_routes import openrouter_session
    from app.services.networks.registry import acting_for
    from app.services.turn_credits import metered

    # Every OpenRouter call of the turn carries its session id: sticky routing keeps the chat's prefix cached.
    # ``local_ai.turn``: the turn's engine on a local subscription (a no-op off it).
    from app.services.llm.local_ai_access import permissions
    if acting_user is _UNREAD_USER:
        acting_user = await run_off_loop(_turn_user, user_id)
    with permissions(getattr(acting_user, "agent_preferences", None)), acting_for(acting_user), openrouter_session(session_id), metered(user_id), \
            local_ai.turn():
        return await _run_agent(session_id, user_id, message, run_token, turn_outcome)


async def _run_agent(
    session_id: str,
    user_id: UUID,
    message: str,
    run_token: str | None = None,
    turn_outcome: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """
    Run the agent with a message and return the response.

    Args:
        session_id: The session ID.
        user_id: The user's UUID.
        message: The user's message.

    Returns:
        Dictionary with:
        - response: The agent's final response text
        - events: List of event summaries for the conversation
    """
    logger.info(f"[RUNNER] run_agent START session={session_id} message={message[:100]}")
    clock = RunClock(session_id)
    from app.agents.graph.progress import parse_progress_marker
    from app.agents.graph.workflow import is_internal_graph_author

    from app.agents.slug_compat import normalize_model_slug, picked_model_slug

    session_service = get_session_service()

    # Pre-run cleanup: reset transient flags inline via session state.
    # State-only read: the runner loads the conversation itself, so pulling the
    # whole event history here just to read a few state keys is pure overhead.
    initial_session = await session_service.get_session(
        app_name=APP_NAME,
        user_id=str(user_id),
        session_id=session_id,
        config=STATE_ONLY_SESSION,
    )
    consultant_slug: Optional[str] = None
    # The user event carries the turn's photos and client turn id, and its shown
    # words when the turn read others (sessions.messages.user_event_delta).
    from app.services.sessions.messages import user_event_delta as _user_event_delta

    user_event_delta = _user_event_delta(initial_session.state if initial_session else None)
    consultant_picked = False
    if initial_session:
        state = initial_session.state
        await local_ai.bind_history(state, str(user_id), session_id)
        # The session's selected model drives the Post assistant consultant.
        consultant_slug = normalize_model_slug((state.get("models") or {}).get("slug"))
        # The composer's default model is not the user's pick.
        consultant_picked = consultant_slug is not None and consultant_slug == picked_model_slug(state)
        if state.get("_has_pending_update"):
            await update_session_state(user_id, session_id, {"_has_pending_update": False}, with_events=False)
            logger.debug("[RUNNER] Pre-run cleanup: _has_pending_update")

    # Build the runner AFTER loading state so the conversational agent (Post
    # assistant) runs on the user's selected model (fast default otherwise).
    clock.runner_wanted_now()
    await refresh_model_configs()  # past its TTL: re-read off the loop, before get_runner
    initial_state = initial_session.state if initial_session else None
    v2 = agent_v2_turn(initial_state, await _earlier_turn(user_id, session_id, initial_state))
    user_event_delta = {**(user_event_delta or {}), **v2_turn_delta(initial_state, v2)}
    if v2:
        logger.info("[RUNNER] agent v2 graph for session %s", session_id)
    runner = get_runner(consultant_slug=consultant_slug, consultant_picked=consultant_picked, **_v2_arg(v2))
    clock.runner_ready_now()
    # The model that answers this turn, written back if it is not the session's.
    answering = AnsweringModel(consultant_slug)
    reply_route: Optional[str] = None  # agent v2's answering route (``v2_answered_model``)
    writer_answers: dict[str, str] = {}  # v2: each writer's author → its last response's route

    # Create message content
    content = types.Content(
        role="user",
        parts=[types.Part(text=message)],
    )

    # Process events from agent run
    final_response: Optional[str] = None
    # When the reply was written: the turn's setup receipt is bound to it (pipeline/setup_receipt).
    reply_ts: Optional[float] = None
    events_list: list[dict[str, Any]] = []
    # Enrichment metadata captured during the run (still ONE generation):
    # which external APIs the request touched, read back from final state.
    external_apis: list[str] = []
    network_versions: int = 0
    parts: dict[str, Any] = {}  # what it is billed for (services/turn_credits.py)
    # Whether this run did real work (and thus consumes quota). Flipped to False
    # for no-op/guard runs that only inform the user of a problem.
    billable: bool = True

    # Whether the run reached the end of the post-run merge. Everything the run
    # produced is mirrored in the Redis in-progress stores, and until the merge
    # runs that mirror is the ONLY durable copy (the `_pending_post:*` state
    # deltas do not reach the DB until a later node event is appended). So the
    # stores may only be dropped once the merge has happened — on any other exit
    # they are handed to `rescue_incomplete_run` instead of being thrown away.
    merged = False

    # Mark session as busy to prevent concurrent state writes (which would
    # make the runner's session object stale and cause a ValueError). The token
    # identifies THIS run, so a cancelled predecessor still unwinding cannot
    # clear the flag out from under it.
    run_token = run_token or uuid.uuid4().hex
    mark_session_busy(session_id, run_token)
    try:
        try:
            event_counter = 0
            async for event in runner.run_async(
                user_id=str(user_id),
                session_id=session_id,
                new_message=content,
                **({"state_delta": user_event_delta} if user_event_delta else {}),
            ):
                event_counter += 1
                clock.event()
                logger.debug(f"[RUNNER] Event #{event_counter} author={event.author} final={event.is_final_response()}")

                # Collect event info
                timestamp_str: Optional[str] = None
                if event.timestamp:
                    timestamp_str = datetime.fromtimestamp(event.timestamp, tz=timezone.utc).isoformat()

                event_info: dict[str, Any] = {
                    "author": event.author,
                    "timestamp": timestamp_str,
                }

                # Internal node chatter (routers, planners, writer JSON) must
                # not surface as chat content or the final response — it
                # becomes progress chips instead.
                internal = is_internal_graph_author(event.author)

                # Extract content from event parts
                if event.content and event.content.parts:
                    # Extract thought parts (model reasoning)
                    thought_parts = [
                        part.text for part in event.content.parts
                        if hasattr(part, "text") and part.text and getattr(part, "thought", False)
                    ]
                    if thought_parts and not internal:
                        event_info["thought"] = "\n".join(thought_parts)

                    # Extract function call names
                    function_calls = []
                    for part in event.content.parts:
                        if hasattr(part, "function_call") and part.function_call:
                            function_calls.append(part.function_call.name)
                    if function_calls:
                        event_info["tool_calls"] = function_calls

                    # Extract regular text content (non-thought)
                    text_parts = [
                        part.text for part in event.content.parts
                        if hasattr(part, "text") and part.text and not getattr(part, "thought", False)
                    ]
                    if text_parts:
                        text = "\n".join(text_parts)
                        progress_name = parse_progress_marker(text)
                        if progress_name:
                            # Progress marker from a graph function node —
                            # surface as the named tool's chip.
                            event_info.setdefault("tool_calls", []).append(progress_name)
                        elif internal:
                            # Surface internal node activity as a progress chip
                            # instead of a chat bubble.
                            event_info.setdefault("tool_calls", []).append(event.author)
                        else:
                            event_info["content"] = text

                events_list.append(event_info)
                answering.observe(event)
                if v2:
                    route = (getattr(event, "custom_metadata", None) or {}).get(ROUTE_METADATA_KEY)
                    if isinstance(route, str) and route:
                        if event.author == V2_REPLY_AUTHOR:
                            reply_route = route
                        elif (event.author or "").startswith("writer_"):  # writers._writer_name
                            writer_answers[event.author] = route

                # Track model spend in product analytics (whichever route answered); the
                # call's latency travels on the event from `RetryingLiteLlm`.
                if event.usage_metadata:
                    track_generation(
                        user_id, session_id, event,
                        selected_model_slug=consultant_slug,
                    )

                # Capture final response (never from internal graph nodes
                # or progress markers)
                if event.is_final_response() and not internal:
                    if event.content and event.content.parts:
                        for part in event.content.parts:
                            # `thought` parts are the model reasoning about the
                            # answer, and on a thinking model they come FIRST —
                            # so without this check the run's final response was
                            # the model's private notes ("The user is asking in
                            # French whether…") instead of the answer itself.
                            # Surfaced as `event_info["thought"]` separately.
                            if getattr(part, "thought", False):
                                continue
                            if hasattr(part, "text") and part.text and not parse_progress_marker(part.text):
                                final_response = part.text
                                reply_ts = event.timestamp or reply_ts
                                break
            # A local subscription's refusal a step caught and stepped past fails the turn with its line.
            local_ai.raise_if_failed()
        except AgentError:
            raise
        except Exception as e:
            logger.error(
                f"[RUNNER] Agent execution failed: {type(e).__name__}: {e}",
                exc_info=True,
                extra={"session_id": session_id, "user_id": str(user_id)},
            )
            if analytics.enabled():
                try:
                    analytics.send(
                        distinct_id=str(user_id),
                        event="$ai_generation",
                        properties={
                            "$ai_model": model_id(getattr(e, "model", None) or "unknown"),
                            # litellm's exceptions name the provider that raised
                            # (the last route the call tried).
                            "$ai_provider": (
                                "anthropic"
                                if getattr(e, "llm_provider", None) == "anthropic"
                                else "openrouter"
                            ),
                            "$ai_is_error": True,
                            "$ai_error": str(e),
                            "$ai_trace_id": session_id,
                            "session_id": session_id,
                        },
                    )
                except Exception:
                    pass
            raise AgentError.from_exception(e)

        # NOTE: the busy flag is released in the outer `finally`, AFTER the
        # merge below — not here. Clearing it at the end of the event loop
        # opened a window in which an inline config edit or a manual post edit
        # took the direct-append path while this run was still holding a
        # pre-merge snapshot of `posts`; the merge then wrote that snapshot back
        # and the user's change vanished. Queued deltas have the same problem in
        # reverse: popped after the flag is gone, an older queued value could
        # land on top of a newer direct write.

        # Apply queued manual edits before reading the post-run state. Keep the
        # busy flag through bounded retries; a terminal failure discards stale
        # snapshots before the flag is released in the outer finally.
        clock.run_done()
        await flush_queued_deltas_inline(user_id, session_id, update_session_state)

        # Post-run: merge pending posts/updates and cleanup in minimal DB round-trips.
        post_session = await session_service.get_session(
            app_name=APP_NAME,
            user_id=str(user_id),
            session_id=session_id,
            config=STATE_ONLY_SESSION,
        )
        if post_session:
            final_state = post_session.state
            from app.services.llm.local_ai_history import billing_delta

            combined_delta: dict[str, Any] = await run_off_loop(billing_delta, final_state, str(user_id), session_id)

            # Enrichment metadata: dedupe the external APIs the run touched.
            external_apis = list(dict.fromkeys(final_state.get("external_apis") or []))
            # Network versions this turn wrote (versions.py), billed per version.
            network_versions = int(final_state.get(NETWORK_VERSIONS_KEY) or 0)

            # Billability: a no-op run (the agent only informed the user of a
            # problem — no account, no model, unparseable request, link failed,
            # all writers failed, …) must NOT consume the generation quota.
            billable = not bool(final_state.get("_noop"))

            # 1. Merge pending posts from parallel creators
            pending_keys = sorted(
                k for k in final_state
                if k.startswith("_pending_post:") and final_state[k] is not None
            )
            posts = list(final_state.get("posts", []))
            # A turn that read a chat photo bills even when it then did nothing.
            from app.agents.graph.pipeline.photo_notes import photos_read_this_turn

            from app.services import turn_credits

            acts = turn_credits.turn_acts(final_state)
            if billable and turn_credits.answer_is_free(final_state, network_versions):
                billable = False
            # What the turn is billed for; one billed only for its photos pays for its message and them.
            parts = turn_credits.bill_parts(acts, photos_only=not billable)
            versions_written = network_versions
            if not billable:
                network_versions = 0
            billable = billable or photos_read_this_turn(final_state)
            # A post generation's turn is billed only when it saved a post, photos or none:
            # its end prices nothing of these parts then, they only tell that it did something.
            from app.services import generation_scope, post_generation_receipts

            if generation_scope.current() is not None and not await run_off_loop(
                    post_generation_receipts.saved_any, generation_scope.current()):
                billable, parts, network_versions = False, turn_credits.bill_parts(acts), versions_written
            if pending_keys:
                combined_delta["_pending_post_count"] = 0
                for key in pending_keys:
                    combined_delta[key] = None
                # Each new post carries its accounts as its own: a later default never moves it.
                from app.services.sessions.account_set import stamp

                posts = place_pending_posts(posts, [stamp(final_state, final_state[key]) for key in pending_keys])
                logger.info(f"[RUNNER] Merging {len(pending_keys)} pending posts")

            # Promote the new post into the selected slot if archive_post/archive_all_posts
            # cleared the one selected post during this run — only a single replacement:
            # several new posts are new, none selected. Else selection stays None.
            if final_state.get("_selection_replace_pending"):
                if len(pending_keys) == 1:
                    newest = final_state[pending_keys[0]]
                    combined_delta.update(selection_delta([newest.get("id")]))
                    logger.info(
                        f"[RUNNER] Selection replacement: promoting new post "
                        f"{newest.get('id')} into selected_post_id"
                    )
                combined_delta["_selection_replace_pending"] = False

            # 2. Merge pending updates from parallel updaters
            update_keys = sorted(
                k for k in final_state
                if k.startswith("_pending_update:") and final_state[k] is not None
            )
            archived_posts = list(final_state.get("archived_posts", []))
            restored_shadow_ids = list(final_state.get("_restored_shadow_check", []))
            if restored_shadow_ids:
                if await run_off_loop(validate_restored_shadow_posts, posts, restored_shadow_ids,
                                      UUID(str(user_id))):
                    combined_delta["posts"] = posts
                combined_delta["_restored_shadow_check"] = []
            # Thread posts touched by update_post (not just the thread tools) also
            # need their shadow re-homed with the new text.
            update_thread_ids: list[str] = []
            if update_keys:
                now = datetime.now().isoformat()
                for key in update_keys:
                    update_data = final_state[key]
                    target_id = update_data["post_id"]
                    updated_at = update_data.get("updated_at", now)

                    for i, p in enumerate(posts):
                        if p.get("id") == target_id:
                            archived_copy = {
                                "id": str(uuid.uuid4()),
                                "post": p.get("post", ""),
                                "parts": p.get("parts"),
                                "part_delays": p.get("part_delays"),
                                "is_thread": p.get("is_thread", False),
                                "created_at": p.get("created_at", now),
                                "updated_at": p.get("updated_at", now),
                                "archived_at": now,
                                "model": p.get("model"),
                                "original_post_id": target_id,
                                # Undo puts each account's own version back too (post_undo),
                                # and the length it was asked for, none too.
                                "per_connection_settings": p.get("per_connection_settings"),
                                "requested_char_limit": p.get("requested_char_limit"),
                            }
                            archived_posts.append(archived_copy)
                            # Its text, the fields it carries (the re-adapted network versions
                            # too) and a thread's full parts list (sessions/post_updates.py).
                            merged_post = merge_post_update(p, {**update_data, "updated_at": updated_at}, now)
                            posts[i] = merged_post
                            if merged_post.get("is_thread") and merged_post.get("db_post_id"):
                                update_thread_ids.append(target_id)
                            break
                    combined_delta[key] = None
                logger.info(f"[RUNNER] Merging {len(update_keys)} pending updates")

            # Include posts/archived_posts if anything changed
            if pending_keys or update_keys:
                combined_delta["posts"] = posts
                combined_delta["archived_posts"] = archived_posts
            # What this turn changed on the board, for "undo" (tools/post_undo) — its setup changes
            # too (accounts, versions, settings: the turn's setup record); a turn that
            # changed nothing keeps the last change's record. The setup changes' receipt and the card
            # they focus are derived here, once (pipeline/setup_receipt, D10).
            from app.agents.graph.pipeline.media_undo import TURN_MEDIA_UNDO_KEY
            from app.agents.graph.pipeline.schedule_undo import TURN_SCHEDULED_KEY
            from app.agents.graph.pipeline.setup_receipt import turn_setup_delta
            from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
            from app.agents.tools.post_undo import LAST_CHANGE_KEY, change_delta

            # The chat's default as the turn leaves it: an ``accounts`` action's undo puts the one before back.
            from app.services.sessions.accounts import chat_account_ids

            start_state = initial_session.state if initial_session else {}
            # A one-post board's hidden selection goes once the turn leaves several posts.
            chosen = stored_ids({key: combined_delta.get(key, final_state.get(key))
                                 for key in (SELECTED_ID_KEY, SELECTED_IDS_KEY)})
            combined_delta.update(growth_reset_delta(final_state, start_state.get("posts"), posts, chosen))
            undo_delta = change_delta(start_state, posts, archived_posts,
                                      setup=list(final_state.get(TURN_SETUP_UNDO_KEY) or []),
                                      media=final_state.get(TURN_MEDIA_UNDO_KEY) or [],
                                      chat=chat_account_ids(final_state),
                                      scheduled=final_state.get(TURN_SCHEDULED_KEY) or [])
            combined_delta.update(undo_delta)
            if final_state.get(TURN_MEDIA_UNDO_KEY):
                combined_delta[TURN_MEDIA_UNDO_KEY] = None  # folded: a later turn never folds it again
            if final_state.get(TURN_SCHEDULED_KEY):
                combined_delta[TURN_SCHEDULED_KEY] = None
            # The receipt compares what the undo restores: one before-state for both (a mixed edit + setup
            # turn lists the edit's own version too).
            combined_delta.update(turn_setup_delta(final_state, posts, reply_ts,
                                                   setup=(undo_delta.get(LAST_CHANGE_KEY) or {}).get("setup") or []))

            # 3. Cleanup transient flags
            if final_state.get("_has_pending_update"):
                combined_delta["_has_pending_update"] = False

            # 4. The chip names the model that answered (a mid-turn fallback, a failover).
            answered = answering.state_update(final_state.get("models"))
            if answered:
                combined_delta["models"] = answered
            # A turn on a one-off model ("Recreate with Grok") hands the chat its own back.
            before = final_state.get(MODEL_BEFORE_ONE_OFF_KEY)
            if before:
                combined_delta["models"] = before
                combined_delta[MODEL_BEFORE_ONE_OFF_KEY] = None
            # The text model this turn's words made the user's own is the chat's from here on.
            if upcoming := final_state.get(MODEL_NEXT_KEY):
                combined_delta["models"], combined_delta[MODEL_NEXT_KEY] = upcoming, None

            if turn_outcome is not None:
                from app.services.turn_recovery import TURN_OUTCOME_KEY

                combined_delta[TURN_OUTCOME_KEY] = turn_outcome_record(
                    turn_outcome, billable=billable, external_apis=external_apis,
                    network_versions=network_versions, parts=parts,
                    answered_model=v2_answered_model(writer_answers, reply_route, consultant_slug) if v2 else None,
                )

            # 5. A post generation's answer.
            if generation_scope.current() is not None:
                from app.agents.generation_facts import ended

                made = await run_off_loop(post_generation_receipts.made, generation_scope.current())
                combined_delta.update(ended(final_state, posts, made, events_list))

            # Single DB write for all post-run state changes
            if combined_delta:
                await update_session_state(
                    user_id, session_id, combined_delta,
                    with_events=False, bypass_busy_queue=True,
                )

            # Sync shadow DB posts for threads the agent edited. Thread tools only
            # mutate session-state parts; the shadow (read by schedule/publish/
            # preview) must be re-homed with the new part texts here.
            thread_sync_ids = list(dict.fromkeys(
                list(final_state.get("_thread_shadow_sync", [])) + update_thread_ids
            ))
            if thread_sync_ids:
                await run_off_loop(sync_thread_shadow_posts, posts, thread_sync_ids, UUID(str(user_id)))
                await update_session_state(
                    user_id, session_id, {"_thread_shadow_sync": []},
                    with_events=False, bypass_busy_queue=True,
                )

        merged = True

    finally:
        # Released here rather than when the event loop ends, so nothing else
        # can write session state while the merge above is still reading and
        # rewriting `posts`. Token-scoped: only this run's flag.
        mark_session_idle(session_id, run_token)
        # Only a completed merge may drop the progress stores. On a cancel,
        # timeout or crash they still hold finished drafts that never made it
        # into `posts`, and clearing them here is what silently destroyed them;
        # the Celery task drains them via `rescue_incomplete_run` instead. Their
        # 900s TTL bounds the leak if that rescue never gets to run.
        if merged:
            clear_in_progress(session_id)

    logger.info(f"[RUNNER] run_agent END session={session_id} events={len(events_list)}")

    return {
        "response": final_response,
        "events": events_list,
        "enriched": bool(external_apis),
        "external_apis": external_apis,
        "network_versions": network_versions,
        "parts": parts,
        "billable": billable,
        "timing": clock.report(initial_session.state if initial_session else None),
        # The request row's model on a v2 turn (tasks/agent.py); today's graph keeps the session's.
        **({"answered_model": v2_answered_model(writer_answers, reply_route, consultant_slug)} if v2 else {}),
    }


def turn_outcome_record(base: dict[str, Any], *, billable: bool, external_apis: list[str],
                        network_versions: int, answered_model: Optional[str],
                        parts: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """The ``_turn_outcome`` a merged turn writes: how it ran (``status``) and how it bills
    (``billed_status``), kept apart."""
    return {
        "task_id": base["task_id"], "status": "done", "model": answered_model or base.get("model"),
        "enriched": bool(external_apis), "external_apis": external_apis or None,
        "network_versions": network_versions, "parts": parts or {}, "billed_status": "success" if billable else "noop",
    }
