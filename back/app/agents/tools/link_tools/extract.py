"""Main link extraction orchestrator — routes URLs to platform-specific handlers."""

import asyncio
import logging

from app.agents.tools.link_tools.article import content_fingerprint, process_article
from app.agents.tools.link_tools.linkedin import LINKEDIN_ANY_RE, LINKEDIN_POST_RE, fetch_linkedin_post
from app.agents.tools.link_tools.shared import (
    CONDENSE_THRESHOLD,
    FACEBOOK_ANY_RE,
    INSTAGRAM_ANY_RE,
    REDDIT_ANY_RE,
    TIKTOK_ANY_RE,
    MAX_ARTICLE_LENGTH,
    MAX_SOCIAL_POST_LENGTH,
    MAX_PAGE_LENGTH,
    extract_url,
    fit_to_length,
    summarize_text,
)
from app.agents.tools.link_tools.threads import THREADS_ANY_RE, THREADS_POST_RE, fetch_threads_post
from app.agents.tools.link_tools.twitter import TWITTER_ANY_RE, extract_twitter_ids, fetch_tweet
from app.agents.tools.link_tools.youtube import (
    NOT_A_VIDEO,
    ROUTE_DOWN,
    TITLE_WAIT_S,
    YOUTUBE_ERRORS,
    YouTubeReadError,
    fetch_youtube_title,
    read_youtube_video,
    readable_seconds,
)
from app.utils.url_safety import UnsafeUrlError, YouTubePageError
from app.utils.youtube_url import is_youtube_url, youtube_video_id

logger = logging.getLogger(__name__)

# Chats re-read a source once when its reader changes. The shared v2 reader
# condenses only over the writer's bound. Article v4 is read by Exa or plain HTTP (no browser).
# YouTube v3 is the Gemini API's notes; "youtube_transcript" is what the v2 reader stored.
SOURCE_READER_VERSION = 2
ARTICLE_READER_VERSION = 4
YOUTUBE_READER_VERSION = 3
YOUTUBE_SOURCE_TYPE = "youtube_video"
_READER_VERSIONS = {
    "article": ARTICLE_READER_VERSION,
    YOUTUBE_SOURCE_TYPE: YOUTUBE_READER_VERSION,
    "youtube_transcript": YOUTUBE_READER_VERSION,
}
PARSED_META_KEY = "_parsed_meta"


def _reader_version(source_type) -> int:
    return _READER_VERSIONS.get(source_type, SOURCE_READER_VERSION)


def parsed_source_current(state) -> bool:
    """The chat's stored source was read by the current reader."""
    meta = state.get(PARSED_META_KEY)
    return isinstance(meta, dict) and meta.get("v") == _reader_version(meta.get("source_type"))


def _stored(state, url: str, content: str, source_type: str, original_length: int, condensed: bool) -> dict:
    """Store a read source with what was read, and return the extractor's result."""
    meta = {
        "v": _reader_version(source_type),
        "source_type": source_type,
        "original_length": original_length,
        "cleaned_length": len(content),
        "condensed": condensed,
    }
    state["_parsed_content"] = content
    state["_parsed_url"] = url
    state[PARSED_META_KEY] = meta
    logger.info(f"[TOOL:extract_link_content] SUCCESS ({source_type}) - stored {len(content)} chars")
    return {"success": True, "url": url, **{k: v for k, v in meta.items() if k != "v"}}


# What the user reads when a link cannot be opened (localized later by finalize's
# localize_reply). Never the exception's text: that stays in the log.
PRIVATE_LINK_ERROR = (
    "I can't open links to private or local addresses. Share a public link, or paste "
    "the text here and I'll work from it."
)
PAGE_FETCH_ERROR = (
    "I couldn't open that page. Check the link, or paste the text here and I'll work from it."
)
# The graph's link node adds the paste-the-tweet offer to every X failure.
TWEET_FETCH_ERROR = "I couldn't open that post on X."
#: A Reddit link's reason code and what the user reads: nothing is fetched.
REDDIT_CLOSED = "reddit_closed"
REDDIT_CLOSED_ERROR = (
    "Reddit no longer lets apps open its posts. Paste the post's text or send a screenshot of it "
    "and I'll work from that."
)
#: A Facebook link's, the same way: no reader gets a post's text.
FACEBOOK_CLOSED = "facebook_closed"
FACEBOOK_CLOSED_ERROR = (
    "Facebook doesn't let apps open its posts or pages. Paste the post's text or send a screenshot of it "
    "and I'll work from that."
)


def _post_fetch_error(platform: str) -> str:
    return f"I couldn't open that {platform} post. Paste its text here and I'll work from it."


def _private_address(exc: BaseException | None) -> bool:
    """Whether url_safety refused the fetch for a private or local address, anywhere
    in the exception's chain (a type and its flag, never the message's words)."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, UnsafeUrlError) and exc.private:
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def _fetch_failed(exc: BaseException, plain: str, what: str, url: str) -> dict:
    """The failed fetch's result, logged. url_safety refusing a private address is its
    expected answer to user input: a warning with no traceback, so it raises no
    app-errors alarm or product analytics $exception. Call it inside the except."""
    if _private_address(exc):
        logger.warning(f"[TOOL:extract_link_content] Refused private/local address: {url}")
        return {"success": False, "error": PRIVATE_LINK_ERROR}
    logger.exception(f"[TOOL:extract_link_content] {what} failed for {url}")
    return {"success": False, "error": plain}


# The first line of a stored video: the writer takes nothing in it for the speaker's own words.
VIDEO_NOTES_LINE = "Notes taken from watching the video; the wording is not the speaker's."


def youtube_failed(exc: YouTubeReadError, url: str) -> dict:
    """An unread video, with its reason code. A missing key or a refused one is ours (an error);
    the rest is the expected answer to user input or a passing outage: a warning, no alarm."""
    log = logger.error if exc.code == ROUTE_DOWN and exc.misconfigured else logger.warning
    log(f"[TOOL:extract_link_content] YouTube video not read ({exc.code}: {exc.detail}): {url}")
    return {"success": False, "reason": exc.code, "error": YOUTUBE_ERRORS[exc.code]}


async def _extract_youtube(url: str, video_id: str, state, seconds: int | None) -> dict:
    """The video's notes and title as the chat's source (``youtube.read_youtube_video``). ``seconds``: its
    length, counted here when the caller did not."""
    title_task = asyncio.ensure_future(fetch_youtube_title(video_id))
    try:
        if seconds is None:
            seconds = await readable_seconds(video_id)
        # The title also tells the reader what it watches; a slow one is only the source's head.
        await asyncio.wait({title_task}, timeout=TITLE_WAIT_S)
        notes = await read_youtube_video(video_id, seconds, title_task.result() if title_task.done() else None)
        title = await title_task
    except YouTubeReadError as exc:
        return youtube_failed(exc, url)
    finally:
        title_task.cancel()
    head = [f"Video title: {title}"] if title else []
    head.append(VIDEO_NOTES_LINE)
    content = "\n".join(head) + f"\n\n{notes.text}"
    return _stored(state, url, content, YOUTUBE_SOURCE_TYPE, len(notes.text), True)


async def extract_link_content_impl(url: str, state, *, video_seconds: int | None = None) -> dict:
    """Engine-agnostic link extraction (articles, YouTube, social posts).

    Operates on a session state mapping (writes ``_parsed_content`` /
    ``_parsed_url`` / ``_parsed_meta``); used by the graph engine's link_context
    node, its prefetch and the chat-source re-read. A source over the writer's
    bound is condensed by a model that never sees the user's request.
    ``video_seconds``: a YouTube video's length, when the caller counted it.

    Returns:
        Dict with success status and extracted/cleaned content.
    """
    logger.info(f"[TOOL:extract_link_content] CALLED - url={url}")

    # Validate URL
    parsed_url = extract_url(url)
    if not parsed_url:
        logger.warning(f"[TOOL:extract_link_content] Invalid URL: {url}")
        return {"success": False, "error": f"Invalid URL: {url}"}

    url = parsed_url

    # --- YouTube path ---
    video_id = youtube_video_id(url)
    if video_id:
        logger.info(f"[TOOL:extract_link_content] Detected YouTube video: {video_id}")
        return await _extract_youtube(url, video_id, state, video_seconds)

    # --- YouTube non-video link (channel, playlist, search, etc.): its page is never read ---
    if is_youtube_url(url):
        return youtube_failed(YouTubeReadError(NOT_A_VIDEO), url)

    # --- Twitter/X path ---
    twitter_ids = extract_twitter_ids(url)
    if twitter_ids:
        screen_name, tweet_id = twitter_ids
        logger.info(f"[TOOL:extract_link_content] Detected Twitter/X post: @{screen_name}/{tweet_id}")
        try:
            tweet_text = await fetch_tweet(screen_name, tweet_id)
            logger.info(f"[TOOL:extract_link_content] Tweet text ({len(tweet_text)} chars, sha256:{content_fingerprint(tweet_text)})")
            logger.debug(f"[TOOL:extract_link_content] Tweet text body:\n{tweet_text}")
            original_length = len(tweet_text)

            if len(tweet_text) > MAX_SOCIAL_POST_LENGTH:
                return {
                    "success": False,
                    "error": "The tweet is too long. We don't work with such long text.",
                }

            # Under MAX_SOCIAL_POST_LENGTH, so under the writer's bound: read whole.
            return _stored(state, url, tweet_text, "twitter", original_length, False)
        except Exception as e:
            return _fetch_failed(e, TWEET_FETCH_ERROR, "Twitter fetch", url)

    # --- Twitter/X non-post link (profile, list, search, etc.) ---
    if TWITTER_ANY_RE.search(url):
        logger.warning(f"[TOOL:extract_link_content] Unsupported Twitter/X URL format: {url}")
        return {
            "success": False,
            "error": (
                "Only direct links to X/Twitter posts are supported. "
                "Please provide a link in this format: "
                "https://x.com/username/status/1234567890"
            ),
        }

    # --- Reddit (any link): its feeds and pages are closed to apps since 2026-11-13 ---
    if REDDIT_ANY_RE.search(url):
        logger.info(f"[TOOL:extract_link_content] Reddit link, not opened: {url}")
        return {"success": False, "reason": REDDIT_CLOSED, "error": REDDIT_CLOSED_ERROR}

    # --- LinkedIn post path ---
    linkedin_match = LINKEDIN_POST_RE.search(url)
    if linkedin_match:
        logger.info(f"[TOOL:extract_link_content] Detected LinkedIn post: {url}")
        try:
            post_text = await fetch_linkedin_post(url)
            logger.info(f"[TOOL:extract_link_content] LinkedIn post text ({len(post_text)} chars, sha256:{content_fingerprint(post_text)})")
            logger.debug(f"[TOOL:extract_link_content] LinkedIn post text body:\n{post_text}")
            original_length = len(post_text)

            if len(post_text) > MAX_SOCIAL_POST_LENGTH:
                return {
                    "success": False,
                    "error": "The LinkedIn post is too long. We don't work with such long text.",
                }

            # Under MAX_SOCIAL_POST_LENGTH, so under the writer's bound: read whole.
            return _stored(state, url, post_text, "linkedin", original_length, False)
        except Exception as e:
            return _fetch_failed(e, _post_fetch_error("LinkedIn"), "LinkedIn fetch", url)

    # --- LinkedIn non-post link (profile, company page, etc.) ---
    if LINKEDIN_ANY_RE.search(url):
        logger.warning(f"[TOOL:extract_link_content] Unsupported LinkedIn URL format: {url}")
        return {
            "success": False,
            "error": (
                "Only direct links to LinkedIn posts are supported. "
                "Supported formats: "
                "https://www.linkedin.com/posts/username_slug-activityid-hash, "
                "https://www.linkedin.com/feed/update/urn:li:activity:1234567890"
            ),
        }

    # --- Facebook (any link): every anonymous read meets its login wall, a public Page's too, and
    # its official oEmbed answers a post with no text and refuses a group's ---
    if FACEBOOK_ANY_RE.search(url):
        logger.info(f"[TOOL:extract_link_content] Facebook link, not opened: {url}")
        return {"success": False, "reason": FACEBOOK_CLOSED, "error": FACEBOOK_CLOSED_ERROR}

    # --- Threads post path ---
    threads_match = THREADS_POST_RE.search(url)
    if threads_match:
        logger.info(f"[TOOL:extract_link_content] Detected Threads post: {url}")
        try:
            post_text = await fetch_threads_post(url)
            logger.info(f"[TOOL:extract_link_content] Threads post text ({len(post_text)} chars, sha256:{content_fingerprint(post_text)})")
            logger.debug(f"[TOOL:extract_link_content] Threads post text body:\n{post_text}")

            if len(post_text) > 1000:
                return {
                    "success": False,
                    "error": _post_fetch_error("Threads"),
                }

            return _stored(state, url, post_text, "threads", len(post_text), False)
        except Exception as e:
            return _fetch_failed(e, _post_fetch_error("Threads"), "Threads fetch", url)

    # --- Threads non-post link (profile, etc.) ---
    if THREADS_ANY_RE.search(url):
        logger.warning(f"[TOOL:extract_link_content] Unsupported Threads URL format: {url}")
        return {
            "success": False,
            "error": (
                "Only direct links to Threads posts are supported. "
                "Supported formats: "
                "https://www.threads.net/@username/post/CODE, "
                "https://www.threads.net/t/CODE"
            ),
        }

    # --- TikTok (any link) ---
    # We can't read TikTok: the content is video-only and behind a login wall.
    if TIKTOK_ANY_RE.search(url):
        logger.info(f"[TOOL:extract_link_content] Unsupported TikTok URL: {url}")
        return {
            "success": False,
            "error": (
                "I can't read TikTok videos. Paste the text here, or share a "
                "YouTube link or an article instead."
            ),
        }

    # --- Instagram (any link) ---
    # Same as TikTok — Reels are video-only and the rest needs a login.
    if INSTAGRAM_ANY_RE.search(url):
        logger.info(f"[TOOL:extract_link_content] Unsupported Instagram URL: {url}")
        return {
            "success": False,
            "error": (
                "I can't read Instagram posts or Reels. Paste the text here, or "
                "share a YouTube link or an article instead."
            ),
        }

    # --- Article path ---
    try:
        raw_text, cleaned_text = await process_article(url)
        logger.info(f"[TOOL:extract_link_content] Extracted {len(raw_text)} chars from {url}")

    except YouTubePageError:
        # A shortener that ends on YouTube: its page is never read.
        return youtube_failed(YouTubeReadError(NOT_A_VIDEO, "redirected there"), url)
    except Exception as e:
        return _fetch_failed(e, PAGE_FETCH_ERROR, "Page read", url)

    # A long page is read from its top (a changelog's newest entries), never refused:
    # linear.app/changelog ran 69,874 chars.
    cleaned_text = fit_to_length(cleaned_text, MAX_PAGE_LENGTH)
    condensed = len(cleaned_text) > CONDENSE_THRESHOLD
    if condensed:
        cleaned_text = await summarize_text(cleaned_text, "article")

    # The summarizer can answer long or fail open and return the original page:
    # the writer's 15k source bound cuts it, never refuses a page accepted above.
    cleaned_text = fit_to_length(cleaned_text, MAX_ARTICLE_LENGTH)
    return _stored(state, url, cleaned_text, "article", len(raw_text), condensed)
