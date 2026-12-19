"""Keep an unfinished link request available to a later Studio retry.

The transcript is the source of truth for old chats. Only real user events and
structured node outputs are read; button labels and assistant prose decide nothing.
"""

from typing import Any

from app.agents.shared.browser_capture import turn_capture
from app.agents.shared.constants import RECREATE_INTENT, TURN_INTENT_KEY
from app.agents.tools.link_tools.shared import extract_url

SOURCE_REQUEST_KEY = "_studio_source_request"
SOURCE_RETRY_KEY = "_turn_source_retry"


def find_url(message: str) -> str:
    """First URL in the message, or '': http(s)://, or typed without a scheme and
    normalised to https:// (``extract_url``).

    Balanced parentheses stay in it (``/wiki/Bun_(software)``); a ')' closing
    the prose around it and trailing punctuation do not, a trailing "..." too: it is
    prose ("example.com/a... please"). A Unicode "…" stays, for ``unfinished_link``.
    """
    return (extract_url(message or "") or "").rstrip(".,;:!?")


def turn_url(state: Any, message: str) -> str:
    """The link a user message is read from: ``find_url``, but for a message carrying a
    capture shared from Chrome (``browser_capture``) its page's own URL, and none for a
    selection (its text is the source). Never scraped from the quoted capture."""
    capture = turn_capture(state, message)
    if capture is not None:
        return (capture.get("url") or "") if capture.get("kind") == "page" else ""
    return find_url(message)


def _real_message(event: Any) -> str:
    if (
        event.author != "user" or getattr(event, "isolation_scope", None)
        or not getattr(event, "invocation_id", None)
    ):
        return ""
    content = getattr(event, "content", None)
    return "\n".join(
        part.text for part in (getattr(content, "parts", None) or [])
        if getattr(part, "text", None) and not getattr(part, "thought", False)
    ).strip()


def start_source_request(ctx: Any) -> None:
    """Backfill once, before classification (Stop can happen during the router)."""
    state = ctx.state
    state[SOURCE_RETRY_KEY] = False
    current = state.get("_turn_message", "")
    current_url = turn_url(state, current)
    if current_url and not state.get(TURN_INTENT_KEY):
        # Persist a later pasted source before the classifier too. Otherwise a
        # Stop there would leave a retry pointing at the preceding video's request.
        state[SOURCE_REQUEST_KEY] = {"message": current, "url": current_url, "status": "pending"}
        return
    if state.get(SOURCE_REQUEST_KEY) is not None:
        return
    events = ctx.session.events or []
    first = next((event for event in events if _real_message(event)), None)
    message = _real_message(first) if first is not None else state.get("_turn_message", "")
    url = turn_url(state, message)
    if not url:
        return
    status = "pending"
    # A legacy success counts only when its structured planner chose FROM_LINK
    # and that invocation actually created a post. A board alone proves nothing.
    source_turns: set[str] = set()
    button = None
    turn_message = message
    for event in events:
        delta = getattr(getattr(event, "actions", None), "state_delta", None) or {}
        if TURN_INTENT_KEY in delta:
            button = delta[TURN_INTENT_KEY]
        real = _real_message(event)
        if real:
            turn_message = real
        output = getattr(event, "output", None)
        invocation = getattr(event, "invocation_id", None)
        if invocation == getattr(ctx, "invocation_id", None):
            continue
        if delta.get("_turn_intent") == "CREATE" and turn_message != message and button != RECREATE_INTENT:
            status = "superseded"
        if isinstance(output, dict) and output.get("sub_mode") == "FROM_LINK":
            source_turns.add(invocation)
        if (
            invocation in source_turns and isinstance(output, dict)
            and output.get("created", 0) > 0 and state.get("_parsed_url") == url
            and state.get("_parsed_content")
        ):
            status = "done"
    state[SOURCE_REQUEST_KEY] = {"message": message, "url": url, "status": status}


def pending_source_request(state: Any) -> dict:
    request = state.get(SOURCE_REQUEST_KEY)
    return request if isinstance(request, dict) and request.get("status") == "pending" else {}


def source_request_block(state: Any) -> str:
    request = pending_source_request(state)
    if not request:
        return ""
    ready = state.get("_parsed_url") == request["url"] and bool(state.get("_parsed_content"))
    return (
        "=== UNFINISHED SOURCE REQUEST (no grounded post has completed this request):\n"
        f"{request['message']}\n"
        f"Source content available: {bool(ready)}. A retry must finish this request, "
        "not choose a topic from the account profile or an unrelated board post.\n===\n\n"
    )


def prepare_create_request(state: Any, resume: bool) -> None:
    """A click or the router's structured retry decision restores the whole request."""
    pending = pending_source_request(state)
    message = state.get("_turn_message", "")
    if pending and (state.get(TURN_INTENT_KEY) == RECREATE_INTENT or resume):
        state[SOURCE_RETRY_KEY] = True
        state["_turn_message"] = pending["message"]
        return
    if state.get(TURN_INTENT_KEY) == RECREATE_INTENT:
        return
    if pending and message == pending["message"]:
        return
    url = turn_url(state, message)
    if url:
        state[SOURCE_REQUEST_KEY] = {"message": message, "url": url, "status": "pending"}
    elif pending:
        state[SOURCE_REQUEST_KEY] = {**pending, "status": "superseded"}


def complete_source_request(state: Any, sub_mode: str, created: int) -> None:
    request = pending_source_request(state)
    if (
        request and created and sub_mode == "FROM_LINK"
        and state.get("_parsed_fresh") and state.get("_parsed_url") == request["url"]
        and state.get("_parsed_content")
    ):
        state[SOURCE_REQUEST_KEY] = {**request, "status": "done"}
