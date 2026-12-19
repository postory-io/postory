"""§22 3.2b — GET /api/link-preview: the domain's SSRF sink.

Every unsafe target is a 400 with no request leaving the process; a public URL that
302s to a private one is rejected AT THE HOP; every other upstream failure degrades to
a 200 with a near-empty body. The oEmbed short-circuit and the 30/min limiter are the
other two behaviours pinned here.

is_safe_url does a real `socket.getaddrinfo`, so hostname cases patch it to a fixed
public IP (numeric-literal URLs resolve offline on their own).
"""

from __future__ import annotations

import socket
import uuid

import httpx
import pytest

from tests.factories import auth_headers
from tests.support.assertions import assert_status

PUBLIC_IP = "93.184.216.34"
_REAL_GETADDRINFO = socket.getaddrinfo


def _resolve_public(monkeypatch, *hosts):
    """Make `hosts` resolve to a fixed public IP; everything else uses the real
    resolver, so patching this in cannot disturb anything else."""
    wanted = set(hosts)

    def resolve(name, *args, **kwargs):
        if name in wanted:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC_IP, 0))]
        return _REAL_GETADDRINFO(name, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


_OG_HTML = (
    "<html><head>"
    '<meta property="og:title" content="OG Title">'
    '<meta property="og:description" content="A concise description pulled from the page meta.">'
    '<meta property="og:image" content="https://cdn.example.com/img.png">'
    '<meta property="og:site_name" content="Example Site">'
    "</head><body>hi</body></html>"
)


def test_unauthenticated_request_is_rejected(client):
    """The endpoint is verified-user only."""
    resp = client.get("/api/link-preview", params={"url": f"http://{PUBLIC_IP}/x"})
    assert_status(resp, 401)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/x",
        "http://localhost/x",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "file:///etc/passwd",
        "ftp://x/",
        "",
    ],
)
def test_ssrf_targets_are_blocked_without_any_outbound_request(client, user, mock_http, url):
    """Loopback/link-local/RFC1918/metadata/non-http/empty all 400 with the fixed
    message, and NOTHING leaves the process (the respx router records zero calls)."""
    resp = client.get("/api/link-preview", params={"url": url}, headers=auth_headers(user))

    assert_status(resp, 400)
    assert resp.json()["detail"] == "Invalid or blocked URL"
    assert len(mock_http.calls) == 0


def test_public_url_that_redirects_to_private_is_rejected_at_the_hop(
    client, user, mock_http, monkeypatch
):
    """The initial URL is public; it 302s to loopback. safe_fetch re-validates the
    hop and 400s BEFORE requesting it — following-then-discarding still leaks the GET."""
    start = mock_http.get(f"http://{PUBLIC_IP}/start").respond(
        302, headers={"location": "http://127.0.0.1/"}
    )

    resp = client.get(
        "/api/link-preview",
        params={"url": f"http://{PUBLIC_IP}/start"},
        headers=auth_headers(user),
    )

    assert_status(resp, 400)
    assert start.called
    # The private hop was never requested.
    assert all("127.0.0.1" not in str(c.request.url) for c in mock_http.calls)


def test_full_og_tags_are_extracted(client, user, mock_http):
    """A clean text/html page yields every OG field, description truncated ≤200."""
    mock_http.get(f"http://{PUBLIC_IP}/page").respond(200, html=_OG_HTML)

    resp = client.get(
        "/api/link-preview",
        params={"url": f"http://{PUBLIC_IP}/page"},
        headers=auth_headers(user),
    )

    assert_status(resp, 200)
    body = resp.json()
    assert body["title"] == "OG Title"
    assert body["description"] and len(body["description"]) <= 200
    assert body["image"] == "https://cdn.example.com/img.png"
    assert body["site_name"] == "Example Site"
    assert "google.com/s2/favicons" in body["favicon"]


def test_non_html_content_type_returns_bare_url(client, user, mock_http):
    """A PDF (or any non-HTML) target returns just the url, never an extract.

    The body carries real OG tags so the assertion actually pins the content-type
    guard: only skipping extraction on a non-HTML type keeps title/description None.
    """
    mock_http.get(f"http://{PUBLIC_IP}/doc.pdf").respond(
        200, content=_OG_HTML.encode(), headers={"content-type": "application/pdf"}
    )

    resp = client.get(
        "/api/link-preview",
        params={"url": f"http://{PUBLIC_IP}/doc.pdf"},
        headers=auth_headers(user),
    )

    assert_status(resp, 200)
    body = resp.json()
    assert body["url"].endswith("/doc.pdf")
    assert body["title"] is None
    assert body["description"] is None


@pytest.mark.parametrize("mode", ["http-500", "connect-error"])
def test_upstream_failure_degrades_to_bare_url(client, user, mock_http, mode):
    """Any upstream failure (5xx or a transport error) is a 200 with only the url —
    the client never sees the failure."""
    route = mock_http.get(f"http://{PUBLIC_IP}/page")
    if mode == "http-500":
        route.respond(500, text="boom")
    else:
        route.side_effect = httpx.ConnectError("no route")

    resp = client.get(
        "/api/link-preview",
        params={"url": f"http://{PUBLIC_IP}/page"},
        headers=auth_headers(user),
    )

    assert_status(resp, 200)
    body = resp.json()
    assert body["title"] is None
    assert body["image"] is None


def test_youtube_uses_oembed_and_does_not_scrape_the_page(client, user, mock_http, monkeypatch):
    """A YouTube URL is served from oEmbed only; the watch page itself is never
    fetched, and the thumbnail is oEmbed's own."""
    _resolve_public(monkeypatch, "www.youtube.com", "youtube.com")
    oembed = mock_http.get("https://www.youtube.com/oembed").respond(
        200,
        json={
            "title": "A Video",
            "author_name": "Creator",
            "thumbnail_url": "https://i.ytimg.com/vi/ABC123/hqdefault.jpg",
            "provider_name": "YouTube",
        },
    )

    resp = client.get(
        "/api/link-preview",
        params={"url": "https://www.youtube.com/watch?v=ABC123"},
        headers=auth_headers(user),
    )

    assert_status(resp, 200)
    body = resp.json()
    assert body["title"] == "A Video"
    assert body["description"] == "by Creator"
    assert body["image"] == "https://i.ytimg.com/vi/ABC123/hqdefault.jpg"
    assert oembed.called
    # Only the oEmbed endpoint was touched — the page was not scraped.
    assert all("/oembed" in str(c.request.url) for c in mock_http.calls)


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=ABC123",
    "https://youtu.be/ABC123",
    "https://music.youtube.com/watch?v=ABC123",
    "https://www.youtube-nocookie.com/embed/ABC123",
    "https://www.youtube.com/@creator",
])
def test_youtube_oembed_failure_is_the_bare_preview_never_the_page(client, user, mock_http, monkeypatch, url):
    """When oEmbed fails, a YouTube page's HTML is still never fetched."""
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda host: [PUBLIC_IP])
    mock_http.get("https://www.youtube.com/oembed").respond(500, text="down")

    resp = client.get("/api/link-preview", params={"url": url}, headers=auth_headers(user))

    assert_status(resp, 200)
    assert resp.json()["url"] == url and resp.json()["title"] is None
    assert [str(c.request.url.path) for c in mock_http.calls] == ["/oembed"]


def test_a_shortener_that_ends_on_youtube_is_the_bare_preview(client, user, mock_http, monkeypatch):
    monkeypatch.setattr("app.utils.url_safety._resolve", lambda host: [PUBLIC_IP])
    mock_http.get(url__startswith="https://").respond(302, headers={"location": "https://youtu.be/dQw4w9WgXcQ"})

    resp = client.get("/api/link-preview", params={"url": "https://short.test/a"}, headers=auth_headers(user))

    assert_status(resp, 200)
    assert resp.json()["title"] is None and len(mock_http.calls) == 1


def test_thirty_first_request_in_a_minute_is_rate_limited(client, user, mock_http, rate_limited):
    """`30/minute` — the 31st request from one IP is a 429, proving the limiter is
    wired UNDER the route decorator. Uses a blocked URL so the wall is reached without
    30 real fetches (the limiter counts the request before the body's 400)."""
    burst_ip = f"203.0.113.{uuid.uuid4().hex}"
    headers = {**auth_headers(user), **rate_limited, "X-Real-IP": burst_ip}

    results = [
        client.get("/api/link-preview", params={"url": "http://127.0.0.1/x"}, headers=headers)
        for _ in range(31)
    ]

    assert results[0].status_code == 400
    assert results[30].status_code == 429
    assert "Rate limit exceeded" in results[30].text
    assert len(mock_http.calls) == 0


_REDDIT_URL = "https://www.reddit.com/r/python/comments/abc123/title/"


@pytest.mark.parametrize("answer, title", [
    (httpx.Response(200, json={"title": "Ship it", "author_name": "op", "provider_name": "reddit"}), "Ship it"),
    (httpx.Response(403), None),
])
def test_reddit_preview_is_its_oembed_title_and_never_the_page(
    client, user, mock_http, monkeypatch, answer, title
):
    """Reddit closed its pages to apps: an unmocked page fetch would raise here."""
    _resolve_public(monkeypatch, "www.reddit.com")
    mock_http.get("https://www.reddit.com/oembed").mock(return_value=answer)

    resp = client.get("/api/link-preview", params={"url": _REDDIT_URL}, headers=auth_headers(user))

    assert_status(resp, 200)
    assert resp.json()["title"] == title
    assert len(mock_http.calls) == 1
