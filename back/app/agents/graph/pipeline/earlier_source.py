"""The link of an earlier user message as this turn's source.

"What do you think of <link>?" then "write posts from it": the second message holds
no URL, so the link step wrote from the topic, not the page. The intent router reads
the command and sets ``RouteDecision.source_in_earlier_message``; code then takes the
URL of the last pasted link request (``SOURCE_REQUEST_KEY``, kept from the real user
message by ``source_request.start_source_request``). No code reads the words.
"""

from typing import Any

from app.agents.graph.pipeline.source_request import SOURCE_REQUEST_KEY, find_url, turn_url

# This turn's source URL from an earlier user message; "" when the turn has none.
EARLIER_SOURCE_URL_KEY = "_turn_earlier_source_url"


def earlier_source_url(state: Any, router_says_earlier: bool) -> str:
    """The earlier pasted link this turn writes from, or ''.

    Only when the router read the command as pointing at an earlier link and the
    command carries no link of its own (a link in the message always wins).
    """
    if not router_says_earlier or turn_url(state, state.get("_turn_message", "")):
        return ""
    request = state.get(SOURCE_REQUEST_KEY)
    if not isinstance(request, dict):
        return ""
    return find_url(request.get("url") or "")


def earlier_source_extracted(state: Any) -> bool:
    """This turn's earlier-message link was extracted and is the fresh source."""
    url = state.get(EARLIER_SOURCE_URL_KEY) or ""
    return bool(
        url and state.get("_parsed_fresh") and state.get("_parsed_url") == url
        and state.get("_parsed_content")
    )
