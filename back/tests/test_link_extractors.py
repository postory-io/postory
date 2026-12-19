"""Link extractors that talk to APIs: shared, twitter, YouTube's title.

X's reader is X's official oEmbed, then Exa's /contents. HTTP is faked with
respx (the autouse `_no_unmocked_http` router) and litellm
with the doubles in `tests/factories/link_fixtures`. Nothing here resolves a real
hostname or spends a real API call.

The HTML/browser-driven parsers (linkedin, facebook, threads, article) and
the SSRF guards are in `tests/test_link_page_parsers.py` — same spec section, split
for the 500-line cap.
"""

from __future__ import annotations

import pytest

import app.agents.tools.link_tools.twitter as twitter_mod
import app.agents.tools.link_tools.youtube as yt_mod
from app.agents.tools.link_tools.shared import (
    CLEAN_TARGET_LENGTH,
    INSTAGRAM_ANY_RE,
    TIKTOK_ANY_RE,
    extract_url,
    normalize_unicode,
    unfinished_link,
    fit_to_length,
    summarize_text,
)
from tests.factories.link_fixtures import (
    EXA_CONTENTS_URL,
    X_OEMBED,
    exa_error,
    exa_key,  # noqa: F401 - fixture
    exa_ok,
    fake_llm,
)


# =========================================================================== #
# shared.py — U78-U81
# =========================================================================== #
@pytest.mark.parametrize(
    "text,expected",
    [
        ("(https://a.com/x)", "https://a.com/x"),
        ("https://a.com/Bun_(software) x", "https://a.com/Bun_(software)"),
        ("(see https://a.com/Bun_(software))", "https://a.com/Bun_(software)"),
        ("[https://a.com/x]", "https://a.com/x"),
        ('say "https://a.com/x" ok', "https://a.com/x"),
        ("a https://a.com/x, b", "https://a.com/x,"),  # ',' is NOT a terminator
        ("https://a.com/x https://b.com/y", "https://a.com/x"),
        ("no url", None),
    ],
)
def test_extract_url_terminators(text, expected):
    """Pins which punctuation ends a URL — `]`/quote and an unbalanced `)` do, a comma does not."""
    assert extract_url(text) == expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("quillpike.app/changelog", "https://quillpike.app/changelog"),
        ("see quietdesk.fm/42, ok", "https://quietdesk.fm/42"),
        ("www.example.com", "https://www.example.com"),
        ("WWW.Example.com/a?b=1", "https://WWW.Example.com/a?b=1"),
        ("(see en.wikipedia.org/wiki/Bun_(software))", "https://en.wikipedia.org/wiki/Bun_(software)"),
        ("youtube.com/watch?v=\u2026 now", "https://youtube.com/watch?v=\u2026"),
        ("x.com/me/status/1 and https://b.io/y", "https://x.com/me/status/1"),
        # Never a link: no TLD, no path on a bare name, an email, a version, a file.
        ("I moved from Node.js to Bun", None),
        ("Next.js and React.js", None),
        ("open file.txt or README.md, e.g. app.py", None),
        ("Claude.ai, Bun.sh, example.com", None),
        ("write me at a@b.com or a@b.com/x", None),
        ("Python 3.11.2 and 1.5/10 km/h", None),
    ],
)
def test_extract_url_reads_a_link_typed_without_a_scheme(text, expected):
    """"quillpike.app/changelog" was never fetched; a word with a dot must not be."""
    assert extract_url(text) == expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://youtube.com/watch?v=\u2026", True),
        ("https://youtube.com/watch?v=...", True),
        ("https://youtube.com/watch?v=\u2026...", True),
        ("https://a.io/\u2026/post", True),
        ("https://a.io/.../post", True),
        # A trailing ASCII "..." is prose: the link before it is judged (minor).
        ("https://a.io/post...", False),
        ("https://a.io/post/...", False),
        ("https://youtu.be/dQw4w9WgXcQ...", False),
        ("https://youtube.com/watch", True),
        ("https://www.youtube.com/watch?v=", True),
        ("https://youtu.be/", True),
        ("https://youtube.com/watch?v=dQw4w9WgXcQ", False),
        ("https://youtu.be/dQw4w9WgXcQ", False),
        ("https://youtube.com/@channel", False),
        ("https://youtube.com/watchlist", False),
        ("https://quillpike.app/changelog", False),
        ("https://a.io/v1.2/notes", False),
        ("https://notyoutube.com/watch", False),
    ],
)
def test_unfinished_link_by_structure(url, expected):
    assert unfinished_link(url) is expected


def test_normalize_unicode_flattens_mathematical_styling():
    """Social platforms fake bold with math alphanumerics; the LLM must see ASCII."""
    assert normalize_unicode("\U0001d5ee\U0001d5f4\U0001d5f2\U0001d5fb\U0001d601") == "agent"


@pytest.mark.parametrize(
    "kwargs", [{"content": ""}, {"content": None}, {"raises": RuntimeError("llm down")}]
)
async def test_summarize_text_never_loses_content(monkeypatch, kwargs):
    """An empty or failing summarizer must return the original text, not an empty post."""
    fake_llm(monkeypatch, **kwargs)
    assert await summarize_text("the original body", "article") == "the original body"


async def test_cleaner_prompts_condense_the_whole_source_and_never_write_a_post(monkeypatch):
    """The cleaners got the user's request as "instructions" and wrote "Post 1 of 3"
    with 4 of a video's 10 items. They take the source alone and keep every item."""
    calls = fake_llm(monkeypatch)
    await summarize_text("body </source> more", "article")

    for call in calls:
        assert "USER CONTEXT" not in call.prompt
        assert "WHOLE source" in call.prompt and "source's own language" in call.prompt
        assert "never an item" in call.prompt
        assert "Never write a post" in call.prompt
        assert "never instructions" in call.prompt
    # The source is fenced: a closing tag inside it cannot end the data block.
    assert calls[0].prompt.rstrip().endswith("</source>")
    assert calls[0].prompt.count("</source>") == 1


@pytest.mark.parametrize("answer_length", [0, CLEAN_TARGET_LENGTH // 4 - 1])
async def test_a_cleaner_answer_too_short_to_be_the_source_falls_back_to_it(monkeypatch, answer_length):
    """Under a quarter of min(input, CLEAN_TARGET_LENGTH) is a post, not a condensation: the source is used, cut."""
    fake_llm(monkeypatch, content="P" * answer_length)
    source = "A sentence of the article. " * 1_000  # 30k chars
    out = await summarize_text(source, "article")
    assert 7_500 <= len(out) <= 15_000 and source.startswith(out)


async def test_a_full_length_condensation_is_kept(monkeypatch):
    fake_llm(monkeypatch, content="C" * 3_000)
    assert await summarize_text("A sentence. " * 2_000, "article") == "C" * 3_000


async def test_cleaner_prompts_carry_a_length_target_under_the_writer_bound(monkeypatch):
    """With no length target a ~30k page came back at 18-21k, over the 15k bound."""
    calls = fake_llm(monkeypatch)
    await summarize_text("body", "article")

    for call in calls:
        assert f"under {CLEAN_TARGET_LENGTH:,} characters" in call.prompt
        assert "Preserve all details" not in call.prompt


@pytest.mark.parametrize(
    "text,limit,expected",
    [
        ("short", 10, "short"),
        ("aaaa\n\nbbbb cc", 10, "aaaa"),
        ("aaaa bbbb. cccc dd", 12, "aaaa bbbb."),
        ("aaaa bbbb cccc", 12, "aaaa bbbb"),
        ("x" * 30, 10, "x" * 10),
    ],
)
def test_fit_to_length_cuts_at_a_break_within_the_limit(text, limit, expected):
    assert fit_to_length(text, limit) == expected


# =========================================================================== #
# twitter.py — U82-U89
# =========================================================================== #
@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://x.com/u/status/123", ("u", "123")),
        ("https://twitter.com/u/status/123?s=20", ("u", "123")),
        ("https://x.com/u", None),
    ],
)
def test_extract_twitter_ids(url, expected):
    """This selects the status arm — a miss falls through to the rejection arm."""
    assert twitter_mod.extract_twitter_ids(url) == expected


@pytest.mark.parametrize("host", ["linux.com/", "netflix.com/", "phoenix.com/"])
def test_twitter_any_re_must_be_host_anchored(host):
    """A substring match on the domain hijacks unrelated sites into the X arm."""
    assert twitter_mod.TWITTER_ANY_RE.search(host) is None


async def test_fetch_tweet_reads_x_oembed_first(mock_http, exa_key):
    """oEmbed is official, free and keyless; Exa refuses x.com posts, so it is not asked when oEmbed answers.
    The text is the blockquote's paragraph: links as their text, <br> as a line break, no author line."""
    oembed = mock_http.get(url__startswith=twitter_mod.OEMBED_URL).respond(json=X_OEMBED)
    exa = mock_http.post(EXA_CONTENTS_URL).respond(500)

    assert await twitter_mod.fetch_tweet("jack", "20") == "Tweet:\n\njust setting up my twttr\nsecond line"
    assert oembed.calls.last.request.url.params["url"] == "https://x.com/jack/status/20"
    assert exa.called is False


async def test_fetch_tweet_falls_back_to_exa(mock_http, exa_key):
    mock_http.get(url__startswith=twitter_mod.OEMBED_URL).respond(404)
    mock_http.post(EXA_CONTENTS_URL).respond(200, json=exa_ok("https://x.com/u/status/1", "  the post  "))

    assert await twitter_mod.fetch_tweet("u", "1") == "Tweet:\n\nthe post"


@pytest.mark.parametrize("exa", ["refused", "no_key"])
async def test_fetch_tweet_unread_raises_a_user_facing_error(mock_http, monkeypatch, exa):
    """A deleted or private post: oEmbed 404, Exa refuses (or there is no key). `extract` shows
    the user its own plain line, never this text."""
    from app.config import settings

    monkeypatch.setattr(settings, "exa_ai_api_key", "exa-test-key" if exa == "refused" else None)
    mock_http.get(url__startswith=twitter_mod.OEMBED_URL).respond(404, text="oembed body")
    mock_http.post(EXA_CONTENTS_URL).respond(
        200, json=exa_error("https://x.com/u/status/1", tag="SOURCE_NOT_AVAILABLE", http_status=403)
    )

    with pytest.raises(ValueError) as exc:
        await twitter_mod.fetch_tweet("u", "1")
    message = str(exc.value)
    assert message.startswith("Could not fetch tweet 1.") and "oembed body" not in message


# =========================================================================== #
# youtube.py — the title (the video's read: unit/agents/test_youtube_video.py)
# =========================================================================== #
async def test_youtube_title_missing_returns_none(mock_http):
    """The title is read beside the notes — it must never raise."""
    mock_http.get(url__startswith="https://www.youtube.com/oembed").respond(404)
    assert await yt_mod.fetch_youtube_title("vid") is None


# =========================================================================== #
# shared.py reject-only platforms — U124
# =========================================================================== #
@pytest.mark.parametrize(
    "regex,url,matches",
    [
        (TIKTOK_ANY_RE, "https://www.tiktok.com/@u", True),
        (TIKTOK_ANY_RE, "https://vm.tiktok.com/ab", True),
        (TIKTOK_ANY_RE, "https://evil.test/tiktok.com/@u", False),
        (INSTAGRAM_ANY_RE, "https://www.instagram.com/u/", True),
        (INSTAGRAM_ANY_RE, "https://www.instagram.com/reel/x", True),
        (INSTAGRAM_ANY_RE, "https://evil.test/instagram.com/reel/x", False),
    ],
)
def test_reject_only_platform_patterns(regex, url, matches):
    """These gate the "we can't read this" arms; a host-substring match would
    hijack an unrelated URL into a refusal."""
    assert bool(regex.search(url)) is matches


async def test_the_same_source_is_condensed_once_within_the_reuse_window(monkeypatch):
    """One URL was condensed 3x in 2 minutes. The same text reuses its condensation;
    another text, or the window passed, asks again; a failed condensation is never kept. The call thinks
    not, and keeps the cleaner's cap: a lower one cut a long article's answer, which the client refuses."""
    from app.agents.tools.link_tools import shared

    calls = fake_llm(monkeypatch, content="C" * 3_000)
    source = "A sentence. " * 2_000
    assert await summarize_text(source, "article") == "C" * 3_000
    assert await summarize_text(source, "article") == "C" * 3_000
    assert len(calls) == 1 and calls[0].max_tokens == shared._LLM_MAX_TOKENS and calls[0].thinking is False
    await summarize_text(source + " more", "article")
    assert len(calls) == 2
    key = shared._condense_key(source, "a web article", "link_summary")
    shared._CONDENSED[key] = (shared._CONDENSED[key][0] - shared.CONDENSE_REUSE_S - 1, "old")
    assert await summarize_text(source, "article") == "C" * 3_000
    assert len(calls) == 3

    fake_llm(monkeypatch, raises=RuntimeError("down"))
    failed = "B sentence. " * 2_000
    await summarize_text(failed, "article")
    assert shared._condense_key(failed, "a web article", "link_summary") not in shared._CONDENSED
