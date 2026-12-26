"""Agent turns: a chat message (state delta, both gates, the turn queue). Selecting
a post is ``select_post.py``, which writes through ``update_session_state`` here.

Moved out of ``send_message_route`` (formerly ``app/api/routes/sessions.py``, now
``sessions_chat.py``). Refusals raise ``ModeNotAllowed`` / ``ChatLimitReached`` /
``ChatAlreadyGenerating`` (mapped to HTTP by the route); ``LimitExceeded`` from the
credit gate propagates unchanged to the global handler's structured 429.

Tests patch ``check_credit_limit``, ``try_acquire_user_task``,
``update_session_state`` and ``analytics_capture`` on THIS module — it is where
these functions read them at call time.
"""

import logging
import asyncio
import time
from datetime import datetime
from typing import Any
from functools import partial
from uuid import UUID, uuid4

from app.config import settings
from app.models.user import User
from app.schemas.session import SendMessageRequest
from app.services.adk_session import update_session_state
from app.services.agent_task_liveness import (
    queue_orphan_rescue, queue_slotless_orphan_rescue, reclaim_lost_task, stale_reason,
)
from app.agents.shared.constants import (
    ARCHIVE_POSTS_INTENT,
    CONNECTOR_APPROVAL_INTENT,
    FORMAT_POST_INTENT,
    GENERATE_IMAGE_INTENT,
    GENERATE_VIDEO_INTENT,
    OFFER_PUBLISH_INTENT,
    QUEUE_POST_INTENT,
    REPLY_SEND_INTENT,
    SAVE_POST_INTENT,
    TRANSLATE_INTENT,
    TURN_DRAW_QUEUE_KEY,
    TURN_DRAWS_KEY,
    TURN_IMAGE_DEFAULTS_KEY,
    TURN_IMAGE_KEY,
    TURN_INTENT_KEY,
    TURN_READY_TEXT_KEY,
    TURN_OFFER_ID_KEY,
    TURN_CONNECTION_IDS_KEY,
    TURN_CREDITS_LEFT_KEY,
    TURN_TRIAL_LEFT_KEY,
    TURN_POST_IDS_KEY,
    TURN_RECORD_KEY,
    TURN_TRANSLATE_LANGUAGES_KEY,
    TURN_VIDEO_DEFAULTS_KEY,
    TURN_WINDOW_KEY,
    MODEL_BEFORE_ONE_OFF_KEY,
    MODEL_NEXT_KEY,
    UI_LOCALE_KEY,
    UNSENT_MESSAGE_KEY,
    UNSENT_PLAN_LIMIT,
    UNSENT_REASON_KEY,
)
from app.services.analytics import capture as analytics_capture
from app.services.calendar_timezone import saved_tz
from app.services.plan_limits import LimitExceeded, check_chat_credits, check_credit_limit  # noqa: F401
from app.services.plan_limits.shortfall import BudgetExceeded, CreditShortfall
from app.services.turn_credits import (
    TURN_CHARGES_KEY, UNDER_FLOOR_FORMAT, UNDER_FLOOR_IMAGE, UNDER_FLOOR_KEY, UNDER_FLOOR_REFRESH,
)
from app.services.session_connection_state import build_social_connection_state
from app.services.chat_attachments import element_photos
from app.services.chat_attachments import doc_registry
from app.services.chat_attachments.binding import bind as bind_photos, turn_photos_delta
from app.services.chat_attachments.registry import PENDING_TURN_META_KEY
from app.services import element_text, model_choice, post_generations
from app.services.loop_safe_locks import run_off_loop, run_soon_off_loop
from app.services.post_generations import Claim
from app.services.post_formats import format_option
from app.services.sessions.messages import PENDING_SHOWN_CAPTURE_KEY, PENDING_SHOWN_KEY, TURN_ELEMENT_KEY
from app.services.sessions.errors import (
    ChatAlreadyGenerating,
    ChatLimitReached,
    EditSaveInProgress,
)
from app.services.sessions.accounts import (
    IDS_KEY,
    NETWORK_VERSIONS_KEY,
    accounts_state,
    chat_account_ids,
    primary_fields,
    require_accounts_open,
    resolve_accounts,
)
from app.services.sessions.modes import _resolve_model_state, ensure_session_mode_allowed, turn_model_state
from app.services.sessions.naming import session_title
from app.agents.generation_turn import TURN_KEY, GenerationInput, turn_delta
from app.agents.shared.browser_capture import CAPTURE_KEY, capture_turn, capture_view
from app.agents.shared.turn_skills import TURN_SKILLS_KEY
from app.agents.slug_compat import base_model_slug
from app.services.sessions.turn_skills import (
    ROUTED_INTENTS, create_skill_ids, cut_skill_slugs, turn_named, turn_skills_delta,
)
from app.services.sessions.state import _STATE_KEY_ALIASES
from app.services.skills import ensure_seeded
from app.services.videos.models import changer_of, upscaler_of
from app.services.task_redis import (
    CHAT_MAX_CONCURRENT,
    acquire_user_task_reason,
    clear_task_keys,
    get_session_task,
    get_redis,
    get_user_active_sessions,
    is_rescue_pending,
    try_acquire_user_task,  # noqa: F401 — tests patch it here
)
from app.services import turn_queue
from app.services.sessions.errors import RecreateNeedsOnePost, TurnQueueBusy

# Pinned to the route's name: this code logged as the route before the move.
logger = logging.getLogger("app.api.routes.sessions")


async def _wait_for_edit_save(session_id: str) -> None:
    """Give a short in-flight save time to release its edit lease."""
    for _ in range(60):
        if not get_redis().exists(f"task:edit:{session_id}"):
            return
        await asyncio.sleep(0.05)
    raise EditSaveInProgress()


def reclaim_stale_slots(user_id, session_id: str) -> None:
    """N-task-per-user cap (pre-check + stale recovery before heavy work).

    Atomic enforcement still happens in try_acquire_user_task below; this
    block just lets us reclaim slots from orphaned/finished tasks early.
    Raises ``ChatLimitReached`` / ``ChatAlreadyGenerating``.
    """
    # A cancelled run still rescuing into this session (task_redis.hold_for_rescue).
    if is_rescue_pending(session_id):
        raise ChatAlreadyGenerating()
    if get_session_task(session_id) is None and queue_slotless_orphan_rescue(str(user_id), session_id):
        raise ChatAlreadyGenerating()
    active_sessions = get_user_active_sessions(str(user_id))
    if not active_sessions:
        return
    from app.services.agent_task_liveness import settle_lost_queued

    r = get_redis()
    for stale_sid in list(active_sessions):
        stale_task_id = get_session_task(stale_sid)
        if not stale_task_id:
            # Session in set but no task key → already stale
            r.srem(f"task:user:{user_id}", stale_sid)
            active_sessions.remove(stale_sid)
            continue
        if stale_task_id.startswith("sync:"):
            if stale_reason(turn_queue.RUNNING, stale_task_id, stale_sid) == "orphan":
                if queue_orphan_rescue(str(user_id), stale_sid, stale_task_id):
                    active_sessions.remove(stale_sid)
            continue
        turn = turn_queue.status(stale_task_id)
        if turn.state in turn_queue.TERMINAL:
            logger.warning(f"[ROUTE] Stale task user={user_id} session={stale_sid} task={stale_task_id} status={turn.state}, cleaning up")
            if turn.state in (turn_queue.DONE, turn_queue.CANCELLED):
                clear_task_keys(str(user_id), stale_sid, stale_task_id)
            else:
                reclaim_lost_task(str(user_id), stale_sid, stale_task_id)
            active_sessions.remove(stale_sid)
            continue
        reason = stale_reason(turn.state, stale_task_id, stale_sid, unrecorded=turn.unrecorded)
        if reason == "orphan":
            if queue_orphan_rescue(str(user_id), stale_sid, stale_task_id):
                active_sessions.remove(stale_sid)
        elif reason == "stale" and (turn.unrecorded or settle_lost_queued(str(user_id), stale_sid, stale_task_id)):
            # (Its row unwritten, the slot stays: the next send or read settles it.)
            reclaim_lost_task(str(user_id), stale_sid, stale_task_id)
            active_sessions.remove(stale_sid)

    if is_rescue_pending(session_id):
        raise ChatAlreadyGenerating()
    if len(active_sessions) >= CHAT_MAX_CONCURRENT and session_id not in active_sessions:
        raise ChatLimitReached()
    if session_id in active_sessions:
        raise ChatAlreadyGenerating()


def _turn_accounts(db, current_user: User, session, data: SendMessageRequest, provided: set[str]) -> dict[str, Any]:
    """The account keys this turn writes: the main account and the chat's others.

    ``social_connection_ids`` (the main one first) wins when sent; else a sent
    ``social_connection_id`` switches the main account, keeping the others only
    when it names the current one; an explicit null (or ``[]``) clears them all;
    nothing sent keeps them, re-read so a setting changed elsewhere reaches the turn. A main account disconnected
    since gives way to the chat's next live one first (``account_set.next_main``), or the send would
    clear the others before the turn's own heal (``connected_accounts.drop_disconnected``) sees them.
    """
    from app.services.sessions.account_set import SET_VERSION_KEY, drafts_only, next_main, pin_delta, user_account_ids

    state = session.state or {}
    healed = next_main(db, current_user, state, user_account_ids(db, current_user.id)) if state.get(IDS_KEY) else {}
    state = {**state, **healed}
    if "social_connection_ids" in provided:
        wanted = [str(i) for i in data.social_connection_ids or []]
    elif data.social_connection_id:
        wanted = [str(data.social_connection_id)]
        if wanted[0] == str(state.get("social_connection_id") or ""):
            wanted += chat_account_ids(state)[1:]
    elif "social_connection_id" in provided:
        wanted = []
    else:
        wanted = chat_account_ids(state)
    connections = resolve_accounts(db, current_user, wanted)
    if wanted and (not connections or (drafts_only(state) and str(connections[0].id) != wanted[0])):
        # The main account named is gone, or was never theirs (a disconnect in
        # another tab is the ordinary way here). Keeping the previous one's id,
        # bio, writer instructions and voice corpus wrote the turn as an account
        # the user had just switched away from: the chat goes on without it. The others it named
        # stay, the next one main, as the composer does (an AI app's chat: none, as before).
        logger.warning(
            "[ROUTE] Unresolvable main account %s for user %s — clearing the session's accounts",
            wanted[0], current_user.id,
        )
        connections = []
    # A network in preview the user may not use refuses the turn (403
    # ``network_not_available``) before any gate, write or charge.
    require_accounts_open(current_user, connections)
    delta: dict[str, Any] = {**healed, **primary_fields(connections[0] if connections else None)}
    # The resolved per-account settings go with the account, or the writer keeps
    # the bio, instructions and voice of one the user just unselected. Shared
    # with create_session so the two blocks cannot drift.
    delta["_social_connection_data"] = (
        build_social_connection_state(db, connections[0], current_user) if connections else None
    )
    delta.update(accounts_state(db, current_user, connections))
    # Each post owns its accounts: a send whose pick changes the default, or a chat's first turn
    # since, pins every post that read the chat's accounts to what it read, so none moves.
    if not state.get(SET_VERSION_KEY) or [str(c.id) for c in connections] != chat_account_ids(state):
        delta.update(pin_delta({**state, "_user_id": str(current_user.id)}))
    return delta


#: The board: what a send writes only to pin or heal its posts' accounts (:func:`_turn_accounts`).
BOARD_KEYS = ("posts", "archived_posts")


async def _board_under_slot(db, current_user: User, session_id: str, state: dict, state_delta: dict) -> dict:
    """The chat's state as it is under the turn's slot, its board pinned or healed where this send does that; the
    delta's board is the same one. A card saved after the route read the chat stays saved: the slot keeps any later
    save out. Pinned by the accounts of before this send, as :func:`_turn_accounts` does."""
    from app.services.adk_session import get_session

    fresh = await get_session(current_user.id, session_id, with_events=False)
    state = dict((fresh.state if fresh else state) or {})
    if any(key in state_delta for key in BOARD_KEYS):
        accounts = await run_off_loop(_pinned_accounts, db, current_user, state)
        state.update(accounts)
        for key in BOARD_KEYS:
            state_delta.pop(key, None)
            if key in accounts:
                state_delta[key] = accounts[key]
    return state


def _pinned_accounts(db, current_user: User, state: dict) -> dict[str, Any]:
    """The keys that heal the chat's main account (``account_set.next_main``) and pin its posts' (``pin_delta``)."""
    from app.services.sessions.account_set import next_main, pin_delta, user_account_ids

    healed = next_main(db, current_user, state, user_account_ids(db, current_user.id)) if state.get(IDS_KEY) else {}
    return {**healed, **pin_delta({**state, **healed, "_user_id": str(current_user.id)})}


def _plan_element_photos(db, current_user: User, session_id: str, session, data: SendMessageRequest,
                       state_delta: dict) -> element_photos.Planned:
    """The Elements images this turn's words bring (``element_photos``); none for a button's turn, which
    reads no words, nor an image turn, whose prompt's images are its references
    (``images.chat_turn.request``). Refusal: ``element_too_many_photos``."""
    if data.intent not in ROUTED_INTENTS:
        return element_photos.Planned()
    return element_photos.plan(
        db, current_user.id, session_id, session.state, element_photos.named(db, current_user.id, state_delta),
        data.attachment_ids or (),
    )



def video_pill_state(video_pill: dict | None) -> dict | None:
    """The Video pill as the turn's agent reads it: an upscaler or a changer picked there is no video model."""
    picked_upscaler = upscaler_of((video_pill or {}).get("model"))
    picked_changer = changer_of((video_pill or {}).get("model"))
    if picked_upscaler is not None:
        # An upscaler picked there makes no new video: it is only what an upscale takes when the words name none.
        return {**video_pill, "model": None, "upscaler": picked_upscaler.key}
    if picked_changer is not None:
        # A changer picked there makes no new video either: it changes a video the message sends or
        # names, as the words say.
        return {**video_pill, "model": None, "changer": picked_changer.key}
    return video_pill

def build_turn_state_delta(
    db, current_user: User, session_id: str, session, data: SendMessageRequest, *, elements: bool = True,
    generation_input: GenerationInput | None = None,
) -> dict[str, Any]:
    """The state this turn writes — persisted only once both gates have passed. ``elements``:
    the user's ``@slug`` elements are put in the message (off for text that is not
    theirs: a feed item's). ``generation_input``: what a ``generate_post`` request set for it.
    Refusals: ``element_message_too_long``, ``skill_limit_reached``."""
    # First: a first copy of the default skills commits, and the turn's rows are read after it.
    ensure_seeded(db, current_user.id)
    # Store session_name on first message (if not already set)
    state_delta: dict[str, Any] = {"last_activity": datetime.now().timestamp(), "_session_id": session_id, "_user_id": str(current_user.id)}
    # The connectors an ``@slug`` the message as typed names, loaded (never one in an element's text or a
    # shared page put in below); a card's decision.
    from app.services.sessions.turn_connectors import turn_delta as connectors_delta

    state_delta.update(connectors_delta(db, current_user, session, data, typed=elements))
    # The words the chat shows when the turn reads others (messages.user_event_delta).
    shown = session.state.get(PENDING_SHOWN_KEY)
    # The message's `@slug` items, as they are now: the turn reads their text, the
    # chat shows the message as typed.
    if elements:
        found = element_text.expand_message(db, current_user.id, data.message)
    else:
        found = element_text.Expanded(text=data.message, title=data.message)
    # The items and skills it names by command, for a turn that changes one of them.
    state_delta.update(turn_named(db, current_user.id, data.message if elements else "", found.refs()))
    state_delta[TURN_ELEMENT_KEY] = {"message": found.refs()} if found.items else None
    # The user's skills: written every turn, so a skill applies only to the turn it was sent with.
    skills_delta = turn_skills_delta(
        db, current_user, session, data, typed=None if elements else "",
        element_ids=found.skill_ids, generation=generation_input is not None,
    )
    # A generation's fields and sources, for its own turn.
    state_delta.update(turn_delta(generation_input))
    # Their typed `/slug`s: the chat shows them, the turn (router, writers, its record) reads the words alone.
    slugs = [s.get("slug") for s in skills_delta.get(TURN_SKILLS_KEY) or []]
    cut = cut_skill_slugs(found.text, slugs)
    # A page or selection shared from Chrome: the turn reads the words with the source appended
    # as untrusted data; the chat shows the words and the source from the capture.
    captured = capture_turn(session.state or {}, data.message, cut)
    read = captured[0] if captured else cut
    if read != data.message:
        if not (isinstance(shown, str) and shown.strip()):
            state_delta[PENDING_SHOWN_KEY] = data.message
        if captured:
            state_delta[CAPTURE_KEY] = captured[1]
            state_delta[PENDING_SHOWN_CAPTURE_KEY] = capture_view(captured[1])
        data.message = read
    if isinstance(shown, str) and shown.strip():
        msg_text = (element_text.expand(db, current_user.id, shown).title if elements else shown).strip()
    else:
        msg_text = cut_skill_slugs(found.title, slugs).strip()
    if msg_text:
        state_delta["last_message"] = msg_text[:160]
    if not session.state.get("session_name"):
        if msg_text:
            state_delta["session_name"] = session_title(msg_text)

    # Update session config. Tri-state, per SendMessageRequest: a key the client
    # omitted leaves the current value alone, a key sent as null (`[]` for
    # languages) clears it. Without the distinction the drawer's Clear buttons
    # and the "Accounts" option were no-ops — the pill vanished from the composer
    # while the agent went on receiving the old post type / limit / language.
    provided = data.model_fields_set

    if "post_type" in provided:
        # Its card by slug: a sent name or description is never kept, a removed format is none.
        state_delta["post_type"] = format_option(data.post_type)
        if state_delta["post_type"] is None:
            # Every reader falls back through post_type -> post_format -> size,
            # so an older session's alias would resurrect what was just cleared.
            for alias in _STATE_KEY_ALIASES["post_type"]:
                state_delta[alias] = None
    # The model has no "clear" affordance — the composer always holds one.
    if data.model is not None:
        state_delta["models"] = _resolve_model_state(db, data.model)
        # A one-off model runs this turn; the chat's own waits beside it.
        before = (session.state or {}).get(MODEL_BEFORE_ONE_OFF_KEY) or (session.state or {}).get("models")
        state_delta[MODEL_BEFORE_ONE_OFF_KEY] = before if data.model_once else None
    elif (fresh := turn_model_state(db, (session.state or {}).get("models"))) is not None:
        state_delta["models"] = fresh
    if "char_limit" in provided:
        state_delta["char_limit"] = data.char_limit
    if "languages" in provided:
        state_delta["language"] = [{"slug": l.slug, "name": l.name} for l in (data.languages or [])]
    # The request's zone, else the one saved on the profile, so a turn with none (an API caller) tells
    # the time the receipts tell; no zone saved: the chat's own stays.
    if zone := data.timezone or saved_tz(current_user):
        state_delta["_timezone"] = zone
    if data.ui_locale:
        state_delta[UI_LOCALE_KEY] = data.ui_locale
    # Written every turn, so a button's request never outlives its own turn.
    state_delta[TURN_INTENT_KEY] = data.intent
    state_delta[TURN_READY_TEXT_KEY] = data.ready_text
    state_delta[TURN_POST_IDS_KEY] = (
        list(data.post_ids or [])
        if data.intent in (
            QUEUE_POST_INTENT, OFFER_PUBLISH_INTENT, SAVE_POST_INTENT, FORMAT_POST_INTENT,
        ) else []
    )
    state_delta[TURN_CONNECTION_IDS_KEY] = (
        [str(i) for i in data.connection_ids or [] if i]
        if data.intent in (QUEUE_POST_INTENT, OFFER_PUBLISH_INTENT, SAVE_POST_INTENT) else []
    )
    # The offer an Archive or Send click spends: its own card's id, so a
    # stale tab's button never spends the newer offer another tab's turn made.
    state_delta[TURN_OFFER_ID_KEY] = (
        data.offer_id if data.intent in (ARCHIVE_POSTS_INTENT, REPLY_SEND_INTENT,
                                         CONNECTOR_APPROVAL_INTENT) else None
    )
    # A reply card's Send: the ticked comments and their texts (studio_replies.confirm).
    from app.services.studio_replies import TURN_REPLIES_KEY

    state_delta[TURN_REPLIES_KEY] = (
        [{"reply_to": r.reply_to, "text": r.text} for r in data.replies or []]
        if data.intent == REPLY_SEND_INTENT else None
    )
    state_delta[TURN_TRANSLATE_LANGUAGES_KEY] = (
        [language.name for language in data.translate_languages or []]
        if data.intent == TRANSLATE_INTENT else []
    )
    # An image turn's generation is written by dispatch_turn once it is asked for.
    state_delta[TURN_IMAGE_KEY] = None
    # The images this turn's branch draws (image_draw.py), none yet.
    state_delta[TURN_DRAW_QUEUE_KEY] = None
    state_delta[TURN_DRAWS_KEY] = None
    # The image settings an image this turn draws takes (the user's kept ones; None: the defaults).
    chosen = data.image_defaults
    state_delta[TURN_IMAGE_DEFAULTS_KEY] = (
        {
            "model": chosen.model, "aspect": chosen.aspect, "aspect_picked": chosen.aspect_picked,
            "resolution": chosen.resolution,
            "target": {"kind": chosen.target.kind, "post_id": chosen.target.post_id} if chosen.target else None,
            "edit_photo_id": chosen.edit_photo_id,
            "replace_media_id": chosen.replace_media_id, "version_of": chosen.version_of,
        } if chosen is not None
        else None
    )
    state_delta[TURN_WINDOW_KEY] = _window(data)
    # The video settings a video this turn's agent starts takes (the composer's Video pill; None: the
    # model's defaults).
    video_pill = (
        data.video_defaults.model_dump(mode="json", exclude_defaults=True, exclude={"asked"}) if data.video_defaults is not None else None
    )
    pill = video_pill_state(video_pill)
    if not any((pill or {}).get(key) for key in ("model", "upscaler", "changer")) \
            and (saved := model_choice.video(current_user.agent_preferences)):
        pill = {**(pill or {}), "model": saved}  # nothing picked there: the video model they chose as theirs
    state_delta[TURN_VIDEO_DEFAULTS_KEY] = pill
    state_delta[MODEL_NEXT_KEY] = None

    state_delta.update(skills_delta)

    # Resolve the chat's accounts and always refresh their per-account settings.
    state_delta.update(_turn_accounts(db, current_user, session, data, provided))
    # Each turn counts its own network versions (versions.py; billed per version) and what else it
    # is billed for (turn_credits).
    state_delta[NETWORK_VERSIONS_KEY] = 0
    state_delta[TURN_CHARGES_KEY] = {}

    # Inject agent preferences into session state so callbacks can access them.
    # Written unconditionally: guarding on truthiness meant clearing your
    # preferences in settings never reached an existing chat — the old block
    # stayed in state and kept steering the writer.
    state_delta["_agent_preferences"] = current_user.agent_preferences or None

    # Enrichment is no longer separately capped — external-API usage just costs
    # more credits. Always allow it during the run; a user out of credits is
    # blocked at the credit gate below.
    state_delta["_enrichment_allowed"] = True
    return state_delta


async def _record_plan_limit_refusal(user_id, session_id: str, session, message: str) -> None:
    """Keep the structured reason a send was refused, and the refused text.

    Only these two keys are written on a refusal — never the turn's config (see the
    note at the state write in ``dispatch_turn``). Best effort: the 429 the user
    is owed must not turn into a 500 because this write failed.
    """
    state = session.state or {}
    if state.get(UNSENT_REASON_KEY) == UNSENT_PLAN_LIMIT and state.get(UNSENT_MESSAGE_KEY) == (message or None):
        return
    try:
        await update_session_state(
            user_id, session_id, {UNSENT_REASON_KEY: UNSENT_PLAN_LIMIT, UNSENT_MESSAGE_KEY: message or None},
            with_events=False,
        )
    except Exception:
        logger.error("[ROUTE] Could not record the plan-limit refusal session=%s", session_id, exc_info=True)


def _message_model(session, state_delta: dict) -> str | None:
    """The model this turn answers with, which prices its message (``services/chat_prices``). A ``generate_post``
    request's own comes from the delta itself: the turn's record, by which the state's readers know the request,
    is written only once the turn is let in."""
    asked = ((state_delta.get(TURN_KEY) or {}).get("fields") or {}).get("model")
    return asked or base_model_slug({**(session.state or {}), **state_delta})


def _message_subscription(session, state_delta: dict) -> str | None:
    """The local subscription this turn's message runs on at no price: its own model's (:func:`_message_model`)."""
    from app.services.llm import local_ai

    return local_ai.subscription_of(_message_model(session, state_delta))


def _check_turn_credits(db, current_user: User, session, data: SendMessageRequest, state_delta: dict) -> None:
    """The send's credit gate; raises ``LimitExceeded``.

    A message the chat bills starts only on its model's price (``check_chat_credits``). What bills
    otherwise keeps its own gate, any credits at all (``check_credit_limit``): a button turn no chat
    price is taken for, the Fix & Format skill chosen for this turn (3 credits) and the answer to a
    refresh the last turn priced (1 credit). The Create image window's message (``image_defaults.asked``)
    needs its image's price: a turn that only draws pays for nothing else. The turn then runs under the floor
    (``UNDER_FLOOR_KEY``): if it turns out to be another request, the graph refuses what it would do."""
    state_delta[UNDER_FLOOR_KEY] = None
    if data.intent in (GENERATE_IMAGE_INTENT, GENERATE_VIDEO_INTENT):
        return  # an image or video turn bills no chat credits: its own price is checked past the slot
    if _message_subscription(session, state_delta):
        # Its message costs nothing on a local subscription; a paid act is reserved where it runs.
        from app.services.access import require_write_access
        from app.services.plan_limits import enforcement_active

        if enforcement_active(current_user):
            require_write_access(current_user)
        return
    if data.intent not in ROUTED_INTENTS:
        check_credit_limit(db, current_user)
        return
    try:
        check_chat_credits(db, current_user, _message_model(session, state_delta))
    except CreditShortfall:
        from app.agents.graph import skill_format
        from app.agents.graph.agent_v2.media_data_adapters import offered_last_turn

        turn = {**(session.state or {}), **state_delta}
        under = None
        if data.intent is None and offered_last_turn(session.state or {}):
            under = UNDER_FLOOR_REFRESH
        elif data.intent is None and skill_format.chosen(turn, str(current_user.id)):
            under = UNDER_FLOOR_FORMAT
        elif _asks_image(data):
            from app.services.images.jobs import require_shown_price

            asked = data.image_defaults
            require_shown_price(db, current_user, asked.model, asked.resolution, len(data.attachment_ids or []))
            under = UNDER_FLOOR_IMAGE
        if under is None:
            raise
        state_delta[UNDER_FLOOR_KEY] = under


def _asks_image(data: SendMessageRequest) -> bool:
    """The message came from the Create image window (``ImageDefaults.asked``)."""
    return data.intent is None and data.image_defaults is not None and bool(data.image_defaults.asked)


def _window(data: SendMessageRequest) -> str | None:
    """The window the message was sent from (``TURN_WINDOW_KEY``): ``image``, ``video`` or None."""
    if _asks_image(data):
        return "image"
    return "video" if data.intent is None and data.video_defaults is not None and data.video_defaults.asked else None


def _credits_left(db, current_user: User, session, data: SendMessageRequest, state_delta: dict) -> int | None:
    """What the user can spend once this turn's message is paid (``TURN_CREDITS_LEFT_KEY``; the Create image
    window's is not, a turn that only draws pays for the image alone), in whole credits; None
    when nothing limits them. Best effort: a failed read leaves the agent without the number, never the turn."""
    from app.plans import turn_total
    from app.services.plan_limits import enforcement_active
    from app.services.publish_credits import publish_credits_available

    try:
        if not enforcement_active(current_user):
            return None
        left = publish_credits_available(db, current_user)
        if left == float("inf"):
            return None
        if not _asks_image(data) and not _message_subscription(session, state_delta):
            left -= turn_total({"model": _message_model(session, state_delta)})
        return max(0, int(left))
    except Exception:  # noqa: BLE001 — a fact for the prompt, never a gate
        logger.warning("[ROUTE] credits left unread", exc_info=True)
        return None


def _trial_left(db, current_user: User) -> dict | None:
    """The AI images and videos a running trial still makes (``TURN_TRIAL_LEFT_KEY``); None where its limits do not bind. Best effort."""
    from app.plans import TRIAL_MAX_IMAGES, TRIAL_MAX_VIDEOS
    from app.services.plan_limits import trial_caps

    try:
        if not trial_caps.applies(current_user):
            return None
        images, videos = trial_caps.started(db, current_user)
        return {"images": max(0, TRIAL_MAX_IMAGES - images), "videos": max(0, TRIAL_MAX_VIDEOS - videos)}
    except Exception:  # noqa: BLE001 — a fact for the prompt, never a gate
        logger.warning("[ROUTE] trial left unread", exc_info=True)
        return None


def _refuse_board_recreate(state: dict, data: SendMessageRequest) -> None:
    """Raise :class:`RecreateNeedsOnePost` for a Recreate button's turn with several posts selected (its errors
    docstring): nothing is written, archived or billed."""
    from app.agents.shared.constants import RECREATE_INTENT
    from app.agents.shared.selection import selected_ids

    if data.intent == RECREATE_INTENT and len(selected_ids(state)) > 1:
        logger.warning("[ROUTE] Recreate with several posts selected refused")
        raise RecreateNeedsOnePost()


def _turn_delta(db, current_user: User, session_id: str, session, data: SendMessageRequest, *, elements: bool,
                generation_input: GenerationInput | None):
    """``(state_delta, element_planned)`` of :func:`dispatch_turn`: its database and Redis reads, in one thread hop."""
    state_delta = build_turn_state_delta(
        db, current_user, session_id, session, data, elements=elements, generation_input=generation_input)
    return state_delta, _plan_element_photos(db, current_user, session_id, session, data, state_delta)


def _check_request_cap(user: User, session, state_delta: dict, cap) -> None:
    """A request whose own ``max_credits`` does not cover its model's message starts nothing, as a balance that
    does not: the model would answer first, at our cost, and be refused after."""
    from app.plans import get_plan
    from app.services.chat_prices import message_credits

    if cap is None or _message_subscription(session, state_delta):
        return
    if (price := message_credits(_message_model(session, state_delta))) > cap:
        raise BudgetExceeded(balance=cap, cost=price, plan=get_plan(user.plan).slug)


def _turn_credits(db, current_user: User, session, data: SendMessageRequest, state_delta: dict, cap=None) -> dict:
    """The credit gates (raise ``LimitExceeded``), then what the turn may still spend, as its state keys."""
    _check_turn_credits(db, current_user, session, data, state_delta)
    _check_request_cap(current_user, session, state_delta, cap)
    return {TURN_CREDITS_LEFT_KEY: _credits_left(db, current_user, session, data, state_delta),
            TURN_TRIAL_LEFT_KEY: _trial_left(db, current_user)}


async def dispatch_turn(
    db, current_user: User, session_id: str, session, data: SendMessageRequest, *, mcp_run: bool = False,
    elements: bool = True, claim: Claim | None = None, generation_input: GenerationInput | None = None,
) -> str:
    """Gate, persist and queue one turn (``turn_queue``); return its task id.

    ``session`` is the caller's already-loaded (and ownership-checked) session.
    ``mcp_run``: the turn an AI app's ``generate_post`` started, marked on its record. ``elements``:
    :func:`build_turn_state_delta`. ``claim``: the post generation this turn is
    (``post_generations.claim``, owned by the caller): its task id is the turn's, its id
    goes with the turn to the worker, and a dispatch that queued nothing gives the claim back;
    ``generation_input`` what its request set (``agents/generation_turn``), sent with ``mcp_run``.
    """
    ensure_session_mode_allowed(db, session.state, current_user)
    _refuse_board_recreate(session.state or {}, data)
    # Off the event loop, here and below: a send held every other request of its process for ~80 ms.
    await run_off_loop(reclaim_stale_slots, current_user.id, session_id)
    if data.intent == GENERATE_VIDEO_INTENT:
        return await _dispatch_video_turn(db, current_user, session_id, session, data)
    if not turn_queue.has_room():
        # Past the queue's cap (or a rollback draining it): the send is refused before
        # anything is written, with the chat limit's busy answer.
        logger.warning("[ROUTE] Turn queue full; send refused session=%s", session_id)
        raise TurnQueueBusy()
    sent = data.message
    state_delta, element_planned = await run_off_loop(
        _turn_delta, db, current_user, session_id, session, data, elements=elements, generation_input=generation_input)

    # The model this turn will actually run with. Read the pending delta first:
    # `session` was loaded at the top of the route and `update_session_state`
    # never mutates it, so `session.state` still holds the PREVIOUS model
    # whenever the user switched models on this turn — which is what used to
    # land in `agent_requests.model` and in every analytics event below.
    # A generate_post request's own model comes first (`base_model_slug`), as the runner reads it.
    model_slug = _message_model(session, state_delta)

    # Plan-based credit gate. Its bypasses (the master switch) are handled inside
    # check_credit_limit. On exceed it raises LimitExceeded, which the global
    # handler maps to a structured 429 (the FE shows an upgrade dialog from it).
    # Preserve the existing limit-exceeded side effects (email + analytics) here.
    image_turn = data.intent == GENERATE_IMAGE_INTENT
    try:
        cap = claim.generation.max_credits if claim is not None else None
        state_delta.update(await run_off_loop(_turn_credits, db, current_user, session, data, state_delta, cap))
    except LimitExceeded as limit_exc:
        request_count = limit_exc.current
        analytics_capture(
            distinct_id=current_user.id,
            event="agent_request_limit_exceeded",
            properties={
                "source": "send_message",
                "session_id": session_id,
                "model": model_slug,
                "request_count": request_count,
                "limit": limit_exc.limit,
            },
        )
        # The words as sent, `/slug`s whole (the chips come back with them) — a
        # shared source's turn never gives back the source block built around them.
        await _record_plan_limit_refusal(current_user.id, session_id, session, sent)
        raise

    # Queue the turn (its request row is written by the turn worker).
    # try_acquire_user_task atomically caps in-flight chats at CHAT_MAX_CONCURRENT
    # per user; it does NOT re-check the credit count. The credit pre-check above
    # is therefore read-then-write, so concurrent requests can overrun the cap by
    # at most CHAT_MAX_CONCURRENT-1 before the success rows are written — bounded,
    # accepted slack rather than a strict gate.
    task_id = claim.generation.task_id if claim is not None else str(uuid4())
    await _wait_for_edit_save(session_id)
    acquire_result = acquire_user_task_reason(str(current_user.id), session_id, task_id)
    if acquire_result != 1:
        if acquire_result == -2:
            raise EditSaveInProgress()
        if acquire_result != -5:
            raise ChatAlreadyGenerating()
        analytics_capture(
            distinct_id=current_user.id,
            event="agent_request_concurrent_limit_hit",
            properties={
                "session_id": session_id,
                "model": model_slug,
                "concurrent_limit": CHAT_MAX_CONCURRENT,
            },
        )
        raise ChatLimitReached()

    # State is persisted only once BOTH gates have passed. Written earlier, a
    # turn refused with 429 (out of credits) or 409 (concurrency) still left the
    # session permanently reconfigured — new model, new post type, new account
    # binding — and named after a message that never ran.
    #
    # Safe to write after acquiring the slot: `update_session_state` only defers
    # to Redis while the session is busy, and the run that would mark it busy is
    # dispatched on the next line.
    # The turn's own record, for a rescue that runs before the runner wrote the
    # user's message (TURN_RECORD_KEY). A turn that passed both gates is no
    # longer a refused first message.
    # Its task id names the turn for what the run marks on it (a photo read bills it,
    # graph/pipeline/photo_notes.photos_read_this_turn).
    state_delta[TURN_RECORD_KEY] = {"message": data.message, "started_at": time.time(), "task_id": task_id}
    if mcp_run:
        from app.services.studio_placement import MCP_RUN_KEY

        state_delta[TURN_RECORD_KEY][MCP_RUN_KEY] = True
    post_generation = claim.generation.id if claim is not None else None
    if post_generation is not None:
        from app.services.studio_placement import GENERATION_KEY

        state_delta[TURN_RECORD_KEY][GENERATION_KEY] = str(post_generation)
    begun = False
    state_delta[UNSENT_REASON_KEY] = None
    state_delta[UNSENT_MESSAGE_KEY] = None
    image_generation_id = None
    bases: list = []  # the image turn's chat photos of the post images it draws from
    state_written = False
    try:
        if claim is not None:
            post_generations.begin_dispatch(db, post_generation, claim.token, session_id)
            begun = True
        if any(key in state_delta for key in BOARD_KEYS):
            await _board_under_slot(db, current_user, session_id, session.state or {}, state_delta)
        if image_turn:
            # The image's own gates (its price, the hourly limit, the photos, the target):
            # each refusal is the send's HTTP error, with nothing written to the chat.
            from app.agents.graph.pipeline import carousel
            from app.schemas.images import ImageReference
            from app.services.images import chat_turn

            # A carousel slide's Regenerate or Try again is drawn as the deck drew it —
            # its words as they stand, a follower from the cover as it stands — and stays that slide.
            image = data.image
            slide = await run_off_loop(
                carousel.slide_entry, db, session.state, current_user.id,
                replace_media_id=image.replace_media_id, slide_of=image.slide_of,
            )
            if slide is not None:
                refs = carousel.slide_references(session.state, slide, [r.model_dump(mode="json") for r in image.references])
                image = image.model_copy(update={
                    "prompt": carousel.slide_redraw_prompt(slide) or image.prompt,
                    "references": [ImageReference.model_validate(r) for r in refs],
                })
            generation, created, bases = await run_off_loop(
                partial(chat_turn.request, elements=elements and slide is None),
                db, current_user, session_id, session.state, image,
            )
            if not created:
                # The same press again: its turn is already in this chat; nothing runs twice.
                clear_task_keys(str(current_user.id), session_id, task_id)
                return task_id
            image_generation_id = generation.id
            state_delta[TURN_IMAGE_KEY] = chat_turn.turn_state(
                generation, image,
                version_of=await run_off_loop(chat_turn.known_version, db, current_user, session_id, image.version_of),
            )
            if slide is not None:
                state_delta[carousel.SLIDES_KEY] = carousel.with_slide(session.state, generation.id, slide)
        # The turn's photos become this chat's only now, past both gates
        # (chat_attachments/binding.py); a refused one releases the slot below.
        element_photo = (
            await run_off_loop(element_photos.attach, db, current_user, element_planned)
            if element_planned.photos else element_planned
        )
        brought = await _attach_posts(db, current_user, session_id, data, state_delta,
                                      sent if elements and not mcp_run else None)
        state_delta.update(brought.delta)
        wanted = [*(data.attachment_ids or ()), *(UUID(i) for _, i in element_photo.photos),
                  *(row.id for row, _ in brought.files)]
        document_ids = list(dict.fromkeys(data.document_ids or ()))
        bound = (
            {row.id: row for row in await run_off_loop(
                bind_photos, db, current_user.id, session_id, wanted, document_ids)}
            if wanted or document_ids else {}
        )
        photos = [bound[i] for i in dict.fromkeys(data.attachment_ids or ())]
        sent_documents = [bound[i] for i in document_ids]
        state_delta.update(await _adopt_late_images(db, current_user.id, session_id, session.state))
        state_delta.update(turn_photos_delta(
            {**session.state, **state_delta}, photos, data.client_turn_id,
            [*bases, *((bound[row.id], media_id) for row, media_id in brought.files)],
            [(bound[UUID(i)], image.mark()) for image, i in element_photo.photos],
            [image.mark() for image in element_photo.missing],
        ))
        state_delta[PENDING_TURN_META_KEY] = {**(state_delta.get(PENDING_TURN_META_KEY) or {}), **brought.meta}
        if photos:
            state_delta[TURN_RECORD_KEY]["photos"] = [str(p.id) for p in photos]
        if sent_documents:
            # Apart from the photos (doc_registry): numbered "document N", the text read from the row on demand.
            state_delta.update(doc_registry.documents_delta({**session.state, **state_delta}, sent_documents))
            state_delta[PENDING_TURN_META_KEY] = {**(state_delta.get(PENDING_TURN_META_KEY) or {}),
                                                  doc_registry.META_KEY: [str(d.id) for d in sent_documents]}
            state_delta[TURN_RECORD_KEY][doc_registry.META_KEY] = [str(d.id) for d in sent_documents]
        await update_session_state(current_user.id, session_id, state_delta, with_events=False)
        state_written = True
        _stamp_element(state_delta, db, current_user.id, task_id)
        from app.services.sessions.stub_turn import runs_graph

        if settings.studio_stub_turn and not runs_graph(data.message, data.intent):
            # A local stack's stand-in for the graph run (stub_turn.py): inline, so the
            # slot is released here and the page's task poll reads "none" at once. A
            # structured stub message or a button no model reads runs the graph below.
            from app.services.sessions.stub_turn import run_stub_turn

            try:
                await run_stub_turn(db, current_user, session_id, data.message,
                                    generation=(post_generation, task_id) if post_generation is not None else None)
            finally:
                clear_task_keys(str(current_user.id), session_id, task_id)
            return task_id
        logger.info(f"[ROUTE] Queueing the turn for session={session_id}")
        try:
            turn_queue.enqueue(turn_queue.make_payload(task_id, session_id, str(current_user.id),
                                                       data.message, model_slug, post_generation))
        except turn_queue.TurnQueueFull as exc:
            raise TurnQueueBusy() from exc
    except Exception:
        # The slot is already held; without releasing it the chat reports
        # "already generating" until the Redis TTL lapses ten minutes later. The
        # first turn's skills are back before it is released: a retry that takes the
        # slot reads them, and no restore lands after a later send.
        try:
            await _keep_first_turn_skills(current_user.id, session_id, session, state_written, sent)
        finally:
            clear_task_keys(str(current_user.id), session_id, task_id)
        if begun:
            db.rollback()
            post_generations.undo_dispatch(db, post_generation, claim.token)
        if image_generation_id is not None:
            # Asked for but never run: its hold on the balance goes with it.
            from app.services.images import chat_turn

            await run_off_loop(chat_turn.abandon, db, image_generation_id)
        raise
    return task_id


async def _dispatch_video_turn(db, current_user: User, session_id: str, session, data: SendMessageRequest) -> str:
    """A video turn (``intent="generate_video"``; ``sessions/video_turn``): the chat's slot
    held while the user's message is written and its one generation started (a confirm-first model: its offer
    card logged, nothing started), then released — no agent turn
    runs. Every refusal (the slot, the video's gates and price) is the send's HTTP error, with nothing written
    to the chat. The same message again answers its generation and writes nothing twice."""
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
    from app.services.adk_session import append_user_message
    from app.services.sessions import video_turn
    from app.services.sessions.messages import user_event_delta

    prompt = data.message  # as typed: `/slug` and `@slug` are the video writer's to read
    state = session.state or {}
    key = video_turn.idempotency_key(current_user.id, session_id, data.video, data.client_turn_id)
    state_delta = await run_off_loop(build_turn_state_delta, db, current_user, session_id, session, data)
    await run_off_loop(_check_turn_credits, db, current_user, session, data, state_delta)
    task_id = str(uuid4())
    await _wait_for_edit_save(session_id)
    acquire_result = acquire_user_task_reason(str(current_user.id), session_id, task_id)
    if acquire_result != 1:
        if acquire_result == -2:
            raise EditSaveInProgress()
        if acquire_result != -5:
            raise ChatAlreadyGenerating()
        raise ChatLimitReached()
    state_written = False
    try:
        state = await _board_under_slot(db, current_user, session_id, state, state_delta)
        photo_ids = list(dict.fromkeys(data.attachment_ids or ()))
        await run_off_loop(video_turn.require_photos, db, current_user.id, session_id, photo_ids)
        row = offer = None
        if video_turn.confirms(data.video.model):
            # A confirm-first model (Seedance 2.x): an offer card with the prompt, nothing started.
            if video_turn.offer_logged(state, key):
                return task_id  # the same message again: its turn is in this chat already
            offer, linked = await run_off_loop(partial(
                video_turn.offer, db, current_user, session_id, state, data.video,
                prompt=prompt, key=key, photos=photo_ids, skill_ids=data.skill_ids,
            ))
        else:
            row, created, linked = await run_off_loop(partial(
                video_turn.request, db, current_user, session_id, state, data.video,
                prompt=prompt, key=key, photos=photo_ids,
            ))
            if not created and video_turn.logged(state, row):
                return task_id  # the same message again: its turn is in this chat already
        bound = {r.id: r for r in await run_off_loop(bind_photos, db, current_user.id, session_id, photo_ids)} \
            if photo_ids else {}
        photos = [bound[i] for i in photo_ids]
        sent_at = time.time()
        state_delta[TURN_RECORD_KEY] = {"message": data.message, "started_at": sent_at, "task_id": task_id}
        if photos:
            state_delta[TURN_RECORD_KEY]["photos"] = [str(p.id) for p in photos]
        state_delta[UNSENT_REASON_KEY] = None
        state_delta[UNSENT_MESSAGE_KEY] = None
        state_delta.update(await _adopt_late_images(db, current_user.id, session_id, state))
        state_delta.update(turn_photos_delta({**state, **state_delta}, photos, data.client_turn_id))
        if linked is not None:
            # A board post's new shadow: its link, as the card's own upload writes it.
            state_delta["posts"] = [{**p, "db_post_id": linked["db_post_id"]}
                                    if isinstance(p, dict) and p.get("id") == linked.get("id") else p
                                    for p in state.get("posts") or []]
        after = {**state, **state_delta}
        # Its card, stamped just after the message: it sits under it (running, then "Video N"; an offer to check).
        entry = (await run_off_loop(video_turn.card_entry, db, row, after, sent_at + 0.001) if row is not None
                 else video_turn.offer_entry(offer, after, sent_at + 0.001))
        state_delta[ACTION_CARDS_LOG_KEY] = video_turn.with_entry(after.get(ACTION_CARDS_LOG_KEY), entry)
        await update_session_state(current_user.id, session_id, state_delta, with_events=False)
        state_written = True
        _stamp_element(state_delta)
        await append_user_message(current_user.id, session_id, data.message,
                                  state_delta=user_event_delta({**state, **state_delta}), timestamp=sent_at)
        if row is not None:
            logger.info("[ROUTE] Video turn session=%s generation=%s created=%s", session_id, row.id, created)
        else:
            logger.info("[ROUTE] Video turn session=%s offer=%s (to confirm)", session_id, key)
        return task_id
    except Exception:
        # A generation already asked for runs on: its clip still becomes this chat's "Video N" (``late``).
        await _keep_first_turn_skills(current_user.id, session_id, session, state_written, prompt)
        raise
    finally:
        clear_task_keys(str(current_user.id), session_id, task_id)


def _stamp_element(state_delta: dict, db=None, user_id=None, turn_key=None) -> None:
    """``last_used_at`` of the items this turn's message put in, off the loop; with ``db``, a chat turn's
    ``element_used`` (surface ``chat``, once per element and turn) — a video turn's is counted by its
    generation or card."""
    used = state_delta.get(TURN_ELEMENT_KEY) or {}
    ids = [ref["id"] for ref in used.get("message") or []]
    if ids:
        from app.services.elements import stamp_used

        run_soon_off_loop(stamp_used, ids)
        if db is not None:
            from app.services.videos.element_refs import capture_ids

            capture_ids(db, user_id, ids, "chat", turn_key)


async def _keep_first_turn_skills(user_id, session_id: str, session, state_written: bool, sent: str) -> None:
    """A turn whose dispatch failed after its state was written keeps the text as sent,
    `/slug`s whole, for "Put it in the message box" (a chat with no message shows it),
    and a first turn the skills the chat was created with for the Retry,
    which sends none. The shown text this turn left waiting goes with it, so
    the next message never shows as this one. Best effort: the send's own
    error is what the user is owed."""
    if not state_written:
        return
    from app.agents.shared.turn_skills import CREATE_SKILLS_KEY

    delta: dict[str, Any] = {
        UNSENT_MESSAGE_KEY: sent or None, PENDING_SHOWN_KEY: (session.state or {}).get(PENDING_SHOWN_KEY),
    }
    ids = create_skill_ids(session.state or {})
    if ids:
        delta[CREATE_SKILLS_KEY] = ids
    try:
        await update_session_state(user_id, session_id, delta, with_events=False)
    except Exception:
        logger.error("[ROUTE] first-turn skills not kept session=%s", session_id, exc_info=True)


async def _attach_posts(db, current_user: User, session_id: str, data: SendMessageRequest, state_delta: dict,
                        typed: str | None):
    """The saved posts this message brings (``attached_posts.attach``); a button's turn brings none. The board is
    read again under the turn's slot: a turn that ended, or a card edited, since this send loaded the chat stays."""
    from app.services.adk_session import get_session
    from app.services.posts import post_link
    from app.services.sessions import attached_posts

    if data.intent or not (data.draft_ids or (typed and post_link.links_in(typed))):
        return attached_posts.Attached()
    fresh = await get_session(current_user.id, session_id, with_events=False)
    state = {**state_delta, **dict((fresh.state if fresh else None) or {})}
    # The board this send pinned or healed (:func:`_board_under_slot`).
    state.update({key: state_delta[key] for key in BOARD_KEYS if key in state_delta})
    brought = await run_off_loop(attached_posts.attach, db, current_user, state, data.draft_ids or [], typed)
    analytics_capture(distinct_id=current_user.id, event="chat_post_attached", properties={
        "session_id": session_id, "posts": len(brought.meta.get(attached_posts.META_KEY) or []),
        "links_not_opened": len(brought.meta.get(attached_posts.LINKS_META_KEY) or []),
        "from": "attachment" if data.draft_ids else "link", "files": len(brought.files),
    })
    return brought


async def _adopt_late_images(db, user_id, session_id: str, state: dict) -> dict:
    """The state write that numbers the chat's photos no turn numbered: generated after their
    turn was stopped, or drawn on a board post outside a turn (with its message; see
    ``images.chat_turn.late``); ``{}`` when there are none."""
    from app.services.images import chat_turn

    return (await run_off_loop(chat_turn.late, db, user_id, session_id, state or {})).delta(state)
