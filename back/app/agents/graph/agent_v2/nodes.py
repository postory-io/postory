"""Agent v2's code nodes: the turn's start, its sources, its end.

* ``agent_entry`` — ``posts_entry``'s model-free start (``posts_workflow.entry_shortcut``: the board
  synced, a card button's or the dev stub's route), then the account-language read; the "Fix & Format" skill's fast path
  (``skill_format``); else on to ``agent_source``. No router payload.
* ``agent_source`` — what ``route_mapper`` did for a Post-assistant turn: the own-post link, the
  turn's manual skills, a Chrome selection stored as the chat's source. Nothing is read here: the
  agent reads a link (``read_link``, a ``create`` from a link) or looks at a chat photo
  (``look_at_photo``, the rule for photos) only when the request needs it — a photo only attached to a
  post, made a cover or drawn from is never read. One case always needs the look: photos sent with no
  words (a video of up to 3 minutes too), read here (``read_wordless_photos``) by ``look_at_photo``'s
  and ``watch_video``'s own read and charge; none of
  them covered by the credits, their price is the turn's answer and the agent does not run. And a saved post the
  message brings (``sessions/attached_posts``): its photos are read here too (``attached_photos``), its videos only
  by the agent, when the request is about them. It
  hands the agent no input: ``chat_agent`` is a chat-mode agent and reads the chat itself (``workflow``).
* ``agent_done`` — the silent end after the agent's reply.

Their progress chips are scoped (``PROGRESS_SCOPE``): the chat-mode agent reads only unscoped
events as the conversation, so a chip never reaches it as "[agent_wf] said: [progress:…]", while
the runner and the chat's message list still show it (neither reads the scope).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.action_settings import clear_action_settings
from app.agents.generation_turn import clear_generation_turn
from app.agents.graph.intent_router import ASSIST_ROUTE
from app.agents.graph.pipeline.account_language import start_account_language
from app.agents.graph.pipeline.own_post_link import OWN_POST_LINK_KEY, own_post_link
from app.agents.graph import skill_format
from app.agents.graph.posts_workflow import entry_shortcut
from app.agents.graph.pipeline.usage_state import mark_noop
from app.agents.graph.progress import progress_event
from app.agents.graph.reply_language import localize_reply
from app.agents.shared.browser_capture import store_selection
from app.agents.shared.constants import CONNECTOR_APPROVAL_INTENT, TURN_INTENT_KEY
from app.agents.shared.tool_connectors import CONNECTORS_KEY
from app.agents.graph.agent_v2.elements_index import ELEMENTS_KEY, read_elements_index
from app.agents.graph.agent_v2.set_adapters import SETS_KEY, read_sets_index
from app.agents.graph.agent_v2.video_series import SERIES_KEY, read_video_series
from app.agents.shared.turn_skills import apply_router_skills
from app.services import turn_credits

logger = logging.getLogger(__name__)

#: ``agent_entry``'s route to the agent (every turn no button or stub takes), and ``agent_source``'s.
AGENT_ROUTE = "AGENT"
#: The chip while the agent thinks (front ``toolInfo.ts``).
CHAT_AGENT_PROGRESS = "chat_agent"
#: The scope of this graph's progress chips (module docstring).
PROGRESS_SCOPE = "agent_v2_progress"
#: True when the user's previous message got no reply (its turn failed or was stopped): the agent
#: is told it has moved on (``prompt.chat_agent_instruction``), or the chat-mode history, which
#: still holds that message unanswered, has it answer the old message first (B1 qa round 1).
PREV_UNANSWERED_KEY = "_v2_prev_unanswered"
#: Each board post's delivery state per account (``card_issues.board_locks``), read once a turn in ``agent_source``
#: so every model call of the turn lists the same board (``prompt._delivery_mark``); None: not read.
BOARD_LOCKS_KEY = "_v2_board_locks"
#: True when ``agent_source`` read the board's media this turn (``post_media.load``: the chat has live photos or
#: videos and the board posts), so the per-turn facts say which post carries which (``post_media.placement_line``);
#: False: an earlier turn's stash, never shown.
POST_MEDIA_READ_KEY = "_v2_post_media_read"


def _shown_text(event: Any) -> bool:
    """A reply the chat shows: visible text that is no progress chip, no reasoning, unscoped."""
    from app.agents.graph.progress import parse_progress_marker

    if getattr(event, "isolation_scope", None) or event.content is None:
        return False
    return any(part.text and part.text.strip() and not getattr(part, "thought", False)
               and parse_progress_marker(part.text) is None for part in event.content.parts or [])


def previous_turn_unanswered(session: Any, invocation_id: Optional[str]) -> bool:
    """Whether the user's last message before this turn has no reply after it (read from the
    events' authors and parts, never their words; today's graph's router and planner output is no
    reply, ``legacy_history``)."""
    from app.agents.graph.agent_v2.legacy_history import is_graph_plumbing

    events = [e for e in getattr(session, "events", None) or [] if e.invocation_id != invocation_id]
    last_user = next((i for i in range(len(events) - 1, -1, -1)
                      if events[i].author == "user" and _shown_text(events[i])), None)
    if last_user is None:
        return False
    return not any(e.author != "user" and _shown_text(e) and not is_graph_plumbing(e)
                   for e in events[last_user + 1:])


async def agent_entry_node(ctx: Context, node_input: Any):
    """A button or stub turn to its branch; any other turn to ``agent_source``."""
    from app.agents.graph.pipeline.blocker_line import RECORD_KEY

    clear_action_settings(ctx.state)  # nor does a stopped batch's named model or post type reach this turn
    clear_generation_turn(ctx.state)
    ctx.state[RECORD_KEY] = None  # a batch cut off last turn never mutes this turn's "won't go out" line
    shortcut = await entry_shortcut(ctx)
    if shortcut is not None:
        logger.info("[GRAPH:v2] agent_entry: shortcut %s", shortcut.actions.route)
        yield shortcut
        return
    if ctx.state.get(TURN_INTENT_KEY) == CONNECTOR_APPROVAL_INTENT:
        from app.agents.graph.agent_v2 import click_gate
        from app.agents.shared.constants import TURN_OFFER_ID_KEY

        if click_gate.is_held_offer(ctx.state, str(ctx.state.get(TURN_OFFER_ID_KEY) or "")):
            # The card of changes held for a click (click_gate): its Approve runs them with no model.
            async for event in click_gate.answer_click(ctx):
                yield event
            return
        # A connector approval card's click: the broker runs or refuses the call; an
        # approved result goes on to the agent, anything else is the turn's one line.
        from app.agents.graph.agent_v2.connector_approval import decide

        answered = await decide(ctx)
        if answered is not None:
            yield answered
            return
    yield scoped(progress_event(CHAT_AGENT_PROGRESS))
    # The selected account's posting language, read beside the turn.
    start_account_language(ctx)
    # The user's "Fix & Format" skill chosen: one fast call formats their text or a board post,
    # else the agent takes the turn with the skill as guidance (skill_format).
    fast: dict = {}
    async for event in skill_format.run(ctx, fast, wrap=scoped):
        yield event
    if fast.get("handled"):
        return
    if refused := await turn_credits.floor_refusal(ctx.state):  # let in for a format it turned out not to be
        mark_noop(ctx.state)
        yield Event(message=await localize_reply(ctx.state, refused))
        return
    yield Event(route=AGENT_ROUTE)


def scoped(event: Event) -> Event:
    """A progress chip kept out of the agent's conversation (module docstring)."""
    event.isolation_scope = PROGRESS_SCOPE
    return event


async def agent_source_node(ctx: Context, node_input: Any):
    """Read the turn's sources, then hand the agent its input (module docstring)."""
    state = ctx.state
    message = state.get("_turn_message", "") or ""
    typed = not state.get(TURN_INTENT_KEY)
    # A link to the user's own post is looked at through their channel's data, never read
    # as a web page (route_mapper's rule for a consultant surface).
    state[OWN_POST_LINK_KEY] = own_post_link(state, message) if typed else None
    if typed:
        store_selection(state, message)  # a selection shared from Chrome: its text is the chat's source
        _mark_unfinished_link(state)
        from app.agents.shared.browser_capture import turn_capture
        from app.agents.shared.outside_text import mark

        if turn_capture(state, message) is not None:  # a page's words came with the message: outside text
            mark(state, getattr(ctx, "invocation_id", None))
    # The skills the user sent with the message, and none an earlier turn took: no router here, the agent
    # takes one of its own with use_skill (tools.py).
    apply_router_skills(state, None, ASSIST_ROUTE)
    state["_turn_intent"] = ASSIST_ROUTE
    state[PREV_UNANSWERED_KEY] = previous_turn_unanswered(ctx.session, getattr(ctx, "invocation_id", None))
    import asyncio

    from app.agents.graph.pipeline.chat_photos import _turn_id

    from app.services.chat_attachments import registry

    wordless = wordless_photos(state) if typed else []
    if wordless:
        yield scoped(progress_event("read_photos" if any(registry.is_photo(e) for e in wordless) else "read_videos"))
    state[BOARD_LOCKS_KEY], state[POST_MEDIA_READ_KEY], state[CONNECTORS_KEY], _ = await asyncio.gather(
        read_board_locks(state), read_post_media(state), read_connectors(state, str(getattr(ctx.session, "id", "") or "")),
        read_wordless_photos(state, wordless, _turn_id(ctx)))
    state[ELEMENTS_KEY] = await read_elements_index(state)  # after them: one small query, its own session
    state[SETS_KEY] = await read_sets_index(state)
    state[SERIES_KEY] = await read_video_series(state)  # a video chat's parts; None in any other
    if wordless:
        from app.agents.graph.pipeline.photo_notes import only_unpaid_photos, unpaid_line

        if only_unpaid_photos(state):
            # The agent gets an empty message here and answers "No further action is needed", whatever its rules
            # say (and again on a live turn with the rule reworded): the price is the answer.
            mark_noop(state)
            yield Event(message=await localize_reply(state, unpaid_line(state)))
            return
        yield scoped(progress_event(CHAT_AGENT_PROGRESS))
    if brought := attached_photos(state) if typed else []:
        yield scoped(progress_event("read_photos"))
        await read_wordless_photos(state, brought, _turn_id(ctx))
        yield scoped(progress_event(CHAT_AGENT_PROGRESS))
    yield Event(output=None, route=AGENT_ROUTE)


def attached_photos(state: Any) -> list[dict]:
    """The photos of the saved posts this message brought that have no note yet (the turn's ``post_media`` read
    names them), at most ``READ_BUDGET``; the rest stay for the agent's own look."""
    from app.agents.graph.pipeline import photo_notes, post_media
    from app.agents.graph.pipeline.chat_photos import MAX_TRIES, READ_BUDGET
    from app.services.chat_attachments import registry
    from app.services.sessions.attached_posts import of_turn

    media = post_media.stashed(state)
    theirs = {str(i) for post in of_turn(state) for item in media.get(str(post["board_id"])) or []
              for i in item.get("chat_ids") or []}
    if not theirs:
        return []
    known = photo_notes.notes(state)

    def unread(entry: dict) -> bool:
        note = known.get(str(entry["id"])) or {}
        return not photo_notes.readable(note) and int(note.get("tries") or 0) < MAX_TRIES

    return [e for e in photo_notes.live_entries(state)
            if str(e["id"]) in theirs and registry.is_photo(e) and not e.get("generated")
            and not registry.expired(e) and unread(e)][:READ_BUDGET]


def wordless_photos(state: Any) -> list[dict]:
    """The photos this message sent with no words, not seen yet: the agent's rule always has it look at them
    first (``photo_notes._turn_rules``), and a model may skip that line (a non-answer),
    so they are read before it runs. Never on a message with words (a photo only attached is
    never read), never a Elements photo (``this_turn_ids``), an audio file or a video over
    ``chat_videos.UNASKED_MAX_SECONDS`` (its price is said first); at most ``READ_BUDGET`` (the rest stay
    unseen, for the agent's own look)."""
    from app.agents.graph.pipeline import photo_notes
    from app.agents.graph.pipeline.chat_photos import READ_BUDGET
    from app.agents.graph.pipeline.chat_videos import unasked
    from app.services.chat_attachments import registry

    if (state.get("_turn_message") or "").strip():
        return []
    sent, known = set(photo_notes.this_turn_ids(state)), photo_notes.notes(state)
    return [e for e in photo_notes.live_entries(state)
            if str(e["id"]) in sent and not e.get("generated") and not registry.expired(e)
            and (not known.get(str(e["id"])) if registry.is_photo(e)
                 else registry.kind(e) == registry.VIDEO and unasked(e)
                 and (known.get(str(e["id"])) or {}).get("unwatched"))][:READ_BUDGET]


async def read_wordless_photos(state: Any, entries: list[dict], turn_id: str) -> None:
    """Look at ``entries`` (``wordless_photos``, ``attached_photos``) as ``look_at_photo`` does (``chat_photos.look``: its note, its
    charge); the turn's photo status says which failed or the credits did not cover (``photo_notes._turn_rules``)."""
    import asyncio

    from app.agents.graph.pipeline import photo_notes
    from app.agents.graph.pipeline.chat_photos import look
    from app.agents.graph.pipeline.chat_videos import watch
    from app.services.chat_attachments import registry

    if not entries:
        return
    async def one(entry: dict) -> tuple[Any, Any]:
        if registry.is_photo(entry):
            return await look(state, entry, None, turn_id)
        seen = await watch(state, entry)
        return seen.note, seen.short

    results = await asyncio.gather(*(one(e) for e in entries))
    status = photo_notes.turn_status(state)
    for entry, (note, short) in zip(entries, results):
        if short is not None:
            status["unpaid"].append(entry["n"])
            status.setdefault("short", [short.cost, short.balance])  # the first refusal's numbers
        else:
            status["read" if note is not None else "failed"].append(entry["n"])
    state[photo_notes.TURN_STATUS_KEY] = status
    logger.info("[GRAPH:v2] photos read before the agent: read=%s failed=%s unpaid=%s",
                status["read"], status["failed"], status["unpaid"])


async def read_post_media(state: Any) -> bool:
    """Read the board's media (``post_media.load``) when the chat has a live photo or video and the board a post,
    or the message brought a saved post; whether it was read (its failure is ``post_media.READ_FAILED_KEY``)."""
    from app.agents.graph.pipeline import post_media
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.services.sessions.attached_posts import of_turn

    if not (live_entries(state) or of_turn(state)) or not any(isinstance(p, dict) and p.get("id") for p in state.get("posts") or []):
        return False
    await post_media.load(state)
    return True


async def read_connectors(state: Any, session_id: str = "") -> Optional[list]:
    """The user's tool connections for this turn's block and ``use_connector``, off the
    loop: our own facts only (``tool_connectors.turn_entries``); None with none, in an AI app's turn, or when
    the read failed. What this chat's connectors already ran is kept beside it (``tool_connectors.RECENT_KEY``), and
    whether one of them reads public social media (``tool_connectors.SOCIAL_KEY``)."""
    import asyncio

    from app.agents.graph.pipeline.carousel import mcp_run
    from app.agents.shared import tool_connectors as tc
    from app.services.tool_connectors.catalog import SOCIAL_READER

    user_id = state.get("_user_id")
    if session_id:
        state[tc.RECENT_KEY] = None
    state[tc.SOCIAL_KEY] = None
    if not user_id or mcp_run(state):
        return None
    try:
        rows = await asyncio.to_thread(tc.load_now, user_id)
        if rows and session_id:
            state[tc.RECENT_KEY] = await asyncio.to_thread(tc.recent_now, user_id, session_id) or None
    except Exception:  # noqa: BLE001 — the turn goes on without them
        logger.warning("[GRAPH:v2] tool connections not read", exc_info=True)
        return None
    social = [r.usable for r in rows if r.provider_slug == SOCIAL_READER]
    # One switched off or to reconnect stays None: the connectors' own line says what it needs.
    state[tc.SOCIAL_KEY] = (any(social) or None) if social else False
    return tc.turn_entries(rows, tc.stored_ids(state)) or None


async def read_board_locks(state: Any) -> Optional[dict]:
    """The board's delivery states fresh from the DB (a post scheduled, sent or failed outside the chat),
    off the event loop; None when the read failed (logged in ``load_board_locks``)."""
    import asyncio

    from app.services.sessions.card_issues import load_board_locks

    posts = [dict(p) for p in state.get("posts") or [] if isinstance(p, dict)]
    return await asyncio.to_thread(load_board_locks, state.get("_user_id"), posts)


def _mark_unfinished_link(state: Any) -> None:
    """An unfinished link in the message ("youtube.com/watch?v=…") is kept as this turn's failed read, as
    ``read_turn_link`` keeps it, never fetched: a reply asking for the whole link is free
    (``executor.failed_link_only``), and ``read_link`` or a create of it answers the same error."""
    from app.agents.graph.pipeline.assist_source import turn_link
    from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY
    from app.agents.tools.link_tools.shared import UNFINISHED_LINK_ERROR, unfinished_link

    url = turn_link(state)
    if url and unfinished_link(url):
        state[LINK_READ_FAILED_KEY] = {"url": url, "reason": "unfinished", "error": UNFINISHED_LINK_ERROR}


def agent_done_node(ctx: Context, node_input: Any) -> None:
    """The silent end after the agent's reply."""
    return None


def button_done_node(ctx: Context, node_input: Any) -> None:
    """The silent end of a button's branch (``posts_workflow.assist_done_node``)."""
    return None
