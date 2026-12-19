"""Recover partial output and close a chat turn after an interrupted agent run."""

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from app.agents.tools.in_progress import clear_in_progress, read_in_progress
from app.agents.tools.post_order import place_pending_posts
from google.adk.sessions.base_session_service import GetSessionConfig

from app.agents.action_settings import ACTION_SETTINGS_KEY, NAMED_ZONE_KEY
from app.agents.generation_turn import TURN_KEY as GENERATION_TURN_KEY
from app.agents.shared.constants import MODEL_BEFORE_ONE_OFF_KEY, TURN_RECORD_KEY
from app.services.sessions.post_updates import merge_post_update, thread_parts
from app.services.adk_session import (
    APP_NAME,
    STATE_ONLY_SESSION,
    USER_AUTHOR,
    append_assistant_message,
    append_user_message,
    get_session_service,
)

logger = logging.getLogger(__name__)


# ─── Rescue for runs that never reached the post-run merge ───────────────────
#
# A cancelled, timed-out or crashed run dies somewhere between the writers and
# the merge above. Everything the writers finished is staged as
# `_pending_post:<uuid>` in ADK state and mirrored into Redis, but the state
# deltas only reach the DB when a later node event is appended — so on a dead
# run the DB has nothing and the Redis mirror was the only surviving copy.
# These helpers replay that mirror into `posts` and leave the user a closing
# line, so a dead turn stops looking like silence (audit).

from app.services.agent_rescue_message import format_rescue_message
from app.services.agent_rescue_images import _rescue_image, _rescue_draws


RESCUE_CANCELLED = "cancelled"
RESCUE_TIMEOUT = "timeout"
RESCUE_FAILED = "failed"
#: The task whose closing line the session's last rescue wrote, in the same event as the
#: line: a second closer of that task (a retry, the sweep after a request that died
#: between the write and its Redis marker) writes nothing.
RESCUED_TURN_KEY = "_rescued_turn"
#: The task whose user message a rescue restored (on that event): written once per task.
RESTORED_TURN_KEY = "_restored_turn"

def build_rescue_delta(
    state: Any,
    in_progress_posts: list[dict[str, Any]],
    in_progress_updates: list[dict[str, Any]],
    archived_ids: set[str],
) -> tuple[dict[str, Any], dict[str, int]]:
    """Fold whatever a dead run produced into a single `posts`/`archived_posts` delta.

    Pure: takes the session state plus the three in-progress snapshots and
    returns ``(state_delta, counts)``.

    Idempotent by construction, because the same work may already have been
    merged normally before the run died (or the rescue may run twice):
    posts are matched by ``id`` against what `posts` already holds, updates are
    skipped when the target already carries exactly that text, parts and requested
    limit, and an archive is
    a no-op once the post has left `posts`. Running it against a fully merged
    state therefore yields an empty delta and zero counts.
    """
    posts = [dict(p) for p in (state.get("posts") or [])]
    archived_posts = [dict(p) for p in (state.get("archived_posts") or [])]
    delta: dict[str, Any] = {}
    now = datetime.now(timezone.utc).isoformat()

    # ── 1. Finished drafts ───────────────────────────────────────────────────
    # State first (authoritative, written by the writer itself), then the Redis
    # mirror — which is the only source that survives an un-flushed state delta.
    pending_keys = sorted(
        k for k in state
        if k.startswith("_pending_post:") and state[k] is not None
    )
    known_ids = {p.get("id") for p in posts if p.get("id")}
    kept_posts: list[dict[str, Any]] = []
    first_new_post = len(posts)
    for candidate in [state[k] for k in pending_keys] + list(in_progress_posts):
        post_id = (candidate or {}).get("id")
        # `archived_ids` covers the post being created and archived inside the
        # same run — restoring it here would resurrect something the run deleted.
        if not post_id or post_id in known_ids or post_id in archived_ids:
            continue
        known_ids.add(post_id)
        posts.append(dict(candidate))
        kept_posts.append(posts[-1])
    posts = place_pending_posts(posts[:first_new_post], kept_posts)
    kept = len(kept_posts)
    for key in pending_keys:
        delta[key] = None
    if pending_keys:
        delta["_pending_post_count"] = 0

    # ── 2. Finished edits ────────────────────────────────────────────────────
    update_keys = sorted(
        k for k in state
        if k.startswith("_pending_update:") and state[k] is not None
    )
    applied = 0
    edited: set[str] = set()  # this run's edits on the board, applied here or before it died
    for update in [state[k] for k in update_keys] + list(in_progress_updates):
        target_id = (update or {}).get("post_id")
        content = (update or {}).get("content")
        if not target_id or content is None:
            continue
        index = next((i for i, p in enumerate(posts) if p.get("id") == target_id), None)
        if index is None:
            continue
        current = posts[index]
        new_parts = thread_parts(update["parts"] if "parts" in update else current.get("parts"))
        # Already applied (normal merge, or the same edit mirrored twice).
        limit_changed = (
            "requested_char_limit" in update
            and current.get("requested_char_limit") != update["requested_char_limit"]
        )
        platform_changed = (
            "content_platform" in update
            and current.get("content_platform") != update["content_platform"]
        )
        edited.add(str(target_id))
        delays_changed = "part_delays" in update and current.get("part_delays") != update["part_delays"]
        if current.get("post") == content and (current.get("parts") or None) == new_parts and not delays_changed:
            if limit_changed or platform_changed:
                posts[index] = {
                    **current,
                    **({"requested_char_limit": update["requested_char_limit"]} if limit_changed else {}),
                    **({"content_platform": update["content_platform"]} if platform_changed else {}),
                    "updated_at": update.get("updated_at") or now,
                }
                applied += 1
            continue
        archived_posts.append({
            "id": str(uuid.uuid4()),
            "post": current.get("post", ""),
            "parts": current.get("parts"),
            "part_delays": current.get("part_delays"),
            "is_thread": current.get("is_thread", False),
            "created_at": current.get("created_at", now),
            "updated_at": current.get("updated_at", now),
            "archived_at": now,
            "model": current.get("model"),
            "original_post_id": target_id,
            "requested_char_limit": current.get("requested_char_limit"),  # undo restores it
        })
        posts[index] = merge_post_update(current, update, now)
        applied += 1
    for key in update_keys:
        delta[key] = None
    if update_keys or state.get("_has_pending_update"):
        delta["_has_pending_update"] = False

    # ── 3. Archives the run performed ────────────────────────────────────────
    # Soft and recoverable (same move as archive_post_core), and it is what the
    # user already saw during the run — the GET endpoint hides these ids while
    # the store is populated, so leaving them out would make posts reappear.
    archived_now = 0
    if archived_ids:
        remaining: list[dict[str, Any]] = []
        for post in posts:
            if post.get("id") in archived_ids:
                archived_posts.append({**post, "archived_at": post.get("archived_at") or now})
                archived_now += 1
            else:
                remaining.append(post)
        posts = remaining

    # ── 4. Selection ─────────────────────────────────────────────────────────
    # A selection pointing at a post that is no longer active is dangling, and
    # the graph's own archive path signals a wanted replacement via
    # `_selection_replace_pending`. Either way a single rescued draft takes
    # the slot, mirroring what the normal merge does.
    from app.agents.shared.selection import (
        SELECTED_ID_KEY, SELECTED_IDS_KEY, growth_reset_delta, selection_delta, stored_ids,
    )

    live_ids = {p.get("id") for p in posts}
    chosen = stored_ids(state)
    pending = bool(state.get("_selection_replace_pending"))
    needs_selection = pending or (
        # Only a selection *this* rescue orphaned; a pre-existing dangling id is
        # not ours to touch, and touching it would make a zero-work rescue write.
        bool(archived_now) and any(i not in live_ids for i in chosen)
    )
    if needs_selection:
        survivors = [p for p in kept_posts if p.get("id") in live_ids]
        # The selected posts still live stay; none left, a single rescued draft takes the slot (several are new
        # posts, none selected).
        still = [] if pending else [i for i in chosen if i in live_ids]
        delta.update(selection_delta(still or ([survivors[0].get("id")] if len(survivors) == 1 else [])))
        if pending:
            delta["_selection_replace_pending"] = False
    if kept:
        now_chosen = stored_ids({k: delta.get(k, state.get(k)) for k in (SELECTED_ID_KEY, SELECTED_IDS_KEY)})
        delta.update(growth_reset_delta(state, state.get("posts"), posts, now_chosen))

    if kept or applied or archived_now:
        delta["posts"] = posts
        delta["archived_posts"] = archived_posts

    return delta, {
        "posts_kept": kept,
        "updates_applied": applied,
        "posts_archived": archived_now,
        "posts_edited": [n for n, p in enumerate(posts, 1) if str(p.get("id")) in edited],
    }


def receipts_counts(state: Any, posts: list, made: dict[str, str]) -> dict[str, list[int]]:
    """A generation's turn: the board numbers of the drafts its receipts say it changed (``posts_edited``) and made
    (``drafts_saved``) — what its answer and bill say, never the board's own reading."""
    numbers = {str(p.get("saved_draft_id")): n for n, p in enumerate(posts, 1)
               if isinstance(p, dict) and p.get("saved_draft_id")}
    return {
        "posts_edited": sorted(numbers[d] for d, kind in made.items() if d in numbers and kind == "updated"),
        "drafts_saved": sorted(numbers[d] for d, kind in made.items() if d in numbers and kind == "created"),
    }


async def _restore_turn_message(user_id: UUID, session_id: str, state: dict, task_id: str | None = None) -> bool:
    """Write the turn's user message when the run died before ADK's runner did.

    The runner writes the user's message as its first event, but only once the
    worker has started and built the graph — seconds after the send. A Stop or
    a dead worker in that window left a closing line under nothing, or (first
    message) an empty chat. The turn's record
    (``TURN_RECORD_KEY``) holds the text (none for photos alone: the pending turn
    meta brings them back on the event); a user event at or after its start
    means the runner got there, and nothing is written. True when restored.
    """
    turn = state.get(TURN_RECORD_KEY)
    if not isinstance(turn, dict) or not turn.get("started_at"):
        return False
    if not turn.get("message") and not turn.get("photos") and not turn.get("documents"):
        return False
    since = await get_session_service().get_session(
        app_name=APP_NAME,
        user_id=str(user_id),
        session_id=session_id,
        config=GetSessionConfig(after_timestamp=float(turn["started_at"])),
    )
    if since is None or any(e.author == USER_AUTHOR for e in since.events):
        return False
    from app.services.sessions.messages import user_event_delta

    # Dated when it was sent: a Stop rewrote the bubble's time to the stop's.
    # Once per task (``RESTORED_TURN_KEY``), rechecked on every append attempt: two rescues
    # of one task never write it twice.
    return await append_user_message(
        user_id, session_id, turn.get("message") or "", state_delta=user_event_delta(state),
        timestamp=float(turn["started_at"]), once=(RESTORED_TURN_KEY, task_id) if task_id else None,
    )


async def rescue_incomplete_run(
    session_id: str,
    user_id: UUID,
    reason: str,
    language: str | None = None,
    failure: str | None = None,
    task_id: str | None = None,
    own_turn: dict[str, Any] | None = None,
    failure_line: str | None = None,
    subscription_failure: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist a dead run's partial output and close the turn with a message.

    A session whose turn record names another task has moved on to a newer turn (a
    cancelled queued turn closed late, after the next one ran): its state, posts and
    progress are that turn's, so nothing of them is touched. ``own_turn`` (the queued
    payload's ``message`` and ``sent_at``) then restores this turn's own message and its
    closing line, dated when it was sent and bound to it; without one, nothing is written.

    ``task_id``: the turn closed. Its marker (:data:`RESCUED_TURN_KEY`) rides on the
    closing line's own event, so a second rescue of the same task writes nothing
    (``already``) and only reports what the first saw.

    ``language`` follows the UI/reply language. Other reply languages use the cached,
    best-effort ``reply_language.localize_reply`` (English on failure).
    ``failure`` is a failed run's ``AgentError.code``, worded by ``_FAILURE_LINES``; ``failure_line``
    its own headline instead, as is (a local subscription's refusal), never translated by a model call.

    One DB write does both: the drained `posts`/`archived_posts` ride along as
    the state delta on the same event that carries the user-visible text.

    The in-progress stores stay until the write lands, so GET can retain interrupted output.
    """
    # The dead run releases only its own busy token; a replacement turn may already own the session.

    in_progress_posts, in_progress_updates, archived_ids = read_in_progress(session_id)

    session = await get_session_service().get_session(
        app_name=APP_NAME,
        user_id=str(user_id),
        session_id=session_id,
        config=STATE_ONLY_SESSION,
    )
    if session is None:
        # Session deleted mid-run: nothing to write to and nothing to show.
        clear_in_progress(session_id)
        return {"rescued": False, "counts": {}, "message": None}
    if task_id and (session.state or {}).get(RESCUED_TURN_KEY) == task_id:
        from app.agents.graph.pipeline.photo_notes import photo_acts, photos_billed

        from app.services.llm.local_ai_history import final_history

        state_for_task = {**(session.state or {}), TURN_RECORD_KEY: {"task_id": task_id}}
        logger.info("[RUNNER] Rescue of task %s already written session=%s", task_id, session_id)
        return {"rescued": True, "already": True, "counts": {}, "message": None,
                "photos_read": photos_billed(state_for_task), "photo_acts": photo_acts(state_for_task),
                "billing": final_history(state_for_task, str(user_id), session_id)}
    current = (session.state or {}).get(TURN_RECORD_KEY)
    current_task = current.get("task_id") if isinstance(current, dict) else None
    if task_id and current_task and current_task != task_id:
        return await _close_superseded(user_id, session_id, session.state or {}, task_id, reason, own_turn)

    delta, counts = build_rescue_delta(
        session.state, in_progress_posts, in_progress_updates, archived_ids
    )
    state = session.state or {}
    from app.agents.generation_turn import generation_id

    if generation := generation_id(state):
        from app.services.post_generation_receipts import made

        receipts = await asyncio.to_thread(made, generation)
        counts.update(receipts_counts(state, delta.get("posts", state.get("posts")) or [], receipts))
    from app.agents.graph.agent_v2.executor import stopped_setup

    if setup := stopped_setup(state):
        # A chat v2 turn cut off after a setup change: that change is the one "undo" takes back.
        from app.agents.tools.post_undo import LAST_CHANGE_KEY

        live = {str(p.get("id")) for p in delta.get("posts", state.get("posts")) or [] if isinstance(p, dict)}
        rows = [r for r in setup if str(r.get("post_id")) in live]
        if rows:
            delta[LAST_CHANGE_KEY] = {"added": [], "edited": [], "removed": [], "setup": rows}
    localize = language is None
    if language is None:
        from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, is_ukrainian
        from app.agents.shared.constants import UI_LOCALE_KEY

        # The uk UI reads Ukrainian whatever the last command's language was: the
        # stored reply language is an earlier turn's (a dead run's own delta may
        # never flush), and an English post written from the uk UI left it English.
        ukrainian = (
            str(state.get(UI_LOCALE_KEY) or "").casefold() == "uk"
            or (bool(state.get(REPLY_LANGUAGE_KEY)) and is_ukrainian(state))
        )
        language = "uk" if ukrainian else "en"
    if subscription_failure:
        from app.services.llm.local_ai import error_line

        fact = subscription_failure
        failure_line = error_line(fact["provider"], fact["code"], fact.get("resets_at"))
    closing = {"reason": reason, "failure": failure, "language": language, "counts": counts,
               "failure_line": failure_line, "subscription_failure": subscription_failure}
    image = await _rescue_image(user_id, state, delta, closing)
    image_line = None
    if image is not None:
        from app.agents.graph.pipeline.image_run import reply_line

        image_line = reply_line(image.card)
    from app.services.agent_rescue_actions import rescue_actions

    # A schedule or placement the Stop left running: wait for it, apply what it did.
    action_line = await asyncio.to_thread(rescue_actions, session_id, state, delta, reason)
    message = format_rescue_message(reason, counts, language, failure, image_line, action_line, failure_line)
    drawn = None
    if image is None:
        # A create or edit stopped while drawing what it was asked for: each image's line too.
        drawn = await _rescue_draws(user_id, state, delta, closing)
        message = drawn or message
    # A turn that failed with nothing to show — no post kept, no edit, image, draw or
    # calendar action. (A Stop keeps its chip: what the model got, R2-16.)
    failed_empty = reason == RESCUE_FAILED and not (
        counts.get("posts_kept") or counts.get("updates_applied") or counts.get("posts_edited")
        or counts.get("drafts_saved") or image or drawn or action_line)
    from app.services.turn_subscription import BILLING_KEY
    from app.services.llm.local_ai_history import final_history

    billing = final_history(state, str(user_id), session_id)
    if localize and language == "en" and image_line is None and not failure_line:
        # Any other kept reply language (Portuguese, …) gets the line translated,
        # best-effort and cached; English makes no call.
        from app.agents.graph.reply_language import localize_reply
        from app.services.llm import local_ai
        from app.services.llm.local_ai_access import allowed_providers
        from app.services.llm.local_ai_contracts import PROVIDER_OF

        subscription = (billing.get("chat_provider") or PROVIDER_OF.get(billing.get("model_slug")))
        if billing.get("paid_chat"):
            subscription = None
        # Stop may beat bind_history, and orphan recovery has no turn holder. Saved
        # subscription output must never route its closing line through default API.
        if not subscription or (subscription in allowed_providers() and local_ai.act_engine() == subscription):
            message = await localize_reply(state, message)
            # Localization can answer another subscription call; keep that in-memory
            # fact without rereading the durable checkpoint used for this receipt.
            billing = local_ai.current_history(state, str(user_id), session_id) or billing
    logger.info(
        "[RUNNER] Rescuing incomplete run session=%s reason=%s counts=%s",
        session_id, reason, counts,
    )

    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY, with_rescued_entry, without_turn_entry
    from app.agents.tools.in_progress import get_in_progress_skills

    # What the turn applied before it died (an image model that got its skills): its log
    # entry never reached the DB, so the closing line carries it.
    skills_log = with_rescued_entry(state, get_in_progress_skills(session_id))
    if failed_empty:
        # A failed reply that made nothing names no skill: "Skill /x" stood under "Something
        # went wrong… Nothing had been generated yet".
        skills_log = without_turn_entry(state)
    if skills_log is not None:
        delta[SKILLS_USED_LOG_KEY] = skills_log
    delta[BILLING_KEY] = billing
    # A stopped or failed turn on a one-off model hands the chat its own back.
    if before := (session.state or {}).get(MODEL_BEFORE_ONE_OFF_KEY):
        delta["models"] = before
        delta[MODEL_BEFORE_ONE_OFF_KEY] = None
    # What the turn's words or a generation's caller set is gone with it.
    for key in (ACTION_SETTINGS_KEY, NAMED_ZONE_KEY, GENERATION_TURN_KEY):
        if (session.state or {}).get(key):
            delta[key] = None

    await _restore_turn_message(user_id, session_id, session.state or {}, task_id)
    from app.services.sessions.messages import reply_meta_delta

    if task_id:
        delta[RESCUED_TURN_KEY] = task_id
    # The closing line names its turn: what the turn applied keeps its chip (R2-16). Once
    # per task: its marker rides on the event and is rechecked on every append attempt.
    appended = await append_assistant_message(
        user_id, session_id, message, {**delta, **reply_meta_delta(session.state)},
        once=(RESCUED_TURN_KEY, task_id) if task_id else None)
    clear_in_progress(session_id)
    from app.agents.graph.pipeline.photo_notes import photo_acts, photos_billed

    # The task records a stopped or failed turn billable when it read a photo (each act as it was read).
    return {"rescued": appended, "counts": counts, "message": message,
            "photos_read": photos_billed(state), "photo_acts": photo_acts(state), "billing": billing}


async def _close_superseded(user_id: UUID, session_id: str, state: dict, task_id: str, reason: str,
                            own_turn: dict[str, Any] | None) -> dict[str, Any]:
    """:func:`rescue_incomplete_run` for a turn the session has moved past: its own message
    and closing line only, each once per task, dated when it was sent (they read in place,
    before the newer turn); the newer turn's state, posts and progress untouched."""
    from app.agents.shared.constants import UI_LOCALE_KEY
    from app.services.sessions.messages import REPLY_META_KEY, TURN_ID_META_KEY

    text = (own_turn or {}).get("message")
    if not text:
        logger.warning("[RUNNER] Rescue of task %s skipped: session %s moved on to a newer turn",
                       task_id, session_id)
        return {"rescued": False, "superseded": True, "counts": {}, "message": None, "photos_read": False}
    sent = float((own_turn or {}).get("sent_at") or 0) or None
    await append_user_message(user_id, session_id, text, timestamp=sent, once=(RESTORED_TURN_KEY, task_id))
    language = "uk" if str(state.get(UI_LOCALE_KEY) or "").casefold() == "uk" else "en"
    message = format_rescue_message(reason, {}, language)
    appended = await append_assistant_message(
        user_id, session_id, message, {REPLY_META_KEY: {TURN_ID_META_KEY: task_id}, RESCUED_TURN_KEY: task_id},
        once=(RESCUED_TURN_KEY, task_id), timestamp=sent + 0.001 if sent else None)
    logger.info("[RUNNER] Rescued superseded task %s session=%s", task_id, session_id)
    return {"rescued": appended, "superseded": True, "counts": {}, "message": message, "photos_read": False}


def rescue_incomplete_run_sync(
    session_id: str,
    user_id: str | UUID,
    reason: str,
    language: str | None = None,
    failure: str | None = None,
    task_id: str | None = None,
    own_turn: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Blocking wrapper for the Celery task's failure paths.

    By the time a failure branch runs, the task has already drained and closed
    the loop the agent ran on (and disposed the session service's pool with it),
    so the rescue needs a loop and a session service of its own — built and torn
    down here on exactly the same contract as the main run.
    """
    from app.services.adk_session import close_session_service, reset_session_service

    reset_session_service()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(
            rescue_incomplete_run(session_id, UUID(str(user_id)), reason, language, failure, task_id=task_id,
                                  own_turn=own_turn)
        )
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
            try:
                loop.run_until_complete(close_session_service())
            except Exception:
                logger.warning("[RUNNER] Rescue session-service dispose failed", exc_info=True)
        finally:
            loop.close()
