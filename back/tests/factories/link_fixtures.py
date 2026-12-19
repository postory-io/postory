"""Fakes and captured-shape fixtures for `app/agents/tools/link_tools/**`.

Owned by `tests/test_link_router.py`, `tests/test_link_extractors.py` and
`tests/test_link_page_parsers.py`.
Everything the link tools reach for outside their own process lives here: Exa's
`/contents` answers and X's oEmbed (served through respx), litellm and the DNS lookup behind the SSRF guard. Nothing in this module touches the
network — the autouse respx guard would reject it anyway.

The captured blobs are trimmed real shapes: an invented shape would test the fixture
rather than the parser.
"""

from __future__ import annotations

import socket
from types import SimpleNamespace
from typing import Any, Optional

import pytest

__all__ = [
    "EXA_CONTENTS_URL",
    "Recorder",
    "exa_error",
    "exa_key",
    "exa_ok",
    "no_exa_key",
    "safe_dns",
    "LINKEDIN_EXA_TEXT",
    "LINKEDIN_EXA_TITLE",
    "THREADS_EXA_TEXT",
    "X_OEMBED",
    "credits_cover_every_act",
    "fake_llm",
    "stub_public_dns",
    "video_length",
]


class Recorder:
    """Async spy that returns `result` (or raises `raises`) and counts every call.

    Used both as a stub rung ("this rung answers with this") and as a tripwire
    ("this rung must never run", via ``raises=AssertionError(...)``).
    """

    def __init__(self, result: Any = None, raises: Optional[BaseException] = None):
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


# --------------------------------------------------------------------------- #
# Exa /contents (page_reader.read_with_exa)
# --------------------------------------------------------------------------- #
EXA_CONTENTS_URL = "https://api.exa.ai/contents"


def exa_ok(url: str, text: str, *, title: Optional[str] = None, cost: float = 0.001) -> dict:
    """A captured-shape /contents answer for one page Exa read."""
    return {
        "requestId": "req-test",
        "results": [{"id": url, "url": url, "title": title, "author": None, "text": text}],
        "statuses": [{"id": url, "status": "success", "source": "crawled"}],
        "costDollars": {"total": cost, "contents": {"text": cost}},
    }


def exa_error(url: str, *, tag: str = "CRAWL_NOT_FOUND", http_status: int = 404) -> dict:
    """A /contents answer for a page Exa could not read: HTTP 200, an error status."""
    return {
        "requestId": "req-test",
        "results": [],
        "statuses": [{"id": url, "status": "error", "error": {"tag": tag, "httpStatusCode": http_status}}],
        "costDollars": {"total": 0},
    }


@pytest.fixture()
def exa_key(monkeypatch):
    """An Exa key is configured (the call itself is a respx route of the test's)."""
    from app.config import settings

    monkeypatch.setattr(settings, "exa_ai_api_key", "exa-test-key")


@pytest.fixture()
def no_exa_key(monkeypatch):
    """No Exa key: every page read is the plain-HTTP fallback."""
    from app.config import settings

    monkeypatch.setattr(settings, "exa_ai_api_key", None)


# --------------------------------------------------------------------------- #
# litellm
# --------------------------------------------------------------------------- #
def fake_llm(monkeypatch, content: Optional[str] = "SUMMARY", raises: Optional[BaseException] = None) -> list:
    """Make ``get_llm_client()`` answer ``content`` (or raise); returns its recorded calls.

    `shared.summarize_text` goes through `shared.clean_with_llm`, which reads
    `app.services.llm.get_llm_client` at call time, so one patch covers it.
    """
    from app.agents.tools.link_tools import shared
    from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

    monkeypatch.setattr(shared, "_CONDENSED", {})  # no condensation reused across tests
    llm = install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient(content, raises=raises, repeat_last=True)
    )
    return llm.calls


# --------------------------------------------------------------------------- #
# SSRF guard
# --------------------------------------------------------------------------- #
def stub_public_dns(monkeypatch, ip: str = "93.184.216.34") -> None:
    """Make `url_safety`'s resolver answer with a public address, without DNS.

    Only the `socket` reference inside `app.utils.url_safety` is replaced, so the
    guard's own logic (scheme check, blocked-hostname set, private-range test)
    still runs — a test that removes the guard call still fails.
    """
    stub = SimpleNamespace(
        getaddrinfo=lambda host, port, *a, **kw: [(2, 1, 6, "", (ip, 0))],
        gaierror=socket.gaierror,
    )
    monkeypatch.setattr("app.utils.url_safety.socket", stub)


@pytest.fixture()
def safe_dns(monkeypatch):
    """Fixture form of :func:`stub_public_dns` — import it into a test module."""
    stub_public_dns(monkeypatch)


# --------------------------------------------------------------------------- #
# Captured shapes
# --------------------------------------------------------------------------- #
X_OEMBED = {
    "url": "https://x.com/jack/status/20",
    "author_name": "jack",
    "author_url": "https://x.com/jack",
    "html": (
        '<blockquote class="twitter-tweet" data-dnt="true"><p lang="en" dir="ltr">just setting up my '
        '<a href="https://t.co/x">twttr</a><br>second line</p>&mdash; jack (@jack) '
        '<a href="https://x.com/jack/status/20?ref_src=twsrc%5Etfw">March 21, 2006</a></blockquote>\n\n'
    ),
    "type": "rich",
    "provider_name": "X",
    "version": "1.0",
}

# Exa's text of a Threads post page: the post, then the page's own sections as headings.
THREADS_EXA_TEXT = (
    "Threads now has more than 175M monthly actives. What a year.\n\n# Thread\n\nzuck\n\n07/03/24\n\n"
    "Threads now has more than 175M monthly actives. What a year.\n\n© 2026 Log in with username instead"
)

# Exa's title and text of a LinkedIn post page: the title (the post's start, author, comments),
# the author's lines (indented), the post, then each comment under its indented author lines.
LINKEDIN_EXA_TITLE = "I wrote a new book with GPT-4. It is called Impromptu.… | Reid Hoffman | 713 comments"
LINKEDIN_EXA_TEXT = (
    "I wrote a new book with GPT-4. It is called Impromptu.… | Reid Hoffman | 713 comments\n\n \n\n"
    " Reid Hoffman \n\nReid Hoffman is an Influencer\n\n Co-Founder, LinkedIn. \n\n 3y \n\n"
    "I wrote a new book with GPT-4. It is called Impromptu. \U0001d5d4 free PDF: https://lnkd.in/x\n\n"
    "Second paragraph of the post.\n\n"
    " Satya Nadella \n\nChairman and CEO at Microsoft\n\n 3y \n\n"
    "This is fantastic, Reid—the start of a new world, indeed!\n\n Sudeep R G 3y \n\nA commenter's long take."
)


@pytest.fixture(autouse=True)
def video_length(monkeypatch):
    """Every video is ten minutes long (``youtube.readable_seconds``): no count reaches Google."""
    from app.agents.tools.link_tools import youtube

    async def seconds(_video_id):
        return 600

    monkeypatch.setattr(youtube, "readable_seconds", seconds)


@pytest.fixture(autouse=True)
def credits_cover_every_act(monkeypatch):
    """A turn's acts are reserved off a balance in the database (``turn_credits``); none here."""
    from app.services import turn_credits

    monkeypatch.setattr(turn_credits, "_try_reserve", lambda meter, hold_id, *_: turn_credits.Hold(hold_id, meter))
