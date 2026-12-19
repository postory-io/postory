"""page_reader: a web page as text with no browser.

Exa's /contents first; on no key, an error status, a refused call or no text, one
plain-HTTP fetch under the SSRF guard. Every outbound call is a respx route — the
autouse guard fails any other — so nothing here leaves the process.
"""

from __future__ import annotations

import json

import httpx
import pytest

import app.agents.tools.link_tools.page_reader as reader
from app.agents.tools.link_tools import html_parse
from app.agents.tools.link_tools.extract import PRIVATE_LINK_ERROR, extract_link_content_impl
from app.utils.url_safety import UnsafeUrlError
from tests.factories.link_fixtures import (
    EXA_CONTENTS_URL,
    exa_error,
    exa_key,  # noqa: F401 - fixture
    exa_ok,
    no_exa_key,  # noqa: F401 - fixture
    stub_public_dns,
)

URL = "https://blog.example.com/post"
ARTICLE_HTML = """<html><head><title>Doc title</title>
<meta property="og:title" content="The OG title"></head><body>
<header><nav>Home | About</nav></header>
<div role="dialog" aria-label="Cookies"><p>We use cookies to improve your experience.</p></div>
<article><h1>The headline</h1><p>First paragraph of the article.</p>
<ul><li>one point</li><li>another point</li></ul>
<pre>print("kept whole")
x = 1</pre></article>
<footer><p>Copyright footer</p></footer>
</body></html>"""


@pytest.fixture()
def public_dns(monkeypatch):
    stub_public_dns(monkeypatch)


def _html(route, body: str = ARTICLE_HTML):
    return route.respond(200, text=body, headers={"content-type": "text/html; charset=utf-8"})


async def test_exa_ok_is_the_page(mock_http, public_dns, exa_key):
    exa = mock_http.post(EXA_CONTENTS_URL).respond(200, json=exa_ok(URL, "Headline\n\nBody text.", title="Headline"))
    page_route = mock_http.get(URL)

    page = await reader.read_page(URL)

    assert page == reader.PageText(title="Headline", text="Headline\n\nBody text.", final_url=URL, source="exa")
    assert page_route.called is False
    sent = exa.calls.last.request
    assert sent.headers["x-api-key"] == "exa-test-key"
    assert json.loads(sent.content) == {
        "urls": [URL], "text": {"maxCharacters": 30_000}, "livecrawlTimeout": 15_000,
    }


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(httpx.Response(200, json=exa_error(URL)), id="error-status"),
        pytest.param(httpx.Response(402, json={"error": "credits"}), id="http-402"),
        pytest.param(httpx.Response(429), id="http-429"),
        pytest.param(httpx.Response(503), id="http-503"),
        pytest.param(httpx.Response(200, json=exa_ok(URL, "   ")), id="empty-text"),
        pytest.param(httpx.ReadTimeout("slow"), id="timeout"),
    ],
)
async def test_exa_that_cannot_read_falls_back_to_http(mock_http, public_dns, exa_key, answer):
    exa = mock_http.post(EXA_CONTENTS_URL)
    if isinstance(answer, Exception):
        exa.side_effect = answer
    else:
        exa.return_value = answer
    page_route = _html(mock_http.get(URL))

    page = await reader.read_page(URL)

    assert exa.called and page_route.called
    assert page.source == "http"
    assert page.title == "The OG title"
    assert page.text.startswith("# The headline\n\nFirst paragraph of the article.")


async def test_no_key_never_asks_exa(mock_http, public_dns, no_exa_key):
    exa = mock_http.post(EXA_CONTENTS_URL).respond(500)
    _html(mock_http.get(URL))

    page = await reader.read_page(URL)

    assert exa.called is False
    assert page.source == "http" and page.final_url == URL


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "169.254.169.254", "10.0.0.5"])
async def test_a_private_url_is_refused_before_any_request(mock_http, exa_key, host):
    with pytest.raises(UnsafeUrlError) as exc:
        await reader.read_page(f"http://{host}/admin")

    assert exc.value.private is True
    assert not mock_http.calls  # neither Exa nor the page


async def test_a_redirect_to_a_private_host_is_refused_in_the_fallback(mock_http, monkeypatch, no_exa_key):
    internal_url = "http://metadata.internal.test/latest/"
    monkeypatch.setattr(
        "app.utils.url_safety._resolve",
        lambda host: ["169.254.169.254"] if host == "metadata.internal.test" else ["93.184.216.34"],
    )
    mock_http.get(URL).respond(302, headers={"location": internal_url})
    internal = mock_http.get(internal_url).respond(200, text="AWS_SECRET=leak")

    with pytest.raises(UnsafeUrlError) as exc:
        await reader.read_page(URL)

    assert exc.value.private is True
    assert internal.called is False


async def test_the_extractor_tells_the_user_a_private_redirect_is_refused(mock_http, monkeypatch, no_exa_key):
    """The refusal keeps its plain user message through extract's _fetch_failed."""
    monkeypatch.setattr(
        "app.utils.url_safety._resolve",
        lambda host: ["10.1.2.3"] if host == "intranet.test" else ["93.184.216.34"],
    )
    mock_http.get(URL).respond(302, headers={"location": "http://intranet.test/"})
    state: dict = {}

    result = await extract_link_content_impl(URL, state)

    assert result == {"success": False, "error": PRIVATE_LINK_ERROR}
    assert "_parsed_content" not in state


async def test_a_non_html_fallback_answer_is_no_page(mock_http, public_dns, no_exa_key):
    mock_http.get(URL).respond(200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"})

    with pytest.raises(ValueError, match="Not an HTML page"):
        await reader.read_page(URL)


def test_page_text_drops_chrome_and_keeps_the_article():
    text = html_parse.page_text(html_parse.parse_document(ARTICLE_HTML))

    assert text == (
        "# The headline\n\nFirst paragraph of the article.\n\n- one point\n\n- another point\n\n"
        '```\nprint("kept whole")\nx = 1\n```'
    )
    assert "cookies" not in text and "Home" not in text and "Copyright" not in text


def test_page_text_without_blocks_is_the_collapsed_body():
    doc = html_parse.parse_document("<html><body><div>Just   some\n text</div><script>x()</script></body></html>")

    assert html_parse.page_text(doc) == "Just some text"
    assert html_parse.page_text(None) == ""
