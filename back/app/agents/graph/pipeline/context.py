"""Creation-pipeline context node: deterministic URL detection + link extraction.

Also assembles the planner's input text, since it's the last deterministic stop
before the planner LLM.
"""

import asyncio
import logging
import time
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.graph.pipeline.edit_first import create_planner_line
from app.agents.graph.pipeline.chat_source import keep_stored_text, needs_reread, reread_chat_source
from app.agents.graph.pipeline import kept_sources, priced_links, saved_post_link
from app.agents.graph.pipeline.last_created import last_created_block
from app.agents.graph.pipeline import post_media
from app.agents.graph.pipeline.photo_notes import photos_planner_block
from app.agents.graph.pipeline.post_media import post_media_block
from app.agents.graph.pipeline.regeneration import batch_block
from app.agents.graph.pipeline.link_prefetch import (
    LINK_READ_FAILED_KEY, LinkPrefetch, record_link_timing, take_link_prefetch,
)
from app.agents.graph.pipeline.source_request import SOURCE_RETRY_KEY, find_url, turn_url  # noqa: F401 (find_url: re-exported)
from app.agents.shared.constants import VIDEO_READ_KEY
from app.agents.shared.browser_capture import SELECTION_SOURCE_TYPE, store_selection
from app.agents.graph.pipeline.usage_state import add_external_api, marker_for_source_type
from app.agents.graph.progress import progress_event
from app.agents.graph.summaries import (
    PLANNER_USER_TEXT_CHARS,
    build_config_summary,
    build_conversation_tail,
    build_posts_summary,
)
from app.agents.graph.pipeline.earlier_source import EARLIER_SOURCE_URL_KEY
from app.agents.shared.creator_profile import build_creator_profile
from app.agents.shared.state_helpers import allows_research, feed_item_source, format_local_datetime_for_agent, next_dates_line
from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY
from app.agents.slug_compat import picked_model_slug
from app.agents.shared.turn_skills import planner_skills_block
from app.agents.graph.pipeline.image_language import prompt_language_line
from app.agents.graph.pipeline.plan_language import account_language_line
from app.agents.tools.handoff import HANDOFF_BRIEF_KEY
from app.agents.tools.link_tools.extract import (  # noqa: F401 — priced_links reads the extractor here
    PARSED_META_KEY, SOURCE_READER_VERSION, YOUTUBE_SOURCE_TYPE, extract_link_content_impl, parsed_source_current,
)
from app.agents.tools.link_tools.shared import UNFINISHED_LINK_ERROR, unfinished_link
from app.agents.tools.link_tools.twitter import extract_twitter_ids
from app.agents.tools.link_tools.youtube import (
    NO_NOTES as YOUTUBE_NO_NOTES, TIMEOUT as YOUTUBE_TIMEOUT, YOUTUBE_ERRORS,
)
from app.services.turn_credits import CREDIT_LIMIT
from app.utils.youtube_url import youtube_video_id

logger = logging.getLogger(__name__)

# Below this, the extractor "succeeded" but there is nothing to write from —
# a login wall, an image-only page. One sentence of
# boilerplate is not source material.
MIN_LINK_CONTENT_CHARS = 120
MIN_TWEET_BODY_CHARS = 20

# Hard bound on one link extraction: the page read (Exa gives up at 25 s, its
# plain-HTTP fallback at 12 s, page_reader) plus the summariser. Past it the turn
# fails like any failed extraction instead of spinning "processing" (a hung read
# kept a Studio turn going 4+ min). No browser to close: a cancel ends it.
LINK_EXTRACT_TIMEOUT_S = 40.0
# A YouTube video's bound, above its reader's own deadlines (``youtube.COUNT_DEADLINE_S``,
# ``TITLE_WAIT_S`` and ``DEADLINE_S``: 8 + 2 + 45 s), so the reader's sentence answers first.
YOUTUBE_EXTRACT_TIMEOUT_S = 58.0
LINK_TIMEOUT_ERROR = (
    "The page took too long to open. Paste the text you want me to work from "
    "and I'll take it from there."
)


def link_timeout_s(url: str) -> float:
    """The bound of one extraction of ``url``; a page's summary on a local subscription gets its
    slower call's room (``local_ai.call_timeout``; off it, unchanged)."""
    if youtube_video_id(url):
        return YOUTUBE_EXTRACT_TIMEOUT_S
    from app.services.llm import local_ai

    return local_ai.call_timeout(LINK_EXTRACT_TIMEOUT_S) if local_ai.enabled() else LINK_EXTRACT_TIMEOUT_S


def _took_in(state) -> None:
    """The source in the slot is this turn's; a video's notes stay noted when another read takes the slot."""
    state["_parsed_fresh"] = True
    if (state.get(PARSED_META_KEY) or {}).get("source_type") == YOUTUBE_SOURCE_TYPE:
        state[VIDEO_READ_KEY] = True


def _clear_parsed(state) -> None:
    # ADK's State has no pop/del: None is "absent" to every reader
    # (each reads these keys through `or`).
    state["_parsed_content"] = None
    state["_parsed_url"] = None
    state[PARSED_META_KEY] = None
    state["_parsed_fresh"] = False


def readable_enough(source_type: Optional[str], content: str) -> bool:
    """Whether an extraction that "succeeded" holds text to write from (MIN_*_CHARS)."""
    if source_type == "twitter":
        return len(content.removeprefix("Tweet:").strip()) >= MIN_TWEET_BODY_CHARS
    return len(content) >= MIN_LINK_CONTENT_CHARS


def _store_text(state, url: str, text: str, source_type: str = "feed_item") -> None:
    """Words we hold as this turn's source: a feed item's own (``feed_item_source``), a saved post's
    (``saved_post_link``)."""
    state["_parsed_content"] = text
    state["_parsed_url"] = url
    state[PARSED_META_KEY] = {
        "v": SOURCE_READER_VERSION, "source_type": source_type,
        "original_length": len(text), "cleaned_length": len(text), "condensed": False,
    }
    state["_parsed_fresh"] = True


async def _extract_bounded(url: str, state, prefetched: Optional[LinkPrefetch] = None, *,
                           charge: bool = True) -> dict | None:
    """The extractor's result, or None when it did not finish inside the bound.

    ``prefetched``: the fetch the posts entry started beside the router; the bound
    counts from its start. Either read's source lands in a scratch and moves into ``state``
    on success, so two links read at once never mix. ``charge``: ``priced_links.read``.
    """
    waited_from = time.monotonic()
    if prefetched is not None:
        task, started, scratch = prefetched.task, prefetched.started, prefetched.scratch
    else:
        scratch = {}
        task = asyncio.create_task(priced_links.read(url, scratch, charge=charge))
        started = waited_from
    try:
        result = await _await_bounded(url, task, max(link_timeout_s(url) - (waited_from - started), 0))
    finally:
        record_link_timing(state, started, waited_from, prefetched)
    if result is not None and result.get("success"):
        state["_parsed_content"] = scratch.get("_parsed_content")
        state["_parsed_url"] = scratch.get("_parsed_url")
        state[PARSED_META_KEY] = scratch.get(PARSED_META_KEY)
    return result


async def _await_bounded(url: str, task: asyncio.Future, timeout: float) -> dict | None:
    """The extraction's result, or None past ``timeout`` (then it is cancelled: a page
    read holds only HTTP connections, which a cancel closes)."""
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout)
    except asyncio.CancelledError:
        # The turn itself was stopped: the extraction goes with it.
        task.cancel()
        raise
    if done:
        return task.result()
    task.cancel()
    return None


def _already_read(state, url: str) -> bool:
    # A selection shared from Chrome is stored under its page's URL, but it is not that page.
    return bool(
        state.get("_parsed_url") == url and state.get("_parsed_content") and parsed_source_current(state)
        and (state.get(PARSED_META_KEY) or {}).get("source_type") != SELECTION_SOURCE_TYPE
    )


def _old_video_text(state, url: str) -> Optional[str]:
    """What an earlier reader stored for this video: ``url``'s YouTube source, not read by the current
    reader. Else None. Any other old source is dropped when its re-read fails (an article's)."""
    if not youtube_video_id(url) or state.get("_parsed_url") != url or parsed_source_current(state):
        return None
    meta = state.get(PARSED_META_KEY) or {}
    if meta.get("source_type") == SELECTION_SOURCE_TYPE:  # the user's own selection on that page, not its transcript
        return None
    return state.get("_parsed_content") or None


def link_read_pending(state, url: str) -> bool:
    """``read_turn_link`` will fetch ``url`` (a progress chip is due): not read, nor failed, this turn."""
    failed = state.get(LINK_READ_FAILED_KEY) or {}
    return (kept_sources.find(state, url) is None and not _already_read(state, url)
            and failed.get("url") != url and not unfinished_link(url))


async def read_turn_link(ctx: Context, url: str) -> Optional[str]:
    """Read this turn's link into the chat's source keys, adopting its prefetch.

    One read per link per turn, for the create pipeline's link node and the Post
    assistant's source node alike: None when the source is in
    ``_parsed_content`` / ``_parsed_url`` / ``_parsed_meta`` (``_parsed_fresh`` set);
    else the user-facing error, kept for the turn (``LINK_READ_FAILED_KEY``, with its
    reason code) so a hand-off's link node fails with it instead of fetching again.
    """
    state = ctx.state
    failed = state.get(LINK_READ_FAILED_KEY) or {}
    if failed.get("url") == url:
        logger.info(f"[GRAPH] link_context: {url} already failed this turn ({failed.get('reason')})")
        return failed.get("error") or "Could not extract content from the link."
    if saved_post_link.is_ours(url):  # read each time: the post changes
        text, before = await saved_post_link.read(state, url), kept_sources.current_source(state)
        if text is None:
            state[LINK_READ_FAILED_KEY] = {"url": url, "reason": "no_such_post", "error": saved_post_link.NOT_FOUND}
            return saved_post_link.NOT_FOUND
        _store_text(state, url, text, saved_post_link.SOURCE_TYPE)
        kept_sources.remember(state, before)
        return None
    if _already_read(state, url) or kept_sources.restore(state, url):
        logger.info(f"[GRAPH] link_context: {url} already extracted, skipping")
        _took_in(state)
        return None
    if unfinished_link(url):
        # "youtube.com/watch?v=…": a placeholder, never fetched; the turn asks for the
        # whole link and is not charged.
        logger.info(f"[GRAPH] link_context: {url} is unfinished, not fetched")
        state[LINK_READ_FAILED_KEY] = {"url": url, "reason": "unfinished", "error": UNFINISHED_LINK_ERROR}
        return UNFINISHED_LINK_ERROR
    prefetched = take_link_prefetch(ctx, url)
    if prefetched is not None:
        logger.info(f"[GRAPH] link_context: adopting the prefetch of {url}")
    old_video_text, before = _old_video_text(state, url), kept_sources.current_source(state)
    result = await _extract_bounded(url, state, prefetched)
    if result is None:
        logger.warning(f"[GRAPH] link_context: extraction of {url} timed out after {link_timeout_s(url):.0f}s")
        _clear_parsed(state)
        reason, error = "timeout", LINK_TIMEOUT_ERROR
        if youtube_video_id(url):
            reason, error = YOUTUBE_TIMEOUT, YOUTUBE_ERRORS[YOUTUBE_TIMEOUT]
    elif not result.get("success"):
        if state.get("_parsed_url") == url and not parsed_source_current(state):
            _clear_parsed(state)
        error = result.get("error", "Could not extract content from the link.")
        if extract_twitter_ids(url) and result.get("reason") != CREDIT_LIMIT:
            error = f"{error} Paste the tweet text here and I can work from it."
        logger.warning(f"[GRAPH] link_context: extraction FAILED - {error}")
        # Never fall back to web search (classic rule) — relay the error.
        reason = result.get("reason") or "extract_failed"
    elif not readable_enough(result.get("source_type"), (state.get("_parsed_content") or "").strip()):
        # A "successful" extraction that produced nothing is worse than a
        # failed one: the pipeline stayed in FROM_LINK and the writer filled
        # the gap from its own priors, so the user got confident claims about
        # an article nobody read. Treat too-thin content as a failure.
        logger.warning(f"[GRAPH] link_context: {url} yielded no usable content")
        priced_links.release(result)
        _clear_parsed(state)
        reason, error = "no_readable_text", (
            f"I could open {url} but there was no readable text on it — the page is "
            "probably behind a login or rendered as an image. Paste the text you want "
            "me to work from and I'll take it from there."
        )
        if result.get("source_type") == YOUTUBE_SOURCE_TYPE:
            reason, error = YOUTUBE_NO_NOTES, YOUTUBE_ERRORS[YOUTUBE_NO_NOTES]
    else:
        # Enrichment metadata: mark which external source the link pulled from
        # (still ONE generation). Marker derived from the extractor's source_type.
        add_external_api(state, marker_for_source_type(result.get("source_type")))
        priced_links.settle(state, result)
        kept_sources.remember(state, before)  # the one this read replaces, in a chat from before the list
        kept_sources.remember(state)
        _took_in(state)
        logger.info(f"[GRAPH] link_context: extracted {result.get('cleaned_length')} chars from {url}")
        return None
    feed_text = feed_item_source(state, url)
    if feed_text is not None:
        # A feed item's article that cannot be read: its own title and summary
        # are the source, the link stays in the brief (the SSRF guard unchanged).
        logger.warning(f"[GRAPH] link_context: {url} unreadable ({reason}); writing from the feed item")
        _store_text(state, url, feed_text)
        return None
    if old_video_text is not None:
        # The text an earlier reader took from this very video serves the turn; no new read, no link charge.
        logger.warning(f"[GRAPH] link_context: {url} unreadable ({reason}); keeping the chat's stored text")
        state["_parsed_url"], state["_parsed_content"] = url, old_video_text
        keep_stored_text(state)
        state["_parsed_fresh"] = True
        return None
    state[LINK_READ_FAILED_KEY] = {"url": url, "reason": reason, "error": error}
    return error


def writer_model_line(state: Any) -> str:
    """The model writing this turn's posts, for the planner.

    "Recreate post 1 with Grok 4.7" names the picked writer, not a subject: the
    planner reads this line to tell the model choice from a post about a model.
    """
    models = state.get("models")
    name = models.get("name") if isinstance(models, dict) else None
    if not name:
        return ""
    whose = "picked by the user" if picked_model_slug(state) else "the chat's default"
    return f"Writer model: {name} ({whose}) — it writes this turn's posts.\n"


async def link_context_node(ctx: Context, node_input: Any):
    """Extract link content when the message has a URL, then hand off to the planner.

    Async generator: yields a progress chip before the (slow) extraction,
    then the routing event.

    Routes:
      PLAN — planner input text built (with or without parsed content)
      FAIL — link extraction failed; payload is the user-facing error
    """
    state = ctx.state
    # Stashed by domain_entry_node — session.events already contains crafted router
    # inputs (which embed post summaries and history, full of stray URLs).
    message = state.get("_turn_message", "")

    # The router read "write posts from it" as the link of an earlier message.
    earlier_url = state.get(EARLIER_SOURCE_URL_KEY) or ""
    url = turn_url(state, message) or earlier_url
    if store_selection(state, message):
        # A selection shared from Chrome is this turn's source as quoted; its page is not opened.
        logger.info("[GRAPH] link_context: the shared selection is the source")
    elif url:
        # A source an older reader stored is read again. The Post assistant's
        # source node may have read (or failed to read) it already this turn.
        if link_read_pending(state, url):
            yield progress_event("extract_link_content")
        error = await read_turn_link(ctx, url)
        if error:
            yield Event(route="FAIL", output={"link_error": error})
            return
    elif needs_reread(state):
        # A follow-up on a source an older reader stored ("two more from it").
        yield progress_event("extract_link_content")
        await reread_chat_source(state)

    parsed_content = state.get("_parsed_content") or ""
    parsed_url = state.get("_parsed_url") or ""
    if parsed_content and not state.get("_parsed_fresh"):
        # Carried over from an earlier turn. Real follow-ups ("two more from
        # that article") need it; an unrelated new topic must not silently
        # inherit it, which is what produced posts about a page the user had
        # stopped talking about three turns ago.
        link_status = (
            f"Content from {parsed_url} was extracted in an EARLIER turn, not this one. "
            "Use sub_mode=FROM_LINK ONLY if the user is clearly still talking about that "
            "source; otherwise ignore it completely."
        )
    elif parsed_content:
        # Availability only — deliberately NO preview of the content.
        #
        # The planner's output includes control fields: archive_first (the selected
        # post; every post only on the Recreate button, authorization.wipe_authorized),
        # count, web_search_query and history_request. Pasting attacker-controlled page
        # text into its input is a direct path from "user shared a link" to "the model
        # was told to act on it". The planner is already instructed not to copy
        # source content into `brief`, so it never needed the text — only the
        # fact that there is some. The writer still receives the full content
        # downstream, where it cannot reach a control field.
        link_status = (
            f"Extracted source content IS available (from {parsed_url}, "
            f"{len(parsed_content)} chars). The content itself is withheld here "
            f"and goes straight to the writer."
        )
    else:
        link_status = "No extracted link content."
    if earlier_url and parsed_content and state.get("_parsed_fresh"):
        link_status += (
            " The User message asks for posts from this link, which the user pasted in an "
            "earlier message: it is this turn's source (sub_mode=FROM_LINK)."
        )

    retry = bool(state.get(SOURCE_RETRY_KEY))
    sel = None if retry else state.get("selected_post_id")
    from app.agents.shared.selection import selected_ids

    several = [] if retry or sel else selected_ids(state)
    sel_note = f"SELECTED POST ID: {sel} — for regenerate/recreate on selected, set archive_first=selected + count=1. A message naming no post applies ONLY to it; one naming another post is about that post.\n\n" if sel else ""
    if len(several) > 1:  # several ticked: no archive_first=selected, which is one post
        sel_note = (f"SELECTED POST IDS: {', '.join(several)} — a message naming no post applies ONLY to these "
                    "posts; one naming another post is about that post.\n\n")
    # When a post is selected (targeted recreate), give the planner the *full* current text
    # of the selected post so it can base "completely different version" on the exact content.
    use_full = bool(sel or len(several) > 1)

    # Who the creator is. The planner used to see the message and nothing else,
    # so a message with no topic ("Create" — what the FE sends for an empty
    # composer) produced an invented one: generic productivity posts for people
    # whose connected account was about something else entirely. With nothing
    # else to go on — no hand-off brief, no fresh link, no posts on the board —
    # the planner also gets the creator's recent posts, and decides itself
    # whether the message names a subject (``PostPlan.topic_from_profile``); a
    # word list deciding "topicless" threw away one-word topics. With
    # posts present, a bare "Create"/"Recreate" is scoped by what is already there.
    handoff_brief = state.get(HANDOFF_BRIEF_KEY) or ""
    nothing_else = (
        not handoff_brief
        and not (parsed_content and state.get("_parsed_fresh"))
        and not state.get("posts")
    )
    # The board's media beside it: "a post like post 2's image" reads them (post_media.py).
    from app.agents.graph.pipeline.op_accounts import account_lines

    profile, _media, accounts = await asyncio.gather(
        asyncio.to_thread(build_creator_profile, state, nothing_else), post_media.load(state),
        asyncio.to_thread(account_lines, state))  # the ids destination_accounts are copied from
    profile_block = (
        f"Creator profile:\n{profile}\n\n" if profile else "Creator profile: nothing known.\n\n"
    )
    brief_block = (
        "Assistant brief (the Post assistant agreed this with the user in the conversation "
        f"— plan from it; the user message is just their go-ahead):\n{handoff_brief}\n\n"
        if handoff_brief else ""
    )
    # The request the last turn answered with a question: this message answers it,
    # and its words may be quoted for count, destination, limit and language.
    asked_request = state.get(ASKED_REQUEST_KEY) or ""
    asked_block = (
        "Asked request (the user's own request from the last turn, which the assistant "
        f"answered with a question; the User message answers it):\n{asked_request}\n\n"
        if asked_request else ""
    )
    # The posts the last create turn wrote and its request: a message that only adds
    # details to them rewrites them (PostPlan.adds_details).
    last_block = last_created_block(state) + batch_block(state, source=True)
    research_line = (
        "Research: web search is available when the user explicitly asks for it."
        if allows_research(state)
        # The ask is still recorded: dispatch runs no search and says so.
        else "Research: OFF in this mode — no web search runs. Set web_search_query only when the "
        "user explicitly asks to search or use the web (code then runs no search and tells them); "
        "write the brief and facts_question as if no search was asked, never mentioning the "
        "web in the brief."
    )

    # The user's earlier messages whole (to the link page's bound), not the shared
    # tail's 500 characters: a paste the user now asks to keep word for word is
    # copied from here, and a 500-character copy passed the kept-words check and
    # was split and saved without the rest of the text.
    tail = build_conversation_tail(
        ctx.session, exclude_invocation_id=getattr(ctx, "invocation_id", None),
        user_chars=PLANNER_USER_TEXT_CHARS,
    )
    payload = (
        # The planner writes the web-search query and reads dates out of the
        # user's words ("this week", "the new release"). Without today's date it
        # answered from its training cutoff: a request for current news in 2026
        # went out as a search for 2024. The consultant has had this all along;
        # creation never did.
        f"Today is {format_local_datetime_for_agent(state)}\n{next_dates_line(state)}\n\n"
        f"Session config:\n{build_config_summary(state)}\n{writer_model_line(state)}{account_language_line(state)}\n"
        f"{profile_block}"
        f"{accounts}"
        f"{sel_note}{build_posts_summary(state, full_text=use_full) if not retry else 'The earlier source request is being retried. Plan from the User message and its source; existing posts are not the source.'}\n\n"
        f"{'' if retry else post_media_block(state)}"
        f"Link status: {link_status}\n\n"
        # The chat's photos as one line each (M24 again: no text seen on a photo
        # reaches the planner; the writer gets their full notes, wrapped as data).
        f"{photos_planner_block(state)}"
        f"{research_line}\n\n"
        f"Recent conversation:\n{tail}\n\n"
        f"{brief_block}"
        f"{asked_block}"
        f"{last_block}"
        # A skill that sets the shape (a thread) is planned before the writer reads it.
        f"{planner_skills_block(state)}"
        # The language a picture's prompt is written in: the new post's, never the chat's.
        f"{prompt_language_line(state)}"
        # The change to a board post asked with the new post ran first (edit_first).
        f"{create_planner_line(state)}"
        f"User message:\n{message}"
    )
    from app.services.sessions.stub_turn import stub_of

    stub = stub_of(state, "CREATE")
    if stub is not None:  # the dev stub's plan stands in for the planner's (stub_turn.py)
        logger.info("[GRAPH] link_context: dev stub plan used")
        yield Event(route="APPLY", output=stub["plan"])
        return
    from app.agents.graph.pipeline.planner import remember_planner_input

    remember_planner_input(getattr(ctx, "invocation_id", None), payload)  # an unparseable plan's retry
    yield Event(route="PLAN", output=payload)
