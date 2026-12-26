"""ADK events → chat messages, with the per-process parse cache.

Moved out of ``app/api/routes/sessions.py``; that route re-exports every name here.

``_messages_cache`` is module state. The route and the ``app.services.sessions``
facade import this very dict object, never a copy, so a ``.clear()`` or a
``del`` through any of the three names is seen by all of them. Nothing may
rebind it (``_messages_cache = {}``) — that would split them silently.

``_parse_events_to_messages`` is looked up on THIS module at call time, so a
test that counts parses patches ``app.services.sessions.messages``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from app.agents.shared.constants import TURN_IMAGE_KEY, TURN_RECORD_KEY
from app.schemas.session import (
    AttachedPostRef,
    ElementUsedRef,
    ChatMessage,
    GeneratedSessionPostResponse,
    ImageRequestView,
    MessageType,
    SessionCapture,
)
from app.services.chat_attachments import doc_registry
from app.services.chat_attachments import registry as photo_registry
from app.services.sessions import tool_sources

#: On the user event's ``_turn_meta``: the generation an image turn asked for, so its
#: bubble shows an image request rather than words the user typed.
IMAGE_GENERATION_META_KEY = "image_generation_id"

#: What a user message SHOWS when it differs from what the turn read: set on the
#: user event's own ``state_delta`` (``user_event_delta``), so the transcript shows the
#: user's words as typed while the turn reads them with their `$items` put in, `/slugs` cut.
SHOWN_MESSAGE_KEY = "_shown_message"
#: The shown text waiting for the chat's next user event (written with the chat).
PENDING_SHOWN_KEY = "_pending_shown_message"
#: On the user event's ``state_delta``: the page or selection shared from Chrome its turn
#: read (``browser_capture.capture_view``), shown under the user's words from this data —
#: the turn read it as a delimited block the bubble never shows.
SHOWN_CAPTURE_KEY = "_shown_capture"
#: The shown capture waiting for the chat's next user event (``sessions/chat.py``).
PENDING_SHOWN_CAPTURE_KEY = "_pending_shown_capture"
#: On the user event's ``_turn_meta``: the turn's id (``TURN_RECORD_KEY.task_id``), which
#: what the turn logs is keyed by (``skills_used``: its applied skills).
TURN_ID_META_KEY = "turn_id"
#: This turn's elements: ``{"message": [{id, slug, name}]}``, written every
#: turn (``sessions/chat.py``).
TURN_ELEMENT_KEY = "_turn_element"
#: On the user event's ``_turn_meta``: the items its text names (``ChatMessage.elements_used``).
ELEMENT_META_KEY = "elements"
#: On a reply written outside its turn's invocation (``agent_run_rescue``'s closing line,
#: a ``run-rescue-…`` event): ``{"turn_id": …}``, the turn it answers, so what that turn
#: logged still binds to it (``skills_used``).
REPLY_META_KEY = "_reply_meta"


def reply_meta_delta(state) -> dict:
    """The ``state_delta`` entry that binds a reply written outside the runner to its
    turn (:data:`REPLY_META_KEY`); ``{}`` when the turn has no id."""
    turn = (state or {}).get(TURN_RECORD_KEY)
    task_id = turn.get("task_id") if isinstance(turn, dict) else None
    return {REPLY_META_KEY: {TURN_ID_META_KEY: str(task_id)}} if task_id else {}


def _reply_turn_id(evt) -> Optional[str]:
    meta = _event_delta(evt).get(REPLY_META_KEY)
    turn_id = meta.get(TURN_ID_META_KEY) if isinstance(meta, dict) else None
    return turn_id if isinstance(turn_id, str) else None


def user_event_delta(state) -> dict:
    """The next user event's ``state_delta``, its pending keys spent.

    The shown text when one waits (``PENDING_SHOWN_KEY``), and always the turn's
    meta (``_turn_meta``: its photos and client turn id, ``{}`` for none; an image
    turn's generation id, from ``TURN_IMAGE_KEY``, which ``dispatch_turn`` resets on
    every other turn) — so the bubble keeps them across reloads and the state never
    carries an earlier turn's. Every writer of a user event uses it: the runner, a
    rescue that restores the message, the local stub turn.
    """
    state = state or {}
    delta: dict = {}
    text = state.get(PENDING_SHOWN_KEY)
    if isinstance(text, str) and text.strip():
        delta[SHOWN_MESSAGE_KEY] = text
        delta[PENDING_SHOWN_KEY] = None
    capture = state.get(PENDING_SHOWN_CAPTURE_KEY)
    if isinstance(capture, dict):
        delta[SHOWN_CAPTURE_KEY] = capture
        delta[PENDING_SHOWN_CAPTURE_KEY] = None
    meta = state.get(photo_registry.PENDING_TURN_META_KEY)
    turn_meta = dict(meta) if isinstance(meta, dict) else {}
    image = state.get(TURN_IMAGE_KEY)
    if isinstance(image, dict) and image.get("generation_id"):
        turn_meta[IMAGE_GENERATION_META_KEY] = str(image["generation_id"])
    turn = state.get(TURN_RECORD_KEY)
    if isinstance(turn, dict) and turn.get("task_id"):
        turn_meta[TURN_ID_META_KEY] = str(turn["task_id"])
    found = state.get(TURN_ELEMENT_KEY)
    if isinstance(found, dict) and found.get("message"):
        turn_meta[ELEMENT_META_KEY] = found["message"]
    delta[photo_registry.TURN_META_KEY] = turn_meta
    delta[photo_registry.PENDING_TURN_META_KEY] = None
    return delta


def _event_delta(evt) -> dict:
    delta = getattr(getattr(evt, "actions", None), "state_delta", None)
    return delta if isinstance(delta, dict) else {}


def _shown_text(evt, content: str) -> str:
    shown = _event_delta(evt).get(SHOWN_MESSAGE_KEY)
    return shown if isinstance(shown, str) and shown.strip() else content


def _shown_capture(capture: dict) -> Optional[SessionCapture]:
    try:
        return SessionCapture.model_validate(capture)
    except ValueError:
        return None


def _element_refs(raw) -> Optional[list[ElementUsedRef]]:
    refs = []
    for item in raw if isinstance(raw, list) else []:
        try:
            refs.append(ElementUsedRef.model_validate(item))
        except ValueError:
            continue
    return refs or None


def _attached_posts(raw) -> Optional[list[AttachedPostRef]]:
    refs = []
    for item in raw if isinstance(raw, list) else []:
        try:
            refs.append(AttachedPostRef.model_validate({**item, "board_post_id": item.get("board_id")}))
        except (AttributeError, TypeError, ValueError):
            continue
    return refs or None


def _user_message(evt, content: str, ts: datetime) -> ChatMessage:
    """A user bubble: its shown text, its photos (ids; ``detail`` resolves them), turn id
    and, for an image turn, its image request (``detail`` adds its input photos)."""
    meta = photo_registry.turn_meta(_event_delta(evt))
    client_turn_id = meta.get("client_turn_id")
    generation_id = meta.get(IMAGE_GENERATION_META_KEY)
    message = ChatMessage(
        type=MessageType.user, content=_shown_text(evt, content), timestamp=ts,
        client_turn_id=client_turn_id if isinstance(client_turn_id, str) else None,
        image_request=ImageRequestView(generation_id=generation_id) if isinstance(generation_id, str) else None,
    )
    capture = _event_delta(evt).get(SHOWN_CAPTURE_KEY)
    if isinstance(capture, dict):
        message.capture = _shown_capture(capture)
    message.elements_used = _element_refs(meta.get(ELEMENT_META_KEY))
    message.attached_posts = _attached_posts(meta.get("posts"))
    message._photo_ids = photo_registry.meta_shown_ids(meta) or None
    message._document_ids = doc_registry.meta_ids(meta) or None
    turn_id = meta.get(TURN_ID_META_KEY)
    message._turn_id = turn_id if isinstance(turn_id, str) else None
    return message


def parse_post(response: str | None) -> GeneratedSessionPostResponse | None:
    if not response:
        return None
    try:
        data = json.loads(response)
    except (json.JSONDecodeError, TypeError):
        return None
    # json.loads can yield a non-dict (e.g. the literal "null", a number, a
    # string, or a list). Only an object carries a post — anything else is a
    # plain agent text message, not a post. Guarding here avoids a 500 that
    # would wedge the whole session GET in an infinite reload loop.
    if not isinstance(data, dict):
        return None
    return GeneratedSessionPostResponse(post=data.get("post", ""))


#: ``Event.custom_metadata`` key of an event rewritten in place (``connectors/youtube_chats``, the only
#: writer): a new value with each rewrite, read with the event, so every process's cache sees it.
EVENT_REVISION_KEY = "content_revision"

# In-memory cache for parsed messages. ADK only appends events and a rewritten
# one carries its revision, so we can cache (session_id, event_count) → parsed
# messages and only parse new events on subsequent calls. Keyed by session_id.
#: ``(events parsed, their messages, latest post, id of the last event parsed, their revisions)``.
_messages_cache: dict[str, tuple] = {}

# Maximum cache entries to prevent unbounded memory growth
_MESSAGES_CACHE_MAX = 500


def invalidate_messages_cache(session_id: str) -> None:
    """Remove cached messages for a session (call on session delete)."""
    _messages_cache.pop(session_id, None)


def _parse_events_to_messages(events: list) -> tuple[list[ChatMessage], GeneratedSessionPostResponse | None]:
    """Parse a list of ADK events into ChatMessage objects.

    This is the core parsing logic, separated from caching.
    """
    messages: list[ChatMessage] = []
    latest_post: GeneratedSessionPostResponse | None = None

    # Graph-engine internal node authors (routers, planners, writer JSON) render
    # as progress chips, never as chat bubbles. Classic sessions only persist
    # "user"/"root_agent" events, so this never matches there.
    from app.agents.graph.progress import parse_progress_marker
    from app.agents.shared.event_authors import ASSISTANT_AGENT_NAME, is_internal_graph_author

    # Each message keeps its event's invocation (private): a turn's user message and its
    # replies share it, so what the turn logged binds to its own reply (``skills_used``).
    marked, invocation = 0, None
    for evt in events:
        for m in messages[marked:]:
            m._invocation_id = invocation
        marked, invocation = len(messages), getattr(evt, "invocation_id", None) or None
        ts = datetime.fromtimestamp(evt.timestamp, tz=timezone.utc) if evt.timestamp else datetime.now(timezone.utc)
        meta = photo_registry.turn_meta(_event_delta(evt)) if evt.author == "user" else {}
        if evt.author == "user" and (photo_registry.meta_photo_ids(meta) or doc_registry.meta_ids(meta)):
            # A turn with photos or documents is a bubble even with no words.
            parts = (evt.content.parts if evt.content else None) or []
            words = [p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False)]
            messages.append(_user_message(evt, "\n".join(words), ts))
            continue
        if not evt.content or not evt.content.parts:
            continue
        internal = is_internal_graph_author(evt.author)

        # Extract thought parts (model reasoning)
        thought_parts = [
            p.text for p in evt.content.parts
            if hasattr(p, "text") and p.text and getattr(p, "thought", False)
        ]
        if thought_parts and not internal:
            messages.append(ChatMessage(
                type=MessageType.thought,
                content="\n".join(thought_parts),
                timestamp=ts,
            ))

        # Extract function call parts
        has_call = False
        for p in evt.content.parts:
            if hasattr(p, "function_call") and p.function_call:
                has_call = True
                chip = ChatMessage(
                    type=MessageType.tool_call,
                    content=p.function_call.name,
                    timestamp=ts,
                    tool_name=p.function_call.name,
                )
                # Private, never serialized: how `_mark_failed_tool_calls` finds
                # THIS call's response ("" when the event carried no id).
                chip._call_id = getattr(p.function_call, "id", None) or ""
                messages.append(chip)

        # Legacy Ban Assistant chats stay readable (the product left
        # Postory). Its prompt forbade text beside a tool call, yet the
        # model writes a preamble there ("I'll check that against the EU
        # route...") that renders above the call's card. Its answer is the
        # text event after the tool response, so a call event's text is
        # dropped here; other agents' call events keep theirs.
        if has_call and evt.author == ASSISTANT_AGENT_NAME:
            continue

        # Extract regular text parts (non-thought)
        text_parts = [
            p.text for p in evt.content.parts
            if hasattr(p, "text") and p.text and not getattr(p, "thought", False)
        ]
        if not text_parts:
            continue
        content = "\n".join(text_parts)

        # Progress markers from graph function nodes ([progress:web_search])
        # render as the named tool's chip, never as a chat bubble.
        progress_name = parse_progress_marker(content)
        if progress_name:
            messages.append(ChatMessage(
                type=MessageType.tool_call,
                content=progress_name,
                timestamp=ts,
                tool_name=progress_name,
            ))
            continue

        if internal:
            # Internal node produced output — show it as activity, not chat.
            messages.append(ChatMessage(
                type=MessageType.tool_call,
                content=evt.author,
                timestamp=ts,
                tool_name=evt.author,
            ))
            continue

        if evt.author == "user":
            messages.append(_user_message(evt, content, ts))
        else:
            # Agent message - try to parse as post JSON
            post = parse_post(content)
            if post:
                messages.append(ChatMessage(type=MessageType.post, content=content, timestamp=ts, generated_post=post))
                latest_post = post
            else:
                # Natural text response from agent
                messages.append(ChatMessage(type=MessageType.agent, content=content, timestamp=ts))
            # A rescue's closing line names the turn it answers (REPLY_META_KEY).
            messages[-1]._turn_id = _reply_turn_id(evt)

    for m in messages[marked:]:
        m._invocation_id = invocation
    return messages, latest_post


def _mark_failed_tool_calls(events: list, messages: list[ChatMessage]) -> None:
    """Flag the tool chip whose call came back as a refusal, and give one that brought outside content in
    its ``source_call_id`` (``tool_sources.is_source``).

    A chip is otherwise labelled from the call alone, so a ``save_appeal_draft``
    refused ``letters_exhausted`` read "Saved the appeal draft". A response
    ``{"success": false}`` or one carrying ``error`` marks the chip of THAT call
    ``tool_failed``, with the response's ``error`` code as ``tool_error``; the
    front picks a failure label for it — or none, for a code it treats as silent.

    Every response — success too — is paired with its call, so a refused
    ``save_appeal_draft`` followed by a successful retry marks the first chip,
    not the latest one of that name. Pairing is by the ADK function-call id;
    a response without a matching id takes the OLDEST unanswered call chip of
    the same name (calls and responses arrive in order). ``_answered`` lives on
    the cached chip objects, so a response landing in a later poll pairs
    against what earlier polls already consumed.
    """
    calls = [
        m for m in messages
        if m.type == MessageType.tool_call and m._call_id is not None
    ]
    by_id = {m._call_id: m for m in calls if m._call_id}
    for evt in events:
        parts = getattr(getattr(evt, "content", None), "parts", None) or []
        for part in parts:
            fr = getattr(part, "function_response", None)
            if not fr:
                continue
            chip = by_id.get(getattr(fr, "id", None) or "")
            if chip is None:
                chip = next(
                    (m for m in calls if not m._answered and m.tool_name == fr.name),
                    None,
                )
            if chip is None:
                continue
            chip._answered = True
            response = getattr(fr, "response", None)
            if not isinstance(response, dict):
                continue
            call_id = chip._call_id or getattr(fr, "id", None) or ""
            if call_id and tool_sources.is_source(chip.tool_name or "", response):
                chip.source_call_id = call_id
                if tool_sources.is_connector(chip.tool_name or "") and response.get("card"):
                    chip.has_widget = True
            if response.get("success") is False or response.get("error"):
                chip.tool_failed = True
                error = response.get("error")
                if isinstance(error, str) and error:
                    chip.tool_error = error[:64]


def events_to_messages(events: list, session_id: str | None = None) -> tuple[list[ChatMessage], GeneratedSessionPostResponse | None]:
    """Convert ADK session events to ChatMessage list with caching.

    When session_id is provided, caches parsed messages and only parses
    new events on subsequent calls. Events are read in timestamp order, so an event
    written with an earlier time (a rescue restoring the user's message dated when it
    was sent) lands inside the parsed prefix: the cache is kept only while the event it
    parsed last is still in its place and none was rewritten (``EVENT_REVISION_KEY``), else
    everything is parsed again.
    """
    if session_id is None:
        parsed, latest = _parse_events_to_messages(events)
        _mark_failed_tool_calls(events, parsed)
        return parsed, latest

    event_count = len(events)
    cached = _messages_cache.get(session_id)

    if cached is not None and not _prefix_unchanged(cached, events):
        cached = None
    if cached is not None:
        cached_count, cached_messages, cached_latest = cached[:3]
        if cached_count == event_count:
            # Nothing changed
            return list(cached_messages), cached_latest
        if cached_count < event_count:
            # Parse only new events
            new_messages, new_latest = _parse_events_to_messages(events[cached_count:])
            all_messages = cached_messages + new_messages
            # Over the WHOLE list: a response can land in a later poll than its call.
            _mark_failed_tool_calls(events[cached_count:], all_messages)
            latest = new_latest if new_latest else cached_latest
            # Update cache
            _messages_cache[session_id] = (event_count, all_messages, latest, _last_id(events), _revisions(events))
            return list(all_messages), latest

    # Full parse (first time or cache invalidated)
    all_messages, latest = _parse_events_to_messages(events)
    _mark_failed_tool_calls(events, all_messages)

    # Evict oldest if cache is too large
    if len(_messages_cache) >= _MESSAGES_CACHE_MAX:
        # Remove first entry (oldest insertion)
        oldest_key = next(iter(_messages_cache))
        del _messages_cache[oldest_key]

    _messages_cache[session_id] = (event_count, all_messages, latest, _last_id(events), _revisions(events))
    return list(all_messages), latest


def _last_id(events: list) -> str | None:
    return getattr(events[-1], "id", None) if events else None


def _revisions(events: list) -> tuple:
    """The rewritten events' places and revisions."""
    metas = ((i, getattr(event, "custom_metadata", None)) for i, event in enumerate(events))
    return tuple((i, meta[EVENT_REVISION_KEY]) for i, meta in metas if meta and EVENT_REVISION_KEY in meta)


def _prefix_unchanged(cached: tuple, events: list) -> bool:
    """The events the cache parsed are still the first ones, none rewritten since: the one
    it parsed last sits where it did (an event inserted before it shifts it). Events with no
    id (a hand-built list) keep the count alone."""
    count = cached[0]
    if len(cached) > 4 and cached[4] != _revisions(events[:count]):
        return False
    if count == 0 or len(cached) < 4 or cached[3] is None:
        return True
    if count > len(events):
        return False
    return getattr(events[count - 1], "id", None) == cached[3]
