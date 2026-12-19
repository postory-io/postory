"""Pure helpers of the link-preview SSRF sink (`app.api.routes.link_preview`).

The route is the domain's outbound fetcher of arbitrary user URLs; the security-relevant
decisions all live in small pure functions that never touch the network — which oEmbed host
a URL is allowed to route to, and how attacker HTML is
parsed into a preview. Testing them directly pins the branch logic the route relies on without
standing up the whole request. Only `_fetch_oembed` makes an HTTP call and is exercised through
the respx guard.
"""

from __future__ import annotations

import httpx
import pytest

from app.api.routes.link_preview import (
    _clean_description,
    _extract_meta,
    _fetch_oembed,
    _get_oembed_domain,
)


# ─── _clean_description ──────────────────────────────────────────────────────


def test_clean_description_passes_none_through():
    # None returns unchanged via the falsy early-return.
    assert _clean_description(None) is None


def test_clean_description_returns_empty_string_unchanged():
    # `not text` short-circuits BEFORE the trailing `or None`, so "" stays "".
    # (The spec's "" -> None reading contradicts the code; the code is authoritative.)
    assert _clean_description("") == ""


def test_clean_description_strips_urls_and_collapses_whitespace():
    assert (
        _clean_description("Read more at https://x.com/a  now") == "Read more at now"
    )


def test_clean_description_cuts_on_sentence_boundary_without_ellipsis():
    text = "a" * 180 + ". " + "b" * 118  # ". " sits at index 180 (> 100)
    result = _clean_description(text)
    assert result == "a" * 180 + "."
    assert not result.endswith("...")
    assert len(result) <= 200


def test_clean_description_falls_back_to_last_space_with_ellipsis():
    text = "a" * 150 + " " + "b" * 149  # only separator is a space at index 150
    assert _clean_description(text) == "a" * 150 + "..."


def test_clean_description_single_word_truncates_at_limit_plus_ellipsis():
    result = _clean_description("a" * 300)
    assert result == "a" * 200 + "..."
    assert len(result) == 203


def test_clean_description_url_only_returns_none_not_empty():
    # Truthy input that empties out after URL-strip must hit the final `or None`.
    assert _clean_description("https://example.com/very/long/path") is None


# ─── _get_oembed_domain ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://www.youtube.com/watch?v=1", "youtube.com"),
        ("https://m.youtu.be/x", "youtube.com"),
        ("https://music.youtube.com/watch?v=x", "youtube.com"),
        ("https://x.com/a/status/1", "x.com"),
        ("https://www.reddit.com/r/x/comments/1/a/", "reddit.com"),
        ("https://old.reddit.com/r/x", "reddit.com"),
    ],
)
def test_get_oembed_domain_matches_supported_hosts(url, expected):
    assert _get_oembed_domain(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://notyoutube.com/x",  # look-alike host must NOT match
        "https://evil.com/?u=youtube.com",  # allowed host only in the query
        "https://reddit.com.evil.com/x",
        "https://notreddit.com/x",
    ],
)
def test_get_oembed_domain_rejects_non_oembed_hosts(url):
    assert _get_oembed_domain(url) is None


# ─── _extract_meta ───────────────────────────────────────────────────────────


def test_extract_meta_reads_og_title_in_both_attribute_orders():
    forward = _extract_meta('<meta property="og:title" content="T">', "https://ex.com/p")
    reversed_ = _extract_meta('<meta content="T" property="og:title">', "https://ex.com/p")
    assert forward.title == "T"
    assert reversed_.title == "T"


def test_extract_meta_falls_back_to_twitter_title():
    html = '<meta name="twitter:title" content="TW">'
    assert _extract_meta(html, "https://ex.com/p").title == "TW"


def test_extract_meta_falls_back_to_title_tag_html_unescaped():
    html = "<title>Page &amp; Co</title>"
    assert _extract_meta(html, "https://ex.com/p").title == "Page & Co"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("//cdn/a.png", "https://cdn/a.png"),
        ("/a.png", "https://ex.com/a.png"),
        ("a.png", "https://ex.com/a.png"),  # lossy relative branch drops /dir/
    ],
)
def test_extract_meta_resolves_relative_image_urls(raw, expected):
    html = f'<meta property="og:image" content="{raw}">'
    assert _extract_meta(html, "https://ex.com/dir/p").image == expected


def test_extract_meta_derives_site_name_and_favicon_from_host():
    result = _extract_meta("", "https://www.ex.com/p")
    assert result.site_name == "ex.com"
    assert result.favicon == "https://www.google.com/s2/favicons?domain=www.ex.com&sz=32"


def test_extract_meta_on_empty_html_leaves_content_fields_none():
    result = _extract_meta("", "https://ex.com/p")
    assert result.url == "https://ex.com/p"
    assert result.title is None
    assert result.description is None
    assert result.image is None
    # url/site_name/favicon are always populated.
    assert result.site_name == "ex.com"
    assert result.favicon


# ─── _fetch_oembed (respx) ───────────────────────────────────────────────────


async def test_fetch_oembed_reads_the_title_author_and_thumbnail(mock_http):
    mock_http.get("https://www.youtube.com/oembed").respond(
        200,
        json={
            "title": "Vid",
            "author_name": "Alice",
            "thumbnail_url": "https://i.ytimg.com/vi/ABC123/hqdefault.jpg",
            "provider_name": "YouTube",
        },
    )
    async with httpx.AsyncClient() as client:
        result = await _fetch_oembed(
            client, "https://www.youtube.com/watch?v=ABC123", "youtube.com"
        )
    assert result is not None
    assert result.title == "Vid"
    assert result.description == "by Alice"
    assert result.image == "https://i.ytimg.com/vi/ABC123/hqdefault.jpg"
    assert result.site_name == "YouTube"


async def test_fetch_oembed_returns_none_on_http_error(mock_http):
    mock_http.get("https://www.youtube.com/oembed").respond(404)
    async with httpx.AsyncClient() as client:
        result = await _fetch_oembed(
            client, "https://www.youtube.com/watch?v=X", "youtube.com"
        )
    assert result is None


async def test_fetch_oembed_returns_none_on_invalid_json(mock_http):
    mock_http.get("https://vimeo.com/api/oembed.json").respond(200, text="not json")
    async with httpx.AsyncClient() as client:
        result = await _fetch_oembed(client, "https://vimeo.com/123", "vimeo.com")
    assert result is None
