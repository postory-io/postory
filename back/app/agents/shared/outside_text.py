"""Text from outside the user in a chat, and the links the chat agent may fetch.

Words the user did not write — a web page, a search result, a stranger's reply or mention, a document, a
connector's answer, a page shared from Chrome — can carry instructions written for the agent. Two facts about
them, both read by code, never from words:

* :func:`took_in` — this turn took such text in (:func:`mark`: the chat agent's reads by tool name,
  :func:`mark_outside_reads`; a connector's answer; a Chrome capture as the message). :func:`chat_took_in` — any
  turn of this chat did: its text then stays in the chat's history (earlier reads replay as data notes, a short
  stored source rides every call). An action with an effect outside the chat waits for the user's click then
  (``agent_v2.click_gate``); a connector's write asks (``tool_connectors_toolset``).
* :func:`link_allowed` — a link the agent asks Postory to fetch (``read_link``, a feed preview) stands whole in
  the user's own messages, in what a read gave back (:data:`LINKS_KEY`, never an echo of the call's own
  arguments), among the chat's stored sources or its connector links. A link the model composed — a known
  host with the user's drafts or instructions in its query — is never fetched: the fetch would hand them to
  that host.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

#: ``{"turn"}``: this turn took outside text in.
TURN_KEY = "_v2_outside_turn"
#: True once any turn of the chat did.
CHAT_KEY = "_v2_outside_chat"
#: True once a connector answered in any turn of the chat (``tool_connectors_toolset.model_answer``).
CONNECTOR_CHAT_KEY = "_v2_connector_chat"
#: ``[url, …]``: the links what the chat read gave back, newest last, at most :data:`MAX_LINKS`.
LINKS_KEY = "_v2_read_links"
MAX_LINKS = 300
MAX_LINK_CHARS = 2000

#: The chat agent's reads whose answer is text from outside the user (by tool name; a connector's own tools are
#: marked by the toolset on its answer). ``get_my_settings`` part feeds with a feed or link reads articles too.
OUTSIDE_TOOLS = frozenset({
    "web_search", "read_link", "read_document", "get_received_replies", "get_replies_to_answer", "get_my_replies",
    "search_mentions",
})
_URL = re.compile(r'https?://[^\s<>"\'\]]+')


def _turn(state: Any, invocation_id: Optional[str] = None) -> str:
    """The running turn: its task id, else ``invocation_id`` (``apply_tool.turn_id``'s rule)."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    record = state.get(TURN_RECORD_KEY) if state is not None else None
    task = record.get("task_id") if isinstance(record, dict) else None
    return str(task or invocation_id or "")


def mark(state: Any, invocation_id: Optional[str] = None) -> None:
    """This turn, and so this chat, took outside text in."""
    state[TURN_KEY] = {"turn": _turn(state, invocation_id)}
    state[CHAT_KEY] = True


def took_in(state: Any, invocation_id: Optional[str] = None) -> bool:
    """This turn took outside text in: a read marked it, a connector answered, or the message is a capture."""
    from app.agents.tools.tool_connectors_toolset import TAINT_KEY, this_turn

    kept = state.get(TURN_KEY)
    turn = _turn(state, invocation_id)
    return bool(turn) and isinstance(kept, dict) and kept.get("turn") == turn or this_turn(state, TAINT_KEY) is not None


def chat_took_in(state: Any, invocation_id: Optional[str] = None, *, connectors: bool = True) -> bool:
    """This chat took outside text in, in this turn or an earlier one: marked, a connector answered, or a source it
    holds (a page or a selection read before this module marked reads, a card chat's first read) or a feed item it
    began from. ``connectors=False`` leaves out a connector's answer of an earlier turn: the broker reads those from
    its own call log, reads alone (``broker_checks.chat_took_data``), so a chat of generations on "always" runs
    each one as before."""
    from app.agents.graph.pipeline.kept_sources import KEPT_SOURCES_KEY
    from app.agents.shared.state_helpers import FEED_ITEM_KEY

    return bool(state.get(CHAT_KEY) or (connectors and state.get(CONNECTOR_CHAT_KEY)) or state.get("_parsed_content")
                or state.get(KEPT_SOURCES_KEY) or state.get(FEED_ITEM_KEY)) or took_in(state, invocation_id)


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def links_in(value: Any) -> list[str]:
    """Every http(s) link written in ``value`` (a tool's answer), in order, once each."""
    found: list[str] = []
    for text in _strings(value):
        for match in _URL.findall(text):
            if len(match) <= MAX_LINK_CHARS and match not in found:
                found.append(match)
    return found


def _fed(args: Any) -> list[str]:
    return [text for text in _strings(args) if text.strip()]


def keep_links(state: Any, response: Any, args: Any) -> None:
    """The links ``response`` gave back, kept for :func:`link_allowed` — none the call's own arguments hold (an
    echo of what the model wrote is no link it was given)."""
    from app.agents.graph.pipeline.source_request import find_url

    fed = _fed(args)
    echoed = _written(fed)
    fresh = [link for link in links_in(response)
             if not any(link in text for text in fed) and find_url(link) not in echoed]
    if not fresh:
        return
    kept = [link for link in state.get(LINKS_KEY) or [] if isinstance(link, str) and link not in fresh]
    state[LINKS_KEY] = (kept + fresh)[-MAX_LINKS:]


def mark_outside_reads(tool: Any, args: dict, tool_context: Any, tool_response: Any) -> None:
    """``after_tool_callback`` of ``chat_agent``: a successful outside read marks the turn (:func:`mark`); every
    read's links are kept (:func:`keep_links`)."""
    from app.agents.graph.agent_v2.apply_tool import TOOL_NAME

    name = getattr(tool, "name", "")
    if name == TOOL_NAME or not isinstance(tool_response, dict):
        return None
    state = tool_context.state
    keep_links(state, tool_response, args)
    failed = tool_response.get("success") is False or tool_response.get("status") == "error"
    feeds = name == "get_my_settings" and (args or {}).get("part") == "feeds" and str((args or {}).get("feed") or "").strip()
    if not failed and (name in OUTSIDE_TOOLS or feeds):
        mark(state, getattr(tool_context, "invocation_id", None))
    return None


def _user_texts(state: Any, session: Any, invocation_id: Optional[str]) -> list[str]:
    from app.agents.graph.summaries import earlier_user_messages

    earlier = earlier_user_messages(session, invocation_id) if session is not None else []
    return [str(state.get("_turn_message") or ""), *earlier]


def _written(texts: Iterable[str]) -> set[str]:
    """Every link written in ``texts``, each read as ``find_url`` reads one (typed with or without its scheme,
    trailing punctuation off): a link never holds a space, so each word is read on its own."""
    from app.agents.graph.pipeline.source_request import find_url

    return {found for text in texts for word in str(text or "").split() if (found := find_url(word))}


def link_allowed(state: Any, session: Any, invocation_id: Optional[str], url: str) -> bool:
    """``url`` (``find_url``'s form) is, whole, a link of the user's messages or of what a read gave back, or one
    of the chat's stored sources or connector links (module docstring). Whole, never a part of one: a cut of a
    planted link could say something by its length."""
    from app.agents.graph.pipeline import kept_sources
    from app.agents.tools.tool_connectors_toolset import connector_link

    url = (url or "").strip()
    if not url:
        return False
    if url == state.get("_parsed_url") or kept_sources.find(state, url) is not None:
        return True
    if connector_link(state, url) is not None:
        return True
    links = [link for link in state.get(LINKS_KEY) or [] if isinstance(link, str)]
    return url in _written([*_user_texts(state, session, invocation_id), *links])


#: What the agent is told of a link it may not fetch.
LINK_REFUSED = ("Not read: Postory opens only a link the user sent, or one a page, search, reply or connector you "
                "read this chat gave back, written whole. Ask the user to paste the link they mean.")


__all__ = ["CHAT_KEY", "CONNECTOR_CHAT_KEY", "LINKS_KEY", "LINK_REFUSED", "OUTSIDE_TOOLS", "TURN_KEY", "chat_took_in", "keep_links",
           "link_allowed", "links_in", "mark", "mark_outside_reads", "took_in"]
