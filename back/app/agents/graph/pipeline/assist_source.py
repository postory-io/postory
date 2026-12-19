"""The Post assistant reads the link in the message before it answers.

The consultant has no tool that reads a link, and the link node runs only after a
hand-off: a Post assistant turn holding a link ("what does this video say? <link>")
was answered about a video no one had read, while the prefetch the posts entry
started for that very link was cancelled. ``assist_source_node`` runs on the
ASSIST arm before the consultant: the message's link is read the way the link node
reads it (``context.read_turn_link``: the prefetch adopted, the same bound, the same
state keys), so ``chat_source_facts`` holds it and a hand-off on the same turn reuses
it — one fetch, one charge. A read that failed reaches the consultant as a fact
(``turn_link_facts``). With no link in the message, an earlier chat's source is brought
up to date as ``consult_source`` does.
"""

import logging
from typing import Any

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline import context as link_context
from app.agents.graph.pipeline.chat_source import needs_reread, reread_chat_source
from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY
from app.agents.graph.pipeline.own_post_link import facts as own_post_facts, turn_own_post_link
from app.agents.graph.pipeline.source_request import turn_url
from app.agents.graph.progress import progress_event
from app.agents.shared.browser_capture import store_selection
from app.agents.shared.constants import TURN_INTENT_KEY
from app.services.turn_credits import CREDIT_LIMIT, KEEP_BUY_LINK_NOTE, over_budget

logger = logging.getLogger(__name__)

# The user-facing ground of a failed read, by ``read_turn_link``'s reason code.
_FAILURE_KINDS = {
    "timeout": "the page did not open within the time limit",
    "extract_failed": "the reader could not get its text",
    "no_readable_text": "it opened, but held no readable text",
    "video_unavailable": "the video may be private, unlisted, live, age- or region-limited, or removed",
    "video_no_notes": "nothing could be read from the video",
    "video_timeout": "reading the video took longer than the time limit",
    "video_route_down": "reading YouTube videos is down at the moment, whatever the video",
    "video_too_long": "the video is longer than Postory reads (60 minutes)",
    "credit_limit": "the user does not have the credits it costs, so it was not opened",
    "youtube_not_a_video": "it is YouTube, but not a single video's link (a channel, playlist, search or short "
                           "link), so it was not opened",
    "reddit_closed": "Reddit no longer lets apps open its posts, so it was not opened",
    "facebook_closed": "Facebook does not let apps open its posts or pages, so it was not opened",
    "unfinished": "the link is unfinished (a placeholder or no video id in it), so it was not opened",
}


def turn_link(state: Any) -> str:
    """The link of the user's own message this turn ('' on a button turn or none)."""
    if state.get(TURN_INTENT_KEY):
        return ""
    return turn_url(state, state.get("_turn_message", "") or "") or ""


async def assist_source_node(ctx: Context, node_input: Any):
    """Before the consultant: read the message's link, or update an old chat's source.

    Passes its input through to the consultant.
    """
    state = ctx.state
    url = turn_link(state)
    if not state.get(TURN_INTENT_KEY) and store_selection(state, state.get("_turn_message", "") or ""):
        pass  # a selection shared from Chrome: its text is the chat's source, its page not opened
    elif url and turn_own_post_link(state, url):
        pass  # the user's own post: looked at through their channel's data, not read as a page
    elif url:
        if link_context.link_read_pending(state, url):
            yield progress_event("extract_link_content")
        error = await link_context.read_turn_link(ctx, url)
        logger.info(
            f"[GRAPH] assist_source: {url} {'not read: ' + error[:120] if error else 'read'}"
        )
    elif needs_reread(state):
        yield progress_event("extract_link_content")
        await reread_chat_source(state)
    yield Event(output=node_input)


def turn_link_facts(state: Any) -> str:
    """What became of this message's link, for the Post assistant: from state, never model text.

    '' when the message holds no link. Ends with a blank line when not empty.
    """
    url = turn_link(state)
    if not url:
        return ""
    own = turn_own_post_link(state, url)
    if own:
        return own_post_facts(own)
    failed = state.get(LINK_READ_FAILED_KEY) or {}
    if failed.get("url") == url:
        kind = _FAILURE_KINDS.get(failed.get("reason") or "", "the reader could not get its text")
        return (
            "## The link in this message\n"
            f"- Link: {url}\n"
            f"- Postory tried to read it this turn and FAILED: {kind}.\n"
            f"- The reader's message: {failed.get('error') or '(none)'}\n"
            "Tell the user plainly that reading this link failed and why, in their language, and "
            "what they can do (another link, or paste the text). Never guess what it holds, and "
            "never say you have no way to read links."
            + (f" {KEEP_BUY_LINK_NOTE}" if failed.get("reason") == CREDIT_LIMIT and not over_budget() else "") + "\n\n"
        )
    if state.get("_parsed_url") == url and state.get("_parsed_content"):
        return (
            "## The link in this message\n"
            f"- Link: {url}\n"
            "- Postory read it for this message: its text is the chat's source below. Answer "
            "from that text.\n\n"
        )
    return ""
