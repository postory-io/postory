"""The link-extraction routing state machine, every fetcher patched.

`extract_link_content_impl` is a 10-arm router evaluated in strict order; each arm
owns a size cap, a summarize threshold and a user-facing error string that
`link_context_node` relays verbatim. Nothing here may reach the network: the arms
are selected by regex and the fetchers are spies, so these tests pin *routing*,
*caps before spend* and *state writes* — the three things a reorder or a new
platform silently breaks.
"""

from __future__ import annotations

import logging

import pytest

import app.agents.tools.link_tools.extract as extract_mod
from app.agents.graph.pipeline.usage_state import _SOURCE_TYPE_MARKERS, marker_for_source_type
from app.agents.tools.link_tools.extract import (
    VIDEO_NOTES_LINE, YOUTUBE_READER_VERSION, extract_link_content_impl,
)
from app.agents.tools.link_tools.youtube import (
    NO_NOTES, NOT_A_VIDEO, ROUTE_DOWN, TIMEOUT, UNAVAILABLE, YOUTUBE_ERRORS, VideoNotes, YouTubeReadError,
)

# Every fetcher the router can dispatch to. `fetch_youtube_title` and the
# summarizer are patched too but are not "fetchers" — the exclusivity assertion
# is about which platform arm ran.
FETCHER_ATTRS = {
    "youtube": "read_youtube_video",
    "tweet": "fetch_tweet",
    "linkedin": "fetch_linkedin_post",
    "threads": "fetch_threads_post",
    "article": "process_article",
}


class Spy:
    """Async recorder. `raises` makes the rung fail; `result` is what it returns."""

    def __init__(self, result=None, raises: BaseException | None = None):
        self.calls: list[tuple] = []
        self.result = result
        self.raises = raises

    async def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result

    @property
    def called(self) -> bool:
        return bool(self.calls)

    @property
    def call_count(self) -> int:
        return len(self.calls)


class Router:
    """Holder for the patched module attributes, addressed by name."""

    def __init__(self, spies: dict[str, Spy]):
        self._spies = spies

    def __getattr__(self, name: str) -> Spy:
        try:
            return self._spies[name]
        except KeyError:  # pragma: no cover - typo guard
            raise AttributeError(name) from None

    def which_fetchers_ran(self) -> set[str]:
        return {key for key in FETCHER_ATTRS if self._spies[key].called}


@pytest.fixture()
def router(monkeypatch) -> Router:
    """Patch every fetcher + summarizer in `extract`'s namespace with a spy."""
    spies = {
        "youtube": Spy(VideoNotes("notes body")),
        "tweet": Spy("tweet body"),
        "linkedin": Spy("linkedin body"),
        "threads": Spy("threads body"),
        "article": Spy(("raw body", "clean body")),
        "title": Spy("The Title"),
        "summarize_text": Spy("TEXT SUMMARY"),
    }
    for key, attr in FETCHER_ATTRS.items():
        monkeypatch.setattr(extract_mod, attr, spies[key])
    monkeypatch.setattr(extract_mod, "fetch_youtube_title", spies["title"])
    monkeypatch.setattr(extract_mod, "readable_seconds", Spy(600))
    monkeypatch.setattr(extract_mod, "summarize_text", spies["summarize_text"])
    return Router(spies)


# --------------------------------------------------------------------------- #
# URL parsing
# --------------------------------------------------------------------------- #
async def test_invalid_url_leaves_state_untouched(router):
    """A non-URL must not reach a fetcher and must not half-write the parsed pair."""
    state: dict = {}
    result = await extract_link_content_impl("not a url", state)

    assert result == {"success": False, "error": "Invalid URL: not a url"}
    assert state == {}
    assert router.which_fetchers_ran() == set()


async def test_url_embedded_in_prose_is_extracted_and_routed(router):
    """Users paste a link inside a sentence; the router stores the URL, not the sentence."""
    state: dict = {}
    result = await extract_link_content_impl("see this https://a.com/x thanks", state)

    assert result["success"] is True
    assert state["_parsed_url"] == "https://a.com/x"
    assert router.article.calls[0][0][0] == "https://a.com/x"


# --------------------------------------------------------------------------- #
# the routing table
# --------------------------------------------------------------------------- #
ROUTING_TABLE = [
    ("https://youtu.be/dQw4w9WgXcQ", "youtube", "youtube_video"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtube", "youtube_video"),
    ("https://x.com/someuser/status/1234567890", "tweet", "twitter"),
    ("https://www.linkedin.com/posts/user_slug-7123-abc", "linkedin", "linkedin"),
    ("https://www.threads.net/@user/post/CxYz123", "threads", "threads"),
    ("https://blog.example.com/2026/how-we-ship", "article", "article"),
]


def _platform_regexes() -> dict[str, dict[str, list]]:
    """{"THREADS": {"specific": [THREADS_POST_RE], "any": [THREADS_ANY_RE]}, ...}

    Derived from what `extract` actually imported, so the guard below cannot be
    satisfied by editing a hand-maintained list of platform names.
    """
    out: dict[str, dict[str, list]] = {}
    for name in dir(extract_mod):
        if not name.endswith(("_POST_RE", "_ANY_RE", "_VIDEO_RE", "_REEL_RE")):
            continue
        platform = name.split("_")[0]
        bucket = "any" if name.endswith("_ANY_RE") else "specific"
        out.setdefault(platform, {"specific": [], "any": []})[bucket].append(
            getattr(extract_mod, name)
        )
    return out


def test_every_platform_regex_in_the_router_has_a_routing_and_a_rejection_row():
    """A new platform arm with no test row is the exact shape of the bug this suite exists for.

    Coverage is proved by *matching the rows*, not by naming the platform: adding
    `PINTEREST_POST_RE`/`PINTEREST_ANY_RE` to `extract` fails here until both a
    ROUTING_TABLE and a NON_POST_LINKS URL exist that those regexes actually match.
    """
    routed = [url for url, _f, _s in ROUTING_TABLE]
    rejected = [url for url, _hint in NON_POST_LINKS]

    gaps = {}
    for platform, regexes in _platform_regexes().items():
        every = regexes["specific"] + regexes["any"]
        # A platform with no "specific post" regex (TikTok, Instagram) is
        # reject-only: it has no fetcher, so a routing row cannot exist.
        has_route = not regexes["specific"] or any(
            rx.search(u) for rx in every for u in routed
        )
        # A platform with an `*_ANY_RE` has a rejection arm, so it needs a
        # NON_POST_LINKS row proving that arm is reachable.
        has_reject = not regexes["any"] or any(
            rx.search(u) for rx in regexes["any"] for u in rejected
        )
        if not (has_route and has_reject):
            gaps[platform] = {"routing_row": has_route, "rejection_row": has_reject}

    assert not gaps, f"extract.py routes platforms with no test row: {gaps}"


@pytest.mark.parametrize("url,expected_fetcher,expected_source", ROUTING_TABLE)
async def test_routes_to_exactly_one_fetcher(router, url, expected_fetcher, expected_source):
    """The arms are order-dependent by construction — a reorder must fail here, loudly."""
    state: dict = {}
    result = await extract_link_content_impl(url, state)

    assert result["success"] is True, result
    assert result["source_type"] == expected_source
    assert router.which_fetchers_ran() == {expected_fetcher}
    assert getattr(router, expected_fetcher).call_count == 1
    assert state["_parsed_url"] == url


@pytest.mark.parametrize("url", [
    "https://www.reddit.com/r/python/comments/abc123/title/",
    "https://old.reddit.com/r/python/comments/abc123",
    "https://WWW.Reddit.com/r/python/s/AbCd12",
    "https://redd.it/abc123",
])
async def test_a_reddit_link_answers_its_own_reason_and_fetches_nothing(router, url):
    """Reddit closed its feeds and pages to apps: no read is tried."""
    state: dict = {}

    result = await extract_link_content_impl(url, state)

    assert result == {"success": False, "reason": "reddit_closed", "error": (
        "Reddit no longer lets apps open its posts. Paste the post's text or send a screenshot of it "
        "and I'll work from that.")}
    assert router.which_fetchers_ran() == set()
    assert state == {}


@pytest.mark.parametrize("url", ["https://notreddit.com/r/a/comments/b/", "https://evil.test/reddit.com/r/a",
                                 "https://evil.test/redd.it/a"])
async def test_a_look_alike_of_reddit_is_an_ordinary_page(router, url):
    await extract_link_content_impl(url, {})
    assert router.which_fetchers_ran() == {"article"}


@pytest.mark.parametrize("url", [
    "https://www.facebook.com/share/p/abc123/",
    "https://www.facebook.com/groups/123/posts/456/",
    "https://m.facebook.com/story.php?story_fbid=1&id=2",
    "https://WWW.Facebook.com/someone/videos/1",
    "https://www.facebook.com/someone",
    "https://fb.watch/abc123/",
    "https://fb.com/someone/posts/1",
])
async def test_a_facebook_link_answers_its_own_reason_and_fetches_nothing(router, url):
    """Facebook shows a post to no app: no read is tried."""
    state: dict = {}

    result = await extract_link_content_impl(url, state)

    assert result == {"success": False, "reason": "facebook_closed", "error": (
        "Facebook doesn't let apps open its posts or pages. Paste the post's text or send a screenshot of it "
        "and I'll work from that.")}
    assert router.which_fetchers_ran() == set()
    assert state == {}


@pytest.mark.parametrize("url", ["https://notfacebook.com/a/posts/1", "https://evil.test/facebook.com/share/p/a",
                                 "https://evil.test/fb.watch/a"])
async def test_a_look_alike_of_facebook_is_an_ordinary_page(router, url):
    await extract_link_content_impl(url, {})
    assert router.which_fetchers_ran() == {"article"}


NON_POST_LINKS = [
    ("https://x.com/someuser", "https://x.com/username/status/1234567890"),
    ("https://www.reddit.com/r/python/", "Reddit no longer lets apps open its posts"),
    ("https://www.linkedin.com/in/someone", "linkedin.com/posts/"),
    ("https://www.facebook.com/someone", "Facebook doesn't let apps open its posts or pages"),
    ("https://www.threads.net/@someone", "threads.net/@username/post/"),
    ("https://www.tiktok.com/@someone", "I can't read TikTok videos. Paste the text here"),
    ("https://www.tiktok.com/@user/video/7123456789", "I can't read TikTok videos"),
    ("https://www.instagram.com/someone/", "I can't read Instagram posts or Reels. Paste the text here"),
    ("https://www.instagram.com/reel/Cabc123/", "I can't read Instagram posts or Reels"),
]


@pytest.mark.parametrize("url,hint", NON_POST_LINKS)
async def test_non_post_platform_link_is_rejected_with_its_own_format_hint(router, url, hint):
    """The "any platform" arms only work because they sit after their "specific post" arm."""
    state: dict = {}
    result = await extract_link_content_impl(url, state)

    assert result["success"] is False
    assert hint in result["error"]
    assert router.which_fetchers_ran() == set()
    assert state == {}


@pytest.mark.parametrize(
    "url",
    ["https://www.linux.com/news/foo", "https://www.netflix.com/title/1", "https://phoenix.com/a"],
)
async def test_domains_ending_in_x_com_must_route_to_article(router, url):
    """Domain-substring false positives kill article extraction for a whole domain class."""
    state: dict = {}
    result = await extract_link_content_impl(url, state)

    assert result["success"] is True, result
    assert result["source_type"] == "article"
    assert router.which_fetchers_ran() == {"article"}


# --------------------------------------------------------------------------- #
# YouTube arm
# --------------------------------------------------------------------------- #
YT_URL = "https://youtu.be/dQw4w9WgXcQ"


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/live/dQw4w9WgXcQ?si=x",
    "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RD1",
    "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ",
    "https://www.youtube.com/shorts/dQw4w9WgXcQ",
])
async def test_every_single_video_link_is_read_by_its_id(router, url):
    state: dict = {}
    result = await extract_link_content_impl(url, state)

    assert result["success"] is True, result
    assert router.youtube.calls[0][0] == ("dQw4w9WgXcQ", 600, "The Title")
    assert router.which_fetchers_ran() == {"youtube"}
    assert state["_parsed_url"] == url


async def test_a_video_is_stored_as_notes_with_its_title(router):
    state: dict = {}

    await extract_link_content_impl(YT_URL, state)

    assert state["_parsed_content"] == f"Video title: The Title\n{VIDEO_NOTES_LINE}\n\nnotes body"
    assert state["_parsed_meta"] == {
        "v": YOUTUBE_READER_VERSION, "source_type": "youtube_video",
        "original_length": len("notes body"), "cleaned_length": len(state["_parsed_content"]), "condensed": True,
    }
    assert router.summarize_text.called is False  # no second condense call


async def test_no_title_still_reads_the_video(router):
    router.title.result = None
    state: dict = {}

    await extract_link_content_impl(YT_URL, state)

    assert state["_parsed_content"] == f"{VIDEO_NOTES_LINE}\n\nnotes body"


@pytest.mark.parametrize("code", [UNAVAILABLE, NO_NOTES, TIMEOUT, ROUTE_DOWN])
async def test_an_unread_video_answers_by_its_code_with_no_provider_detail(router, caplog, code):
    """`link_context_node` relays `error` verbatim to the user — it must stay generic."""
    router.youtube.raises = YouTubeReadError(code, "HTTP 403 PERMISSION_DENIED")
    state: dict = {}

    with caplog.at_level(logging.WARNING):
        result = await extract_link_content_impl(YT_URL, state)

    assert result == {"success": False, "reason": code, "error": YOUTUBE_ERRORS[code]}
    assert "403" not in result["error"] and "paste the text" in result["error"]
    assert state == {}
    # The expected answer to user input: a warning, no traceback, no alarm.
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR or r.exc_info]


async def test_a_refused_key_is_an_alarm(router, caplog):
    router.youtube.raises = YouTubeReadError(ROUTE_DOWN, "HTTP 401", misconfigured=True)
    with caplog.at_level(logging.WARNING):
        result = await extract_link_content_impl(YT_URL, {})
    assert result["reason"] == ROUTE_DOWN
    assert [r for r in caplog.records if r.levelno == logging.ERROR]


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/@creator",
    "https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv",
    "https://www.youtube.com/playlist?list=PLabc",
    "https://www.youtube.com/results?search_query=x",
    "https://m.youtube.com/@creator",
    "https://music.youtube.com/playlist?list=PLabc",
    "https://www.youtube-nocookie.com/",
])
async def test_a_youtube_link_that_is_no_single_video_is_never_read_as_a_page(router, url):
    state: dict = {}
    result = await extract_link_content_impl(url, state)

    assert result == {"success": False, "reason": NOT_A_VIDEO, "error": YOUTUBE_ERRORS[NOT_A_VIDEO]}
    assert router.which_fetchers_ran() == set() and state == {}


@pytest.mark.parametrize("url", [
    "https://evil.test/youtube.com/watch?v=dQw4w9WgXcQ",
    "https://evil.test/?u=https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://youtube.com.evil.test/watch?v=dQw4w9WgXcQ",
    "https://www.youtube.com@evil.test/watch?v=dQw4w9WgXcQ",
    "https://notyoutube.com/watch?v=dQw4w9WgXcQ",
    "https://evil.test/youtu.be/dQw4w9WgXcQ",
])
async def test_another_host_naming_youtube_is_not_youtube(router, url):
    state: dict = {}
    await extract_link_content_impl(url, state)
    assert router.which_fetchers_ran() == {"article"}


# --------------------------------------------------------------------------- #
# social arms
# --------------------------------------------------------------------------- #
async def test_over_long_tweet_rejected_before_the_summarizer(router):
    """MAX_SOCIAL_POST_LENGTH is a spend guard, not a formatting preference."""
    router.tweet.result = "t" * 10_001
    state: dict = {}

    result = await extract_link_content_impl("https://x.com/u/status/1", state)

    assert result["error"] == "The tweet is too long. We don't work with such long text."
    assert router.summarize_text.called is False
    assert state == {}


async def test_tweet_fetch_failure_is_a_plain_message_and_writes_nothing(router):
    """A failed arm must not leave `_parsed_content` from a half-run extraction, and
    the user never reads the exception's text."""
    router.tweet.raises = ValueError("boom")
    state: dict = {}

    result = await extract_link_content_impl("https://x.com/u/status/1", state)

    assert result == {"success": False, "error": "I couldn't open that post on X."}
    assert "_parsed_content" not in state


async def test_over_long_threads_text_is_treated_as_page_noise(router):
    """Threads posts cap at 500 chars — 1 001 means the extractor scraped the page chrome."""
    router.threads.result = "n" * 1_001
    state: dict = {}

    result = await extract_link_content_impl("https://www.threads.net/@u/post/ABC", state)

    assert result["error"] == "I couldn't open that Threads post. Paste its text here and I'll work from it."
    assert state == {}


# --------------------------------------------------------------------------- #
# article arm + state contract
# --------------------------------------------------------------------------- #
async def test_over_long_article_keeps_its_top_and_is_condensed_not_refused(router):
    """linear.app/changelog (69,874 chars) was refused. A page over the 30k input
    cap keeps its top (a changelog's newest entries), cut at a paragraph, then condenses."""
    page = "".join(f"## Entry {n}\n\nShipped feature number {n} today.\n\n" for n in range(2_000))
    assert len(page) > 69_000
    router.article.result = ("raw", page)
    state: dict = {}

    result = await extract_link_content_impl("https://example.com/changelog", state)

    assert result["success"] is True, result
    assert router.summarize_text.call_count == 1
    kept, kind = router.summarize_text.calls[0][0]
    assert kind == "article"
    assert 25_000 <= len(kept) <= 30_000 and page.startswith(kept)
    assert kept.startswith("## Entry 0\n") and page[len(kept):].startswith("\n\n")  # a paragraph break
    assert state["_parsed_content"] == "TEXT SUMMARY"
    assert state["_parsed_meta"]["condensed"] is True


@pytest.mark.parametrize("length", [15_001, 30_000, 46_000, 100_000])
async def test_long_article_is_condensed_from_the_page_alone(router, length):
    router.article.result = ("raw", "c" * length)
    state: dict = {}

    result = await extract_link_content_impl("https://example.com/a", state)

    assert result["success"] is True
    assert router.summarize_text.call_count == 1
    assert router.summarize_text.calls[0][0] == ("c" * min(length, 30_000), "article")
    assert state["_parsed_content"] == "TEXT SUMMARY"
    assert state["_parsed_meta"]["condensed"] is True


@pytest.mark.parametrize("summary_length", [15_000, 15_001, 21_000])
async def test_long_article_summary_is_cut_to_the_writer_bound_not_refused(router, summary_length):
    """A cleaner answer over MAX_ARTICLE_LENGTH is read cut, never refused."""
    summary = ("A sentence about pollinators. " * 1_000)[:summary_length]
    router.article.result = ("raw", "c" * 30_000)
    router.summarize_text.result = summary
    state: dict = {}

    result = await extract_link_content_impl("https://example.com/a", state)

    assert result["success"] is True
    assert router.summarize_text.call_count == 1
    stored = state["_parsed_content"]
    assert len(stored) <= 15_000
    assert summary.startswith(stored)
    assert result["cleaned_length"] == len(stored)
    if summary_length > 15_000:
        assert stored.endswith("pollinators.")


async def test_long_article_summarizer_fallback_is_cut_to_the_writer_bound(router):
    """The cleaner's fail-open (the original ~40k page) reaches the writer cut to 15k."""
    original = "Pollinators move pollen between flowers.\n\n" * 1_000
    router.article.result = ("raw", original[:40_000])
    router.summarize_text.result = original[:40_000]
    state: dict = {}

    result = await extract_link_content_impl("https://example.com/a", state)

    assert result["success"] is True
    assert 7_500 <= len(state["_parsed_content"]) <= 15_000
    assert state["_parsed_content"].endswith("flowers.")


@pytest.mark.parametrize("length", [859, 4_999, 15_000])
async def test_short_article_is_stored_without_summarization(router, length):
    router.article.result = ("raw", "c" * length)
    state: dict = {}

    result = await extract_link_content_impl("https://example.com/a", state)

    assert result["success"] is True
    assert state["_parsed_content"] == "c" * length
    assert router.summarize_text.called is False


async def test_article_original_length_reports_the_raw_crawl_not_the_cleaned_text(router):
    """The returned `original_length` is len(raw_text) — the local `original_length` is dead code."""
    router.article.result = ("RAWRAW!", "c" * 16_000)
    state: dict = {}

    result = await extract_link_content_impl("https://example.com/a", state)

    assert router.summarize_text.call_count == 1
    assert router.summarize_text.calls[0][0][1] == "article"
    assert result["original_length"] == len("RAWRAW!")
    assert result["cleaned_length"] == len("TEXT SUMMARY")
    assert state["_parsed_content"] == "TEXT SUMMARY"


async def test_article_crawl_failure_writes_nothing(router):
    """A page read raising must not strand a previous link's content as this link's result."""
    router.article.raises = RuntimeError("browser crashed")
    state: dict = {}

    result = await extract_link_content_impl("https://example.com/a", state)

    assert result["success"] is False
    assert "_parsed_content" not in state


# Each arm that fetches, a URL it takes, and its plain failure message.
FETCH_FAILURES = [
    ("tweet", "https://x.com/u/status/1", "I couldn't open that post on X."),
    ("linkedin", "https://www.linkedin.com/feed/update/urn:li:activity:1234567890",
     "I couldn't open that LinkedIn post. Paste its text here and I'll work from it."),
    ("threads", "https://www.threads.net/@someone/post/ABC",
     "I couldn't open that Threads post. Paste its text here and I'll work from it."),
    ("article", "https://example.com/a",
     "I couldn't open that page. Check the link, or paste the text here and I'll work from it."),
]
SECRET = "Traceback internal-host:5432 ECONNREFUSED"


@pytest.mark.parametrize("arm,url,message", FETCH_FAILURES)
async def test_a_failed_fetch_shows_a_plain_message_never_the_exception(router, arm, url, message):
    """`link_context_node` relays the error verbatim: an exception's text there reached
    the user ("Failed to fetch content from … URL is not safe to fetch")."""
    getattr(router, arm).raises = RuntimeError(SECRET)
    state: dict = {}

    result = await extract_link_content_impl(url, state)

    assert result == {"success": False, "error": message}
    assert router.which_fetchers_ran() == {arm}
    assert state == {}


@pytest.mark.parametrize("arm,url,_message", FETCH_FAILURES)
async def test_a_private_address_says_so_whatever_the_arm(router, arm, url, _message):
    """Decided by url_safety's error type and flag, never the message:
    the message here says nothing about safety."""
    from app.utils.url_safety import UnsafeUrlError

    getattr(router, arm).raises = UnsafeUrlError(SECRET, private=True)
    state: dict = {}

    result = await extract_link_content_impl(url, state)

    assert result == {"success": False, "error": extract_mod.PRIVATE_LINK_ERROR}
    assert "private or local addresses" in result["error"]


EXTRACT_LOGGER = "app.agents.tools.link_tools.extract"


@pytest.mark.parametrize("arm,url,_message", FETCH_FAILURES)
async def test_a_private_address_refusal_logs_a_warning_not_an_exception(router, caplog, arm, url, _message):
    """The SSRF guard refusing a private address is its expected answer to user input:
    a WARNING with no traceback, never an ERROR that alarms app-errors and files a
    Product analytics $exception."""
    from app.utils.url_safety import UnsafeUrlError

    getattr(router, arm).raises = UnsafeUrlError(SECRET, private=True)
    caplog.set_level(logging.INFO, logger=EXTRACT_LOGGER)

    result = await extract_link_content_impl(url, {})

    assert result == {"success": False, "error": extract_mod.PRIVATE_LINK_ERROR}
    records = [r for r in caplog.records if r.name == EXTRACT_LOGGER]
    assert not [r for r in records if r.levelno >= logging.ERROR]
    refusals = [r for r in records if r.levelno == logging.WARNING]
    assert len(refusals) == 1
    assert refusals[0].exc_info is None
    assert "Refused private/local address" in refusals[0].getMessage()


@pytest.mark.parametrize("arm,url,message", FETCH_FAILURES)
async def test_any_other_fetch_failure_still_logs_an_error_with_its_traceback(router, caplog, arm, url, message):
    getattr(router, arm).raises = RuntimeError(SECRET)
    caplog.set_level(logging.INFO, logger=EXTRACT_LOGGER)

    result = await extract_link_content_impl(url, {})

    assert result == {"success": False, "error": message}
    errors = [r for r in caplog.records if r.name == EXTRACT_LOGGER and r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info and errors[0].exc_info[0] is RuntimeError


async def test_a_public_refusal_by_the_guard_is_still_an_error(router, caplog):
    """Only a private address is the expected refusal; an unsafe public one stays loud."""
    from app.utils.url_safety import UnsafeUrlError

    router.article.raises = UnsafeUrlError("URL is not safe to fetch", private=False)
    caplog.set_level(logging.INFO, logger=EXTRACT_LOGGER)

    await extract_link_content_impl("https://nope.invalid/", {})

    assert [r for r in caplog.records if r.name == EXTRACT_LOGGER and r.levelno == logging.ERROR]


async def test_a_wrapped_private_refusal_is_found_through_the_chain(router):
    from app.utils.url_safety import UnsafeUrlError

    try:
        try:
            raise UnsafeUrlError("x", private=True)
        except ValueError as inner:
            raise RuntimeError("crawl failed") from inner
    except RuntimeError as outer:
        router.article.raises = outer

    result = await extract_link_content_impl("https://example.com/a", {})

    assert result["error"] == extract_mod.PRIVATE_LINK_ERROR


async def test_an_unfetchable_but_public_refusal_is_the_plain_page_message(router):
    """A name that does not resolve is refused by the same guard, but it is no private
    address: the user is told the page could not be opened."""
    from app.utils.url_safety import UnsafeUrlError

    router.article.raises = UnsafeUrlError("URL is not safe to fetch: https://nope.invalid/", private=False)

    result = await extract_link_content_impl("https://nope.invalid/", {})

    assert result["error"] == extract_mod.PAGE_FETCH_ERROR


async def test_a_loopback_url_reaches_the_real_guard_and_gets_the_private_message():
    """The real article arm, unpatched: http://127.0.0.1 is refused before any crawl."""
    result = await extract_link_content_impl("http://127.0.0.1:8000/x", {})

    assert result == {"success": False, "error": extract_mod.PRIVATE_LINK_ERROR}


async def test_parsed_content_and_url_are_always_replaced_together(router):
    """A second link in the same session must never leave content from link A under URL B."""
    state = {"_parsed_content": "OLD CONTENT", "_parsed_url": "https://old.example.com/1"}

    result = await extract_link_content_impl("https://new.example.com/2", state)

    assert result["success"] is True
    assert state["_parsed_content"] == "clean body"
    assert state["_parsed_url"] == "https://new.example.com/2"


# --------------------------------------------------------------------------- #
# the router/usage_state pairing
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "source_type,marker",
    [
        ("youtube_video", "youtube"),
        ("twitter", "social_link"),
        ("threads", "social_link"),
        ("linkedin", "social_link"),
        ("article", "web_page"),
        (None, "web_page"),
        ("something_new", "web_page"),
        ("", "web_page"),
    ],
)
def test_marker_for_source_type(source_type, marker):
    """`context.py` feeds the router's `source_type` straight into this map."""
    assert marker_for_source_type(source_type) == marker


def test_every_source_type_the_router_returns_has_an_enrichment_marker():
    """A new arm with no marker entry silently bills as a plain web page."""
    returned = {source for _url, _fetcher, source in ROUTING_TABLE}
    assert returned <= set(_SOURCE_TYPE_MARKERS)
