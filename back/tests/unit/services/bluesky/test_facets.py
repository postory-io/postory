"""Bluesky rich-text facets (``app.services.bluesky.facets``).

Bluesky does not linkify server-side: a URL or @mention is inert unless the post
record carries a facet with the exact **UTF-8 byte** range. Get the offset units
wrong (chars vs bytes) and every link past the first non-ASCII glyph points at the
wrong slice of text. Mentions additionally require a live handle→DID resolution
that runs off the event loop and must never let one bad handle sink the whole post.
"""

from __future__ import annotations

import pytest

from app.services.bluesky import facets, identity


def _types(facet_list):
    return [f["features"][0]["$type"] for f in facet_list]


# ── byte offsets ───────────────────────────────────────────────────────────────


def test_extract_facets_indexes_hashtags_in_utf8_bytes_not_chars():
    """'é' is two UTF-8 bytes, so the '#tag' after 'héllo ' starts at byte 7 even
    though it is character index 6 — proving offsets are byte-based."""
    out = facets.extract_facets("héllo #tag")
    assert len(out) == 1
    idx = out[0]["index"]
    assert (idx["byteStart"], idx["byteEnd"]) == (7, 11)
    assert idx["byteStart"] != len("héllo ")  # 6 chars, 7 bytes


# ── _link_facets ───────────────────────────────────────────────────────────────


def test_link_facets_keeps_full_url_verbatim():
    out = facets._link_facets("https://a.com/x?y=1")
    assert len(out) == 1
    assert out[0]["features"][0]["uri"] == "https://a.com/x?y=1"


def test_link_facets_prepends_https_to_bare_domain():
    out = facets._link_facets("example.com")
    assert out[0]["features"][0]["uri"] == "https://example.com"


def test_link_facets_ignores_unknown_tld():
    assert facets._link_facets("foo.zzzz") == []


def test_link_facets_strips_trailing_sentence_period_and_shrinks_range():
    """'see a.com.' — the '.' is punctuation, not part of the link, so it is dropped
    from the uri AND byteEnd shrinks by one so the visible range stays in sync."""
    out = facets._link_facets("see a.com.")
    assert len(out) == 1
    feat = out[0]
    assert feat["features"][0]["uri"] == "https://a.com"
    # 'a.com' spans bytes 4..9; the trailing '.' at byte 9 is excluded.
    assert (feat["index"]["byteStart"], feat["index"]["byteEnd"]) == (4, 9)


def test_link_facets_strips_dangling_close_paren():
    out = facets._link_facets("(a.com)")
    assert out[0]["features"][0]["uri"] == "https://a.com"


# ── _mention_spans ─────────────────────────────────────────────────────────────


def test_mention_spans_span_includes_leading_at():
    spans = facets._mention_spans("@name.bsky.social")
    assert spans == [(0, 17, "name.bsky.social")]


def test_mention_spans_drops_bare_word_without_a_domain():
    assert facets._mention_spans("@nodomain") == []


# ── _dedupe_sorted ─────────────────────────────────────────────────────────────


def test_dedupe_prefers_mention_over_overlapping_hashtag_and_sorts_ascending():
    mention = {
        "index": {"byteStart": 0, "byteEnd": 10},
        "features": [{"$type": "app.bsky.richtext.facet#mention", "did": "did:plc:x"}],
    }
    overlapping_tag = {
        "index": {"byteStart": 5, "byteEnd": 9},
        "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": "over"}],
    }
    later_tag = {
        "index": {"byteStart": 20, "byteEnd": 24},
        "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": "ok"}],
    }

    out = facets._dedupe_sorted([later_tag, overlapping_tag, mention])

    # Overlapping tag loses to the mention; the non-overlapping tag survives.
    assert [f["index"]["byteStart"] for f in out] == [0, 20]
    assert _types(out) == [
        "app.bsky.richtext.facet#mention",
        "app.bsky.richtext.facet#tag",
    ]
    # No two accepted ranges overlap.
    for a, b in zip(out, out[1:]):
        assert a["index"]["byteEnd"] <= b["index"]["byteStart"]


# ── build_facets (async, resolves mentions) ────────────────────────────────────


async def test_build_facets_emits_mention_facet_when_handle_resolves(monkeypatch):
    monkeypatch.setattr(identity, "resolve_handle", lambda h: "did:plc:resolved")

    out = await facets.build_facets("hi @alice.bsky.social")

    mentions = [f for f in out if f["features"][0]["$type"].endswith("#mention")]
    assert len(mentions) == 1
    assert mentions[0]["features"][0]["did"] == "did:plc:resolved"


async def test_build_facets_drops_mention_when_resolver_returns_none_or_raises(
    monkeypatch,
):
    """A mention that will not resolve (None) or whose resolution errors must be
    silently dropped while the other facets in the post survive — one bad handle
    can never fail the whole publish (gather uses return_exceptions=True)."""
    calls = {"n": 0}

    def _resolver(handle):
        calls["n"] += 1
        if calls["n"] == 1:
            return None            # first mention: unresolved
        raise RuntimeError("resolver down")  # second mention: errored

    monkeypatch.setattr(identity, "resolve_handle", _resolver)

    out = await facets.build_facets("see a.com @ghost.bsky.social @dead.bsky.social #tag")

    kinds = _types(out)
    assert "app.bsky.richtext.facet#mention" not in kinds
    # The link and the hashtag are untouched by the mention failures.
    assert "app.bsky.richtext.facet#link" in kinds
    assert "app.bsky.richtext.facet#tag" in kinds


async def test_build_facets_returns_empty_list_when_nothing_matches():
    # Caller checks truthiness before setting record['facets']; [] means "omit".
    assert await facets.build_facets("just some words") == []

