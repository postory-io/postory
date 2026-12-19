"""Graph engine: the creation pipeline's link-context node + enrichment state.

`link_context_node` is the last deterministic stop before the planner LLM. It
owns three contracts that nothing downstream can recover from:

* a link that fails to extract routes FAIL and relays the extractor's error —
  it must never quietly fall back to a web search (the classic rule), because
  the user asked about THAT link. An extraction that "succeeds" with less than
  ``MIN_LINK_CONTENT_CHARS`` of readable text counts as a failure here: the
  pipeline used to stay in FROM_LINK with nothing to write from, and the writer
  filled the gap from its own priors;
* a link already extracted on an earlier turn must not be fetched again (paid
  external call, several seconds of latency);
* the planner payload must carry the parsed content, the selection note and the
  full text of a selected post, or targeted "recreate this" turns lose the
  source they are supposed to work from — and it must say WHICH TURN that
  content came from, so an unrelated new topic does not silently inherit a page
  the user stopped talking about three turns ago.
"""

import pytest
from google.adk.sessions.state import State

from app.agents.graph.pipeline import context as context_mod
from app.agents.graph.pipeline import link_prefetch
from app.agents.graph.pipeline.context import (
    MIN_LINK_CONTENT_CHARS,
    find_url,
    link_context_node,
)
from app.agents.graph.pipeline.usage_state import (
    add_external_api,
    marker_for_source_type,
    mark_noop,
)
from app.agents.graph.progress import parse_progress_marker
from app.agents.tools.link_tools.extract import ARTICLE_READER_VERSION

from tests.support.fakes.graph import FakeCtx


# Extraction only counts when it yields real source material, so every fixture
# that models a SUCCESSFUL extraction has to clear MIN_LINK_CONTENT_CHARS (120).
# Short placeholders now legitimately route FAIL.
ARTICLE_BODY = (
    "Usage-based pricing shifts the risk onto the vendor: the customer pays for "
    "what they consumed last month, so a quiet month costs them nothing and the "
    "revenue line moves with their usage rather than with their renewal date."
)
# A source the current reader stored (extract.py's _parsed_meta).
CURRENT_META = {"v": ARTICLE_READER_VERSION, "source_type": "article", "original_length": 400,
                "cleaned_length": len(ARTICLE_BODY), "condensed": False}
VIDEO_BODY = (
    "In this video I go through the three posting habits that moved my account "
    "from four hundred to eleven thousand followers, and why the second one only "
    "works once you already post consistently."
)


def _state(message: str = "", **extra) -> dict:
    state = {
        "mode": {"name": "Auto", "slug": "auto"},
        "posts": [],
        "archived_posts": [],
        "selected_post_id": None,
        "_turn_message": message,
    }
    state.update(extra)
    return state


async def _collect(state: dict) -> list:
    return [event async for event in link_context_node(FakeCtx(state), None)]


def _route(event):
    return getattr(getattr(event, "actions", None), "route", None)


def _chips(events) -> list[str]:
    names = []
    for event in events:
        content = getattr(event, "content", None)
        if content is not None and getattr(content, "parts", None):
            marker = parse_progress_marker(content.parts[0].text or "")
            if marker:
                names.append(marker)
    return names


def _routed(events, route: str) -> list:
    return [e for e in events if _route(e) == route]


@pytest.mark.asyncio
async def test_thin_link_response_clears_cached_url_and_content(monkeypatch):
    url = "https://example.com/article"
    calls = 0

    async def thin_extract(_url, state):
        nonlocal calls
        calls += 1
        state["_parsed_url"] = url
        state["_parsed_content"] = "thin"
        return {"success": True, "source_type": "web", "cleaned_length": 4}

    monkeypatch.setattr(context_mod, "extract_link_content_impl", thin_extract)
    # A real ADK State, not a dict: it has no pop/del, and a dict double hid
    # the AttributeError that ended a real thin-link turn as "run stopped early".
    delta: dict = {}
    state = State(value=_state(f"Write from {url}"), delta=delta)
    events = await _collect(state)
    failed = _routed(events, "FAIL")
    assert failed
    assert "no readable text" in failed[0].output["link_error"]
    assert not state.get("_parsed_url") and not state.get("_parsed_content")
    assert state["_parsed_fresh"] is False
    # The cleared keys persist as None in the delta, never the stale page.
    assert delta["_parsed_content"] is None and delta["_parsed_url"] is None
    # Next turn (the domain entry resets the turn's failed link): nothing
    # cached, so the link is fetched again rather than skipped.
    state["_link_read_failed"] = None
    assert _routed(await _collect(state), "FAIL")
    assert calls == 2


@pytest.mark.asyncio
async def test_hung_extraction_fails_inside_the_bound(monkeypatch):
    """A page read that never returns ends the turn with the timeout error,
    cancels the extractor, and leaves no half-written source behind."""
    import asyncio
    import time

    url = "https://example.com/hangs"
    cleaned_up = asyncio.Event()

    async def hung_extract(_url, state):
        state["_parsed_url"] = url
        state["_parsed_content"] = "half-written"
        try:
            await asyncio.Event().wait()  # never set: the read never returns
        finally:
            cleaned_up.set()  # the cancel reached the extractor

    monkeypatch.setattr(context_mod, "extract_link_content_impl", hung_extract)
    monkeypatch.setattr(context_mod, "LINK_EXTRACT_TIMEOUT_S", 0.2)
    state = State(value=_state(f"Write from {url}"), delta={})

    started = time.monotonic()
    events = await asyncio.wait_for(_collect(state), timeout=2)
    elapsed = time.monotonic() - started

    failed = _routed(events, "FAIL")
    assert failed and not _routed(events, "PLAN")
    assert failed[0].output["link_error"] == context_mod.LINK_TIMEOUT_ERROR
    assert "took too long" in failed[0].output["link_error"]
    assert elapsed < 1.0
    await asyncio.sleep(0)  # the cancel is delivered on the loop's next step
    assert cleaned_up.is_set()
    assert not state.get("_parsed_url") and not state.get("_parsed_content")
    assert state["_parsed_fresh"] is False


@pytest.mark.asyncio
async def test_extraction_that_ignores_cancellation_does_not_hold_the_turn(monkeypatch):
    """An extractor that swallows its cancel never holds the turn past the bound."""
    import asyncio

    release = asyncio.Event()
    tasks = []

    async def stubborn_extract(_url, _state):
        tasks.append(asyncio.current_task())
        while not release.is_set():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                continue  # swallows the cancel, as a stuck close would
        return {"success": False}

    monkeypatch.setattr(context_mod, "extract_link_content_impl", stubborn_extract)
    monkeypatch.setattr(context_mod, "LINK_EXTRACT_TIMEOUT_S", 0.1)
    events = await asyncio.wait_for(_collect(_state("Write from https://example.com/x")), timeout=2)
    assert _routed(events, "FAIL")[0].output["link_error"] == context_mod.LINK_TIMEOUT_ERROR
    release.set()
    for task in tasks:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.fixture()
def extractor(monkeypatch):
    """Replace the real link extractor with a scripted, recording stub.

    Default script: never called. A test that expects extraction sets
    ``extractor.result`` (and optionally ``extractor.writes`` — the state keys
    the real extractor would have populated).
    """

    class _Extractor:
        def __init__(self):
            self.calls: list[dict] = []
            self.result: dict | None = None
            self.writes: dict = {}

        async def __call__(self, url, state):
            self.calls.append({"url": url, "state": state})
            if self.result is None:
                raise AssertionError(
                    f"extract_link_content_impl must NOT have been called (url={url!r})"
                )
            state.update(self.writes)
            return self.result

    stub = _Extractor()
    monkeypatch.setattr(context_mod, "extract_link_content_impl", stub)
    return stub


class TestFindUrl:
    @pytest.mark.parametrize(
        "message,expected",
        [
            ("no link here", ""),
            ("see https://a.io/x please", "https://a.io/x"),
            ("read http://a.io/x.", "http://a.io/x"),
            ("(https://a.io/x)", "https://a.io/x"),
            ("first https://a.io/1 then https://a.io/2", "https://a.io/1"),
            ("", ""),
            # Balanced parentheses are part of the path ...
            (
                "read https://en.wikipedia.org/wiki/Bun_(software)",
                "https://en.wikipedia.org/wiki/Bun_(software)",
            ),
            (
                "read https://en.wikipedia.org/wiki/Bun_(software).",
                "https://en.wikipedia.org/wiki/Bun_(software)",
            ),
            (
                "(see https://en.wikipedia.org/wiki/Bun_(software))",
                "https://en.wikipedia.org/wiki/Bun_(software)",
            ),
            # ... a ')' closing the prose around the link is not.
            ("(see https://example.com/a)", "https://example.com/a"),
            ("(see https://example.com/a).", "https://example.com/a"),
            ("(https://example.com/a)and more", "https://example.com/a"),
            ("https://example.com/a?b=1!", "https://example.com/a?b=1"),
            # Typed without a scheme: a path or www. makes it a link, as https://.
            ("Write a post about our changelog: quillpike.app/changelog", "https://quillpike.app/changelog"),
            ("our podcast episode: quietdesk.fm/42.", "https://quietdesk.fm/42"),
            ("read www.example.com", "https://www.example.com"),
            ("first quillpike.app/a then https://b.io/x", "https://quillpike.app/a"),
            ("first https://b.io/x then quillpike.app/a", "https://b.io/x"),
            # ... a Unicode ellipsis stays on it (unfinished_link refuses it) ...
            ("thread: youtube.com/watch?v=\u2026", "https://youtube.com/watch?v=\u2026"),
            ("thread: https://a.io/\u2026/x.", "https://a.io/\u2026/x"),
            ("thread: https://a.io/.../x", "https://a.io/.../x"),
            # ... a trailing ASCII "..." is prose, stripped.
            ("thread: https://youtube.com/watch?v=...", "https://youtube.com/watch?v="),
            ("Write about example.com/a... please", "https://example.com/a"),
            ("https://a.io/post...", "https://a.io/post"),
            ("see https://a.io/post...!", "https://a.io/post"),
            ("(see example.com/a...)", "https://example.com/a"),
            # ... and words with a dot are never links.
            ("Write a post about why I moved from Node.js to Bun", ""),
            ("Next.js, file.txt, e.g. this, v3.11.2, a@b.com and a@b.com/x", ""),
            ("Claude.ai and Bun.sh are great", ""),
        ],
    )
    def test_first_url_wins_and_trailing_punctuation_is_stripped(
        self, message, expected
    ):
        assert find_url(message) == expected


class TestUnfinishedLink:
    async def test_a_placeholder_link_fails_at_once_with_no_fetch(self, extractor):
        """g08's "youtube.com/watch?v=\u2026" ran five writers into "Failed: the AI model kept
        returning empty content": it is never fetched and asks for the whole link."""
        state = _state("Turn my YouTube video into a 5-post thread: youtube.com/watch?v=\u2026")

        events = await _collect(state)

        assert extractor.calls == []
        assert _chips(events) == []
        assert _routed(events, "FAIL")[0].output["link_error"] == context_mod.UNFINISHED_LINK_ERROR
        assert state[link_prefetch.LINK_READ_FAILED_KEY]["reason"] == "unfinished"

    def test_an_unfinished_link_starts_no_prefetch(self):
        state = _state("youtube.com/watch?v=...")
        link_prefetch.start_link_prefetch(FakeCtx(state))
        assert not link_prefetch._PENDING

    async def test_a_link_followed_by_prose_dots_is_fetched(self, extractor):
        """"Write about example.com/a... please" read the dots as a placeholder:
        a trailing "..." is prose, the link before it is fetched."""
        state = _state("Write about example.com/a... please")
        extractor.result = {"success": True, "source_type": "article"}
        extractor.writes = {"_parsed_content": ARTICLE_BODY, "_parsed_url": "https://example.com/a"}

        await _collect(state)

        assert [c["url"] for c in extractor.calls] == ["https://example.com/a"]
        assert (state.get(link_prefetch.LINK_READ_FAILED_KEY) or {}).get("reason") != "unfinished"


class TestNoLink:
    async def test_plain_message_never_calls_the_extractor(self, extractor):
        """Routers craft inputs full of stray URLs; the node reads only
        `_turn_message`, so a plain turn must cost zero external calls."""
        events = await _collect(_state("write me something"))

        assert extractor.calls == []
        assert len(events) == 1
        assert _route(events[0]) == "PLAN"
        assert "Link status: No extracted link content." in events[0].output
        assert events[0].output.rstrip().endswith("User message:\nwrite me something")


class TestExtraction:
    async def test_short_readable_x_post_reaches_planner(self, extractor):
        body = "A short post can make one clear point without padding it with irrelevant context."
        assert 80 <= len(body) < MIN_LINK_CONTENT_CHARS
        content = f"Tweet:\n\n{body}"
        extractor.result = {"success": True, "source_type": "twitter", "cleaned_length": len(content)}
        extractor.writes = {"_parsed_content": content, "_parsed_url": "https://x.com/me/status/123"}

        events = await _collect(_state("Write about https://x.com/me/status/123"))

        assert _routed(events, "FAIL") == []
        assert len(_routed(events, "PLAN")) == 1

    async def test_failed_x_fetch_offers_the_paste_text_path(self, extractor):
        extractor.result = {"success": False, "error": "Failed to fetch tweet"}
        events = await _collect(_state("Write about https://x.com/me/status/123"))

        assert _routed(events, "PLAN") == []
        error = _routed(events, "FAIL")[0].output["link_error"]
        assert "Failed to fetch tweet" in error
        assert "Paste the tweet text" in error

    async def test_the_url_alone_is_extracted_and_chipped(self, extractor):
        """The chip must be yielded BEFORE the (slow) fetch or the FE shows a
        frozen turn; the extractor gets the URL and never the user's words (
        a cleaner given them wrote the user's post instead of condensing the source)."""
        extractor.result = {
            "success": True, "source_type": "article", "cleaned_length": len(ARTICLE_BODY),
        }
        extractor.writes = {"_parsed_content": ARTICLE_BODY, "_parsed_url": "https://a.io/x"}
        state = _state("summarize https://a.io/x please")

        events = await _collect(state)

        assert _chips(events)[0] == "extract_link_content"
        assert extractor.calls[0]["url"] == "https://a.io/x"
        assert _route(events[-1]) == "PLAN"
        assert "Extracted source content IS available (from https://a.io/x" in events[-1].output
        # Extracted THIS turn, so the planner is told to treat it as this turn's
        # source rather than as something carried over.
        assert state["_parsed_fresh"] is True
        # The content itself is deliberately withheld from the planner (audit
        # M24) — it reaches the writer instead, where it cannot steer a
        # control field like archive_first.
        assert "usage-based pricing" not in events[-1].output.lower()

    async def test_success_records_the_enrichment_marker(self, extractor):
        """`external_apis` is metadata only — the run is still ONE generation —
        but it is what surfaces "enriched" on the request record."""
        extractor.result = {"success": True, "source_type": "youtube_video"}
        extractor.writes = {"_parsed_content": VIDEO_BODY, "_parsed_url": "https://a.io/x"}
        state = _state("https://a.io/x")

        await _collect(state)

        assert state["external_apis"] == ["youtube"]

    async def test_too_thin_content_routes_fail_instead_of_planning(self, extractor):
        """A "successful" extraction with nothing readable in it is WORSE than a
        failed one, and used to route PLAN.

        The page is behind a login, or is an image, or is a video with nothing to
        read — the extractor returns success and a sentence of boilerplate.
        The pipeline stayed in FROM_LINK, the writer was handed a brief about an
        article nobody had read, and the user got confident claims invented from
        the model's own priors. Under MIN_LINK_CONTENT_CHARS it is a failure, and
        the error names the likely cause and asks for the text.
        """
        boilerplate = "Sign in to continue."
        assert len(boilerplate) < MIN_LINK_CONTENT_CHARS
        extractor.result = {"success": True, "source_type": "article", "cleaned_length": 20}
        extractor.writes = {"_parsed_content": boilerplate, "_parsed_url": "https://a.io/x"}
        state = _state("write about https://a.io/x")

        events = await _collect(state)

        assert _routed(events, "PLAN") == []
        fail_events = _routed(events, "FAIL")
        assert len(fail_events) == 1
        error = fail_events[0].output["link_error"]
        assert error.startswith("I could open https://a.io/x but there was no readable text")
        assert "Paste the text" in error
        # No enrichment marker: nothing usable came back, so nothing is billed
        # as an enriched turn.
        assert "external_apis" not in state

    async def test_failure_routes_fail_and_never_reaches_the_planner(self, extractor):
        """Falling through to PLAN here would make the model invent content for
        a link it never read. There is deliberately no web-search fallback."""
        extractor.result = {"success": False, "error": "Paywalled"}
        state = _state("summarize https://a.io/x")

        events = await _collect(state)

        assert _routed(events, "PLAN") == []
        fail_events = _routed(events, "FAIL")
        assert len(fail_events) == 1
        assert fail_events[0].output == {"link_error": "Paywalled"}
        assert "external_apis" not in state

    async def test_failure_without_a_reason_uses_the_default_wording(self, extractor):
        extractor.result = {"success": False}
        events = await _collect(_state("https://a.io/x"))

        assert _routed(events, "FAIL")[0].output == {
            "link_error": "Could not extract content from the link."
        }


class TestFeedItemFallback:
    """A feed item's article that cannot be opened (a private address, a paywall, a
    bot block, a page with no text, a hang): its turn writes from the item's own
    title and summary, which the feed wrote into the session.
    The SSRF guard itself is unchanged: the article is still never fetched."""

    FEED = {"_feed_item": {
        "title": "Local router firmware 2.0 ships",
        "summary": "Faster Wi-Fi roaming and a new guest network page.",
        "url": "http://192.168.1.10/news/firmware",
    }}

    @pytest.mark.parametrize("result,writes", [
        ({"success": False, "error": "I can't open links to private or local addresses."}, {}),
        ({"success": True, "source_type": "article"}, {"_parsed_content": "Subscribe to read."}),
    ])
    async def test_an_unreadable_article_plans_from_the_feed_item(self, extractor, result, writes):
        extractor.result, extractor.writes = result, writes
        state = _state(
            "Write one post. Title: Local router firmware 2.0 ships\nLink: http://192.168.1.10/news/firmware",
            **self.FEED,
        )

        events = await _collect(state)

        assert _routed(events, "FAIL") == []
        assert len(_routed(events, "PLAN")) == 1
        assert "Local router firmware 2.0 ships" in state["_parsed_content"]
        assert "guest network page" in state["_parsed_content"]
        assert state["_parsed_url"] == "http://192.168.1.10/news/firmware"
        assert state["_parsed_fresh"] is True
        assert state["_parsed_meta"]["source_type"] == "feed_item"
        assert "external_apis" not in state  # nothing external was read

    async def test_a_hung_article_plans_from_the_feed_item(self, monkeypatch):
        import asyncio

        async def hung_extract(url, state):
            await asyncio.sleep(30)

        monkeypatch.setattr(context_mod, "extract_link_content_impl", hung_extract)
        monkeypatch.setattr(context_mod, "LINK_EXTRACT_TIMEOUT_S", 0.1)
        state = _state("Link: http://192.168.1.10/news/firmware", **self.FEED)

        events = await _collect(state)

        assert _routed(events, "FAIL") == [] and len(_routed(events, "PLAN")) == 1
        assert "Local router firmware 2.0 ships" in state["_parsed_content"]

    async def test_another_link_in_a_feed_session_still_fails(self, extractor):
        extractor.result = {"success": False, "error": "Paywalled"}
        state = _state("now from https://a.io/x", **self.FEED)

        events = await _collect(state)

        assert _routed(events, "FAIL")[0].output == {"link_error": "Paywalled"}

    async def test_a_feed_item_with_no_text_still_fails(self, extractor):
        extractor.result = {"success": False, "error": "Paywalled"}
        state = _state(
            "Link: http://192.168.1.10/news/firmware",
            _feed_item={"title": "", "summary": " ", "url": "http://192.168.1.10/news/firmware"},
        )

        events = await _collect(state)

        assert _routed(events, "FAIL")[0].output == {"link_error": "Paywalled"}


class TestExtractionCache:
    async def test_stale_article_is_read_again_and_cleared_if_read_fails(self, extractor):
        url = "https://a.io/x"
        state = _state(f"Write from {url}", _parsed_url=url, _parsed_content=ARTICLE_BODY,
                       _parsed_meta={**CURRENT_META, "v": 2})
        extractor.result = {"success": False, "error": "Unavailable"}

        events = await _collect(state)

        assert [call["url"] for call in extractor.calls] == [url]
        assert _routed(events, "FAIL")
        assert not state.get("_parsed_content") and not state.get("_parsed_meta")

    async def test_same_url_already_parsed_is_not_refetched(self, extractor):
        """Turn 2 of "now make it shorter" must not pay for the link again —
        and must still hand the planner the cached content, marked as THIS
        turn's source. Re-using the cache for the URL the user just sent sets
        `_parsed_fresh` exactly as a live extraction does; a follow-up on the
        same link is not "carried over from an earlier turn"."""
        state = _state(
            "https://a.io/x make it punchier",
            _parsed_url="https://a.io/x",
            _parsed_content=ARTICLE_BODY,
            _parsed_meta=CURRENT_META,
        )

        events = await _collect(state)

        assert extractor.calls == []
        assert _chips(events) == []
        assert len(events) == 1
        assert _route(events[0]) == "PLAN"
        assert state["_parsed_fresh"] is True
        assert "Extracted source content IS available (from https://a.io/x" in events[0].output
        assert ARTICLE_BODY not in events[0].output  # marker only, never the text

    async def test_a_cached_link_is_no_longer_counted_as_enrichment(self, extractor):
        """`external_apis` is per-turn metadata reset by domain_entry_node; it
        answers "did THIS turn call an external API". A cached link makes zero
        external calls, so re-marking it would report enrichment on the request
        record for a turn that never left the process."""
        state = _state(
            "https://a.io/x now shorter",
            _parsed_url="https://a.io/x",
            _parsed_content="cached body",
            _parsed_meta=CURRENT_META,
        )

        await _collect(state)

        assert extractor.calls == []
        assert "external_apis" not in state

    async def test_a_different_url_invalidates_the_cache(self, extractor):
        extractor.result = {"success": True, "source_type": "article"}
        extractor.writes = {"_parsed_content": ARTICLE_BODY, "_parsed_url": "https://a.io/2"}
        state = _state(
            "https://a.io/2",
            _parsed_url="https://a.io/1",
            _parsed_content="an older article about something else entirely",
        )

        events = await _collect(state)

        assert [c["url"] for c in extractor.calls] == ["https://a.io/2"]
        assert "https://a.io/2" in events[-1].output
        assert ARTICLE_BODY not in events[-1].output

    async def test_same_url_stored_by_an_older_reader_is_refetched(self, extractor):
        """A re-pasted link whose stored text has no current reader stamp
        (an old chat's cleaner kept 4 of 10 items) is read again, meta and all."""
        extractor.result = {"success": True, "source_type": "article"}
        extractor.writes = {"_parsed_content": ARTICLE_BODY, "_parsed_url": "https://a.io/x",
                            "_parsed_meta": CURRENT_META}
        state = _state("https://a.io/x again", _parsed_url="https://a.io/x",
                       _parsed_content="Post 1 of 3: the first four items")

        events = await _collect(state)

        assert len(extractor.calls) == 1 and _chips(events) == ["extract_link_content"]
        assert state["_parsed_content"] == ARTICLE_BODY and state["_parsed_meta"] == CURRENT_META
        assert state["_parsed_fresh"] is True

    async def test_a_carried_source_stored_by_an_older_reader_is_read_again(self, extractor):
        """A follow-up with no link ("two more from it") re-reads an old chat's
        source once, and it stays an earlier turn's source (`_parsed_fresh` unset)."""
        extractor.result = {"success": True, "source_type": "article"}
        extractor.writes = {"_parsed_content": ARTICLE_BODY, "_parsed_url": "https://a.io/x",
                            "_parsed_meta": CURRENT_META}
        state = _state("two more from it", _parsed_url="https://a.io/x", _parsed_content="old cut")

        events = await _collect(state)

        assert [c["url"] for c in extractor.calls] == ["https://a.io/x"]
        assert state["_parsed_content"] == ARTICLE_BODY and not state.get("_parsed_fresh")
        assert "extracted in an EARLIER turn" in events[-1].output
        # Read once: the next turn finds it current.
        await _collect(state)
        assert len(extractor.calls) == 1

    async def test_same_url_with_no_cached_content_is_refetched(self, extractor):
        """`_parsed_url` alone is not proof of a successful extraction."""
        extractor.result = {"success": True, "source_type": "article"}
        extractor.writes = {"_parsed_content": ARTICLE_BODY, "_parsed_url": "https://a.io/x"}
        state = _state("https://a.io/x", _parsed_url="https://a.io/x", _parsed_content="")

        await _collect(state)

        assert len(extractor.calls) == 1


class TestPlannerPayload:
    async def test_fresh_content_is_reported_by_size_but_never_shown(self, extractor):
        """Renamed and inverted 2026-07-28.

        This used to be ``test_long_content_is_previewed_but_the_real_size_is_reported``
        and asserted a 1500-char preview reached the planner. The planner's output
        includes ``archive_first``, which can destroy every post in the session,
        so pasting attacker-controlled page text into its input was a direct path
        from "user shared a link" to "the model was told to wipe the session".

        It never needed the text — it is explicitly instructed not to copy source
        content into ``brief`` — only the fact that some exists. The writer still
        receives the full content downstream, where there is no control field to
        reach.
        """
        state = _state(
            "nothing here",
            _parsed_content="Q" * 5000,
            _parsed_url="https://a.io/1",
            _parsed_fresh=True,
            _parsed_meta=CURRENT_META,
        )

        events = await _collect(state)
        payload = events[0].output

        assert "Extracted source content IS available (from https://a.io/1" in payload
        assert "5000 chars" in payload
        assert "Q" not in payload

    async def test_content_from_an_earlier_turn_is_labelled_as_carried_over(
        self, extractor
    ):
        """Same cached content, opposite instruction — keyed on `_parsed_fresh`.

        `domain_entry_node` clears the flag at the top of every turn and
        `link_context_node` sets it only when THIS turn extracted (or re-used the
        cache for the URL this turn's message contains). Link content is
        deliberately not cleared, because "two more from that article" is a real
        follow-up — but without the label an unrelated new topic silently
        inherited a page the user had stopped talking about three turns ago and
        came back as another post about it. The size marker is gone on this path:
        the planner is being asked whether the source still applies, not told to
        use it.
        """
        state = _state("what about pricing?", _parsed_content="Q" * 5000, _parsed_url="https://a.io/1",
                       _parsed_meta=CURRENT_META)

        payload = (await _collect(state))[0].output

        assert (
            "Content from https://a.io/1 was extracted in an EARLIER turn, not this one."
            in payload
        )
        assert (
            "Use sub_mode=FROM_LINK ONLY if the user is clearly still talking about "
            "that source; otherwise ignore it completely." in payload
        )
        assert "Extracted source content IS available" not in payload
        assert "Q" not in payload

    async def test_selected_post_note_and_full_text(self, extractor):
        """A targeted recreate must see the EXACT current text of the selected
        post (the user may have edited it in the UI), not the 150-char preview
        the routing summaries use."""
        long_text = "L" * 400
        state = _state(
            "make a completely different version",
            posts=[{"id": "p1", "post": long_text, "model": "sonnet"}],
            selected_post_id="p1",
        )

        payload = (await _collect(state))[0].output

        assert "SELECTED POST ID: p1" in payload
        assert "for regenerate/recreate on selected" in payload
        assert "archive_first=selected + count=1" in payload
        assert long_text in payload

    async def test_no_selection_omits_the_note(self, extractor):
        payload = (await _collect(_state("hi", posts=[{"id": "p1", "post": "b"}])))[0].output
        assert "SELECTED POST ID" not in payload
        assert "Session config:" in payload
        assert "Recent conversation:\n(no prior conversation)" in payload


class TestMarkerForSourceType:
    @pytest.mark.parametrize(
        "source_type,expected",
        [
            ("youtube_video", "youtube"),
            ("twitter", "social_link"),
            ("threads", "social_link"),
            ("linkedin", "social_link"),
            ("article", "web_page"),
            (None, "web_page"),
            ("weird", "web_page"),
            ("", "web_page"),
        ],
    )
    def test_marker_map(self, source_type, expected):
        assert marker_for_source_type(source_type) == expected


class TestUsageState:
    """These helpers run from tools and nodes that may hold a half-built state;
    an exception here would kill the whole turn for pure metadata."""

    def test_none_state_is_a_noop(self):
        add_external_api(None, "web_page")
        mark_noop(None)

    def test_empty_name_is_ignored(self):
        state: dict = {}
        add_external_api(state, "")
        assert state == {}

    def test_names_are_deduped_in_insertion_order(self):
        state: dict = {}
        add_external_api(state, "web_page")
        add_external_api(state, "youtube")
        add_external_api(state, "web_page")
        assert state["external_apis"] == ["web_page", "youtube"]

    @pytest.mark.parametrize("existing", ["web_page", 5, None, {"a": 1}])
    def test_a_non_list_value_is_replaced_with_a_clean_list(self, existing):
        state = {"external_apis": existing}
        add_external_api(state, "youtube")
        assert state["external_apis"] == ["youtube"]

    def test_mark_noop_sets_the_billing_flag(self):
        state: dict = {}
        mark_noop(state)
        assert state["_noop"] is True
