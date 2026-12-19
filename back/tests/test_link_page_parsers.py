"""§15.3.3 (continued) — the page-reading link extractors + the SSRF guards.

LinkedIn and Threads posts are read by Exa's /contents alone; the article by Exa,
else a guarded plain fetch. These tests pin what each takes out of Exa's text, the
user-facing error when nothing is read, and the `assert_safe_url` / `safe_fetch`
guards in front of the article's own fetch.

Split out of `tests/test_link_extractors.py` for the 500-line cap; the API-based
extractors (shared/twitter/youtube) live there.
"""

from __future__ import annotations

import contextlib
import json

import pytest

import app.agents.tools.link_tools.article as article_mod
import app.agents.tools.link_tools.linkedin as li_mod
import app.agents.tools.link_tools.threads as threads_mod
import app.agents.tools.link_tools.shared as shared_mod
from app.agents.tools.link_tools.page_reader import PageText
from tests.factories.link_fixtures import (
    EXA_CONTENTS_URL,
    LINKEDIN_EXA_TEXT,
    LINKEDIN_EXA_TITLE,
    THREADS_EXA_TEXT,
    Recorder,
    exa_error,
    exa_key,  # noqa: F401 - fixture
    exa_ok,
    fake_llm,
    no_exa_key,  # noqa: F401 - fixture
    safe_dns,  # noqa: F401 - fixture
)

LI_URL = "https://www.linkedin.com/posts/user_slug-7123-abc"
THREADS_URL = "https://www.threads.net/@user/post/CxYz"
ARTICLE_URL = "https://blog.example.com/post"


# =========================================================================== #
# linkedin.py — U104-U106
# =========================================================================== #
async def test_linkedin_takes_the_post_out_of_exas_page_text(mock_http, exa_key):
    """The post is the block the title starts, up to the first commenter (an indented block);
    math-bold styling is flattened. Exa is asked for the post's URL itself."""
    exa = mock_http.post(EXA_CONTENTS_URL).respond(
        200, json=exa_ok(LI_URL, LINKEDIN_EXA_TEXT, title=LINKEDIN_EXA_TITLE)
    )

    assert await li_mod.fetch_linkedin_post(LI_URL) == (
        "LinkedIn post:\n\nI wrote a new book with GPT-4. It is called Impromptu. A free PDF: "
        "https://lnkd.in/x\n\nSecond paragraph of the post."
    )
    assert json.loads(exa.calls.last.request.content)["urls"] == [LI_URL]


async def test_linkedin_with_no_title_anchor_keeps_exas_whole_text(mock_http, exa_key):
    mock_http.post(EXA_CONTENTS_URL).respond(200, json=exa_ok(LI_URL, "  Just the post.  ", title="LinkedIn"))

    assert await li_mod.fetch_linkedin_post(LI_URL) == "LinkedIn post:\n\nJust the post."


@pytest.mark.parametrize("exa", ["refused", "no_key"])
async def test_linkedin_unread_raises(mock_http, monkeypatch, exa):
    """A private or deleted post, or no Exa at all: the user is asked to paste it (``extract``)."""
    from app.config import settings

    monkeypatch.setattr(settings, "exa_ai_api_key", "exa-test-key" if exa == "refused" else None)
    mock_http.post(EXA_CONTENTS_URL).respond(200, json=exa_error(LI_URL, tag="CRAWL_NOT_FOUND"))

    with pytest.raises(ValueError, match="private or deleted"):
        await li_mod.fetch_linkedin_post(LI_URL)


# =========================================================================== #
# threads.py — U113-U116
# =========================================================================== #
async def test_threads_takes_exas_lead_block(mock_http, exa_key):
    """Exa's text leads with the post, then the page's sections as headings."""
    mock_http.post(EXA_CONTENTS_URL).respond(200, json=exa_ok(THREADS_URL, THREADS_EXA_TEXT, title="Threads"))

    assert await threads_mod.fetch_threads_post(THREADS_URL) == (
        "Threads post:\n\nThreads now has more than 175M monthly actives. What a year."
    )


async def test_threads_overlong_lead_falls_back_to_the_title(mock_http, exa_key):
    """Threads posts cap at 500 chars, so a 1 500-char lead block is page noise."""
    mock_http.post(EXA_CONTENTS_URL).respond(
        200, json=exa_ok(THREADS_URL, "L" * 1500 + "\n\n# Thread", title="The post from the title.")
    )

    assert await threads_mod.fetch_threads_post(THREADS_URL) == "Threads post:\n\nThe post from the title."


@pytest.mark.parametrize("exa", ["refused", "no_key"])
async def test_threads_unread_raises(mock_http, monkeypatch, exa):
    """The last rung must produce a user-facing reason, not a stack trace."""
    from app.config import settings

    monkeypatch.setattr(settings, "exa_ai_api_key", "exa-test-key" if exa == "refused" else None)
    mock_http.post(EXA_CONTENTS_URL).respond(200, json=exa_error(THREADS_URL, tag="CRAWL_EMPTY_CONTENT"))

    with pytest.raises(ValueError, match="private or deleted"):
        await threads_mod.fetch_threads_post(THREADS_URL)


# =========================================================================== #
# article.py — U117-U121 (the page read itself: tests/unit/agents/test_page_reader.py)
# =========================================================================== #
async def test_article_returns_the_page_text_twice(monkeypatch, safe_dns):
    """Exa and the HTTP fallback both answer cleaned text: raw and cleaned are one."""
    monkeypatch.setattr(
        article_mod, "read_page",
        Recorder(PageText(title="T", text="  The page text.  ", final_url=ARTICLE_URL, source="exa")),
    )

    assert await article_mod.process_article(ARTICLE_URL) == ("The page text.", "The page text.")


async def test_empty_page_text_raises(monkeypatch, safe_dns):
    """`extract` logs this and shows the user its plain page message."""
    monkeypatch.setattr(
        article_mod, "read_page",
        Recorder(PageText(title=None, text="   ", final_url=ARTICLE_URL, source="http")),
    )

    with pytest.raises(ValueError, match="Could not extract any content"):
        await article_mod.process_article(ARTICLE_URL)


# =========================================================================== #
# SSRF — U122-U123
# =========================================================================== #
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "169.254.169.254"])
async def test_article_rejects_private_hosts_before_any_fetch(mock_http, exa_key, host):
    """The guard is one deletable line in front of httpx and Exa (the respx guard
    fails any request these make, Exa's included)."""
    with pytest.raises(ValueError):
        await article_mod.process_article(f"http://{host}/page")
    assert not mock_http.calls


INTERNAL = "http://127.0.0.1:9/latest/meta-data/"


async def test_public_url_redirecting_to_a_private_host_is_re_validated(mock_http, safe_dns, no_exa_key):
    """The initial-hop check is trivially bypassed by a 302 — U123's second half.

    `assert_safe_url` alone sees only the *first* URL, so an attacker registers a
    public host that redirects to 169.254.169.254. The article's plain fetch therefore
    runs with `follow_redirects=False` + `safe_fetch` (per-hop validation).
    """
    internal = mock_http.get(url__startswith="http://127.0.0.1").respond(
        200, text="<p>internal</p>"
    )
    mock_http.get(ARTICLE_URL).respond(302, headers={"location": INTERNAL})

    with contextlib.suppress(Exception):
        await article_mod.process_article(ARTICLE_URL)

    assert internal.called is False, "httpx followed the redirect into a private host"


@pytest.mark.parametrize(
    "pattern,url",
    [
        ("THREADS_POST_RE", "https://attacker.test/threads.net/@a/post/x"),
        ("REDDIT_ANY_RE", "https://attacker.test/reddit.com/r/a/comments/b/"),
        ("LINKEDIN_POST_RE", "https://attacker.test/linkedin.com/posts/a_b-1-c"),
        ("FACEBOOK_ANY_RE", "https://attacker.test/facebook.com/share/p/abc/"),
        ("TIKTOK_ANY_RE", "https://attacker.test/vm.tiktok.com/abc"),
        ("INSTAGRAM_ANY_RE", "https://attacker.test/instagram.com/someone/"),
    ],
)
def test_platform_regexes_must_match_the_host_not_the_path(pattern, url):
    """Routing on a path substring hands an arbitrary host to a platform fetcher — a whole address in the
    query string too."""
    module = {
        "THREADS_POST_RE": threads_mod,
        "REDDIT_ANY_RE": shared_mod,
        "LINKEDIN_POST_RE": li_mod,
        "FACEBOOK_ANY_RE": shared_mod,
        "TIKTOK_ANY_RE": shared_mod,
        "INSTAGRAM_ANY_RE": shared_mod,
    }[pattern]
    assert getattr(module, pattern).search(url) is None
    own = url.removeprefix("https://attacker.test/")
    for hidden in (f"https://attacker.test/?x=https://{own}", f"https://attacker.test/#http://{own}"):
        assert getattr(module, pattern).search(hidden) is None
    for real in (own, f"https://{own}", f"https://www.{own}", f"HTTPS://{own}"):
        assert getattr(module, pattern).search(real)
