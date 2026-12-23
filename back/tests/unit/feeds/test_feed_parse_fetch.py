"""Feed parsing (RSS 2.0, RSS 1.0, Atom, malformed, hostile XML) and the
guarded conditional fetch (SSRF refusals, 304, status codes, the dev flag's
production default). No network: DNS and the GET are patched."""

from __future__ import annotations


import httpx
import pytest

from app.config import Settings, settings
from app.services.feeds import fetch as fetch_mod
from app.services.feeds.fetch import FeedFetchError, fetch_feed
from app.services.feeds.parse import FeedParseError, clean_link, entry_hash, parse_feed
from app.utils import url_safety

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel>
  <title>Example Blog</title>
  <link>https://blog.example.com/</link>
  <item>
    <title>Second &amp; newest</title>
    <link>https://blog.example.com/2</link>
    <guid isPermaLink="false">post-2</guid>
    <pubDate>Sat, 14 Nov 2026 10:00:00 GMT</pubDate>
    <description><![CDATA[<p>Hello <b>world</b></p><script>alert(1)</script>]]></description>
  </item>
  <item>
    <title>First</title>
    <link>/1</link>
    <description>Plain summary</description>
  </item>
  <item><title>Bad link</title><link>javascript:alert(1)</link></item>
  <item><title>Twice</title><link>https://blog.example.com/2</link><guid>post-2</guid></item>
</channel>
</rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom Site</title>
  <link rel="self" href="https://atom.example.com/feed.xml"/>
  <link href="https://atom.example.com/"/>
  <entry>
    <id>tag:atom.example.com,2026:1</id>
    <title type="html">An &lt;em&gt;entry&lt;/em&gt;</title>
    <link rel="alternate" href="https://atom.example.com/entry-1"/>
    <updated>2026-11-13T08:30:00Z</updated>
    <summary>Short summary</summary>
  </entry>
</feed>"""

RDF = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
  xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel><title>RDF Site</title><link>https://rdf.example.com/</link></channel>
  <item><title>R1</title><link>https://rdf.example.com/r1</link><dc:date>2026-11-12T00:00:00+02:00</dc:date></item>
</rdf:RDF>"""


def test_rss2_items_titles_links_dates_and_plain_summaries():
    feed = parse_feed(RSS, base_url="https://blog.example.com/feed")
    assert feed.title == "Example Blog" and feed.site_url == "https://blog.example.com/"
    titles = [e.title for e in feed.entries]
    # The javascript: item has no usable link and no guid; the repeated guid is stored once.
    assert titles == ["Second & newest", "First"]
    newest, first = feed.entries
    assert newest.guid == "post-2" and newest.guid_hash == entry_hash("post-2", None)
    assert newest.summary == "Hello world" and "alert" not in newest.summary
    assert newest.published_at.isoformat() == "2026-11-14T10:00:00+00:00"
    assert first.url == "https://blog.example.com/1" and first.guid is None
    assert first.guid_hash == entry_hash(None, "https://blog.example.com/1")


def test_atom_and_rss1():
    atom = parse_feed(ATOM)
    assert atom.title == "Atom Site" and atom.site_url == "https://atom.example.com/"
    (entry,) = atom.entries
    assert entry.title == "An entry" and entry.url == "https://atom.example.com/entry-1"
    assert entry.published_at.isoformat() == "2026-11-13T08:30:00+00:00"
    rdf = parse_feed(RDF)
    assert rdf.title == "RDF Site" and rdf.entries[0].published_at.isoformat() == "2026-11-11T22:00:00+00:00"


def test_an_item_link_loses_its_tracking_params_but_keeps_its_dedupe_key():
    raw = "https://news.example.com/a/1?id=7&at_medium=RSS&at_campaign=rss&utm_source=feed&UTM_Medium=x&fbclid=abc#top"
    body = f"<rss><channel><title>T</title><item><title>A</title><link>{raw.replace('&', '&amp;')}</link></item></channel></rss>"
    (entry,) = parse_feed(body.encode()).entries
    assert entry.url == "https://news.example.com/a/1?id=7#top"
    # Hashed from the link as the feed gave it: an item ingested before the cleaning stays seen.
    assert entry.guid_hash == entry_hash(None, raw)


@pytest.mark.parametrize("url, expected", [
    ("https://a.example/p?utm_source=x&utm_campaign=y", "https://a.example/p"),
    ("https://a.example/p?page=2&gclid=1&mc_cid=2&_hsenc=3", "https://a.example/p?page=2"),
    ("https://a.example/p?q=a+b&ref=home", "https://a.example/p?q=a+b&ref=home"),
    ("https://a.example/p", "https://a.example/p"),
    (None, None),
    ("", ""),
])
def test_clean_link(url, expected):
    assert clean_link(url) == expected


def test_malformed_feed_is_recovered_and_non_feeds_refused():
    broken = b"<rss><channel><title>Broken</title><item><title>Kept</title><link>https://x.example/a</link></item><item><title>Cut"
    feed = parse_feed(broken)
    assert feed.title == "Broken" and [e.title for e in feed.entries][0] == "Kept"
    for body in (b"", b"   ", b"<html><body>Not a feed</body></html>", b"\x00\x01garbage"):
        with pytest.raises(FeedParseError):
            parse_feed(body)


def test_entities_are_never_resolved():
    xxe = b"""<?xml version="1.0"?>
<!DOCTYPE rss [<!ENTITY xxe SYSTEM "file:///etc/passwd"><!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>
<rss><channel><title>&xxe;</title><item><title>&b;</title><link>https://x.example/1</link></item></channel></rss>"""
    feed = parse_feed(xxe)
    assert "root" not in (feed.title or "")
    assert all("aaaaaaaaaa" not in (e.title or "") for e in feed.entries)


# --------------------------------------------------------------------------- #
# fetch
# --------------------------------------------------------------------------- #
@pytest.fixture()
def no_private(monkeypatch):
    monkeypatch.setattr(settings, "feeds_allow_private_targets", False)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.example/f", "https://user:pw@x.example/f", "not a url", ""])
def test_urls_that_are_no_http_feed_are_refused(no_private, url):
    with pytest.raises(FeedFetchError) as exc:
        fetch_feed(url)
    assert exc.value.code == "invalid_url"


@pytest.mark.parametrize("url", ["https://[x.example/f", "https://x.example:feed/f", "https://x.example:99999/f"])
def test_a_mistyped_host_or_port_says_check_the_address(no_private, url):
    with pytest.raises(FeedFetchError) as exc:
        fetch_feed(url)
    assert exc.value.code == "unsafe_url"


@pytest.mark.parametrize(
    "url, address",
    [
        ("http://localhost/feed", None),
        ("http://127.0.0.1/feed", None),
        ("http://intranet.example/feed", "10.0.0.5"),
        ("http://metadata.example/latest", "169.254.169.254"),
    ],
)
def test_private_and_local_targets_are_refused_before_any_connect(no_private, monkeypatch, url, address):
    monkeypatch.setattr(url_safety, "_resolve", lambda host: [address or "127.0.0.1"])

    def no_connect(*a, **kw):  # pragma: no cover - reaching here is the failure
        raise AssertionError("connected")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", no_connect)
    with pytest.raises(FeedFetchError) as exc:
        fetch_feed(url)
    assert exc.value.code == "private_address"


class _Resp:
    def __init__(self, status, body=b"", headers=None):
        self.status_code, self.content, self.headers = status, body, headers or {}


def test_conditional_get_sends_validators_and_a_304_is_unmodified(no_private, monkeypatch):
    seen = {}

    def fake_get(url, **kw):
        seen.update(kw["headers"])
        return _Resp(304)

    monkeypatch.setattr(url_safety, "safe_get_sync", fake_get)
    result = fetch_feed("https://blog.example.com/feed", etag='"v1"', last_modified="Sat, 14 Nov 2026 10:00:00 GMT")
    assert result.modified is False
    assert seen["If-None-Match"] == '"v1"' and seen["If-Modified-Since"].startswith("Sat")


def test_a_200_carries_new_validators_and_other_statuses_are_codes(no_private, monkeypatch):
    monkeypatch.setattr(url_safety, "safe_get_sync", lambda url, **kw: _Resp(200, RSS, {"etag": '"v2"', "last-modified": "x"}))
    ok = fetch_feed("https://blog.example.com/feed")
    assert ok.modified and ok.body == RSS and ok.etag == '"v2"'
    monkeypatch.setattr(url_safety, "safe_get_sync", lambda url, **kw: _Resp(500))
    with pytest.raises(FeedFetchError) as exc:
        fetch_feed("https://blog.example.com/feed")
    assert exc.value.code == "http_status" and exc.value.status == 500


@pytest.mark.parametrize(
    "error, code",
    [
        (url_safety.ResponseTooLargeError("u", fetch_mod.MAX_BYTES), "too_large"),
        (httpx.ReadTimeout("slow"), "timeout"),
        (httpx.ConnectError("refused"), "connect"),
    ],
)
def test_transport_failures_are_codes(no_private, monkeypatch, error, code):
    def boom(url, **kw):
        raise error

    monkeypatch.setattr(url_safety, "safe_get_sync", boom)
    with pytest.raises(FeedFetchError) as exc:
        fetch_feed("https://blog.example.com/feed")
    assert exc.value.code == code


def test_production_never_allows_private_feeds_or_a_stubbed_studio():
    assert Settings.model_fields["feeds_allow_private_targets"].default is False
    assert Settings.model_fields["feeds_stub_studio_turn"].default is False
