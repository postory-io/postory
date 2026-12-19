"""The OG extractors must be linear, and must still extract.

`GET /api/link-preview` used to build its metadata with regexes shaped like
``<meta[^>]+property=...[^>]+content=["\']([^"\']+)["\']``. On a body with no
``>`` those backtrack from every ``<meta`` start position: 0.06 s at 10 KB,
6.6 s at 100 KB, **109.5 s** at the 200 KB read window — and ``_extract_meta``
runs that shape ~7 times, synchronously, inside an async route. Four requests
from one free account took all four uvicorn workers down, and
``proxy_read_timeout`` could not stop it because there was no await point to
cancel at.

So this file has two jobs, and the second is the one that stops a "fix" from
being a regression:

1. **Time.** The pathological input completes in milliseconds.
2. **Behaviour.** Every tag shape the old regexes handled still comes out.
"""

from __future__ import annotations

import time

import pytest

import app.agents.tools.link_tools.twitter as twitter_mod
from app.agents.tools.link_tools import html_parse, page_reader
from app.api.routes.link_preview import _MAX_BODY, _extract_meta

URL = "https://example.com/article"

# The exact adversarial body from the finding: 200 KB with no `>` anywhere, so
# every `[^>]+` ran to the end of the string and backtracked one char at a time.
REDOS_BODY = "<meta " * 34_000
REDOS_TAG_BODY = "<div " * 40_000  # the `<[^>]+>` variant

# Generous next to the ~1 ms lxml actually takes, and still three orders of
# magnitude under the 109 s that made this a HIGH.
BUDGET_S = 0.1
# The link tools parse the whole rendered document rather than a 32 KB window.
# Loose enough not to flake on a loaded laptop (a full parallel suite run has
# stretched a ~0.5 s parse past 1 s), tight enough that the 15.5 s / 23.9 s /
# 40.1 s measurements fail it by an order of magnitude.
TOOL_BUDGET_S = 2.0

_WARMUP_HTML = '<html><head><meta property="og:title" content="x"><p>y</p></head></html>'


def _elapsed(fn, *args):
    """Time *fn*, after one warm-up call.

    First use of these paths pays lazy imports and regex compilation, which on a
    cold worker is larger than the parse itself. The thing under test is the
    complexity of the scan, not the import cost, so warm it first — otherwise the
    budget is measuring the wrong thing in both directions.
    """
    fn(_WARMUP_HTML, *args[1:])  # every one of these takes markup first
    start = time.perf_counter()
    result = fn(*args)
    return time.perf_counter() - start, result


def _elapsed_within(fn, *args, budget, attempts=3):
    """`_elapsed`, but a run over *budget* is re-measured up to *attempts* times.

    A parallel suite run can pin every core and stretch any single measurement
    past its budget; a quadratic regression is slow on EVERY attempt. Retrying
    only the over-budget case keeps the green path a single run and cannot turn
    a real regression (an order of magnitude over) into a flaky pass.
    """
    for _ in range(attempts):
        elapsed, _ = _elapsed(fn, *args)
        if elapsed < budget:
            break
    return elapsed


# --------------------------------------------------------------------------- #
# 1. Time
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("body", [REDOS_BODY, REDOS_TAG_BODY], ids=["meta", "div"])
def test_extract_meta_on_200kb_of_pathological_markup_is_instant(body):
    """The regression that matters: 200 KB of `"<meta " * N` under 100 ms.

    A revert to any `[^>]+`-style scan fails here by three orders of magnitude,
    not by a hair — this assertion cannot go flaky-green.
    """
    assert len(body) >= 200_000

    elapsed, result = _elapsed(_extract_meta, body, URL)

    assert elapsed < BUDGET_S, f"_extract_meta took {elapsed:.3f}s on {len(body)} bytes"
    assert result.url == URL  # it still returns a usable response, not a crash


def test_extract_meta_clamps_its_own_input():
    """The scan window is enforced inside the function, not only at the fetch.

    The route already caps the download, but `_extract_meta` is importable and
    is called directly by tests and by anything added later. It carries its own
    bound so a future caller cannot reintroduce the unbounded parse.
    """
    marker = '<meta property="og:title" content="past the window">'
    body = ("<!-- pad -->" * (_MAX_BODY // 6)) + marker

    assert _extract_meta(body, URL).title != "past the window"


@pytest.mark.parametrize(
    "fn",
    [
        twitter_mod._oembed_text,
        page_reader._parse_page,
    ],
    ids=["x-oembed", "page-reader"],
)
def test_link_tool_parsers_are_linear_on_the_same_input(fn):
    """Same shape, same reach — a chat user picks these URLs.

    Measured before lxml, on the HTML post readers it replaced: 15.5 s and 23.9 s.
    """
    elapsed = _elapsed_within(fn, REDOS_BODY, budget=TOOL_BUDGET_S)
    assert elapsed < TOOL_BUDGET_S, f"{fn.__name__} took {elapsed:.3f}s"

    elapsed = _elapsed_within(fn, REDOS_TAG_BODY, budget=TOOL_BUDGET_S)
    assert elapsed < TOOL_BUDGET_S, f"{fn.__name__} took {elapsed:.3f}s"


# --------------------------------------------------------------------------- #
# 2. Behaviour — every shape the old regexes accepted
# --------------------------------------------------------------------------- #


def test_extract_meta_reads_the_full_opengraph_block():
    html = """<html><head>
    <meta property="og:title" content="Ship it &amp; see" />
    <meta property="og:description" content="A description worth previewing." />
    <meta property="og:image" content="https://cdn.example/hero.png" />
    <meta property="og:site_name" content="Example" />
    </head><body></body></html>"""

    out = _extract_meta(html, URL)

    assert out.title == "Ship it & see"
    assert out.description == "A description worth previewing."
    assert out.image == "https://cdn.example/hero.png"
    assert out.site_name == "Example"


def test_extract_meta_accepts_content_before_property():
    """The old code had a second regex purely for reversed attribute order.

    Attribute order is not meaningful in HTML, so the parser handles it for
    free — but the case is real (Meta's own pages emit it) and stays pinned.
    """
    html = (
        '<html><head><meta content="Reversed order" property="og:title">'
        "</head></html>"
    )
    assert _extract_meta(html, URL).title == "Reversed order"


def test_extract_meta_falls_back_to_twitter_then_title_tag():
    """Rung order: og:* → name/twitter:* → <title>."""
    twitter = (
        '<html><head><meta name="twitter:title" content="From twitter card">'
        "<title>From the title tag</title></head></html>"
    )
    assert _extract_meta(twitter, URL).title == "From twitter card"

    bare = "<html><head><title>  From the title tag  </title></head></html>"
    assert _extract_meta(bare, URL).title == "From the title tag"


def test_extract_meta_is_not_fooled_by_a_gt_inside_an_attribute():
    """A strictly-better outcome than the regexes, worth pinning.

    `<meta[^>]+content=...>` stopped at the first `>`, so a title containing one
    was silently truncated or missed. A parser reads the attribute.
    """
    html = '<html><head><meta property="og:title" content="A > B"></head></html>'
    assert _extract_meta(html, URL).title == "A > B"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("//cdn.example/x.png", "https://cdn.example/x.png"),
        ("/x.png", "https://example.com/x.png"),
        ("x.png", "https://example.com/x.png"),
        ("https://cdn.example/x.png", "https://cdn.example/x.png"),
    ],
)
def test_extract_meta_resolves_relative_image_urls(raw, expected):
    """Relative og:image is the common case and the preview is useless without it."""
    html = f'<html><head><meta property="og:image" content="{raw}"></head></html>'
    assert _extract_meta(html, URL).image == expected


@pytest.mark.parametrize("html", ["", "   ", "not html at all", "<<<>>>", "<html>"])
def test_extract_meta_never_raises_on_junk(html):
    """This runs behind an endpoint that returns an empty preview on failure —
    a malformed page must produce that, not a 500."""
    out = _extract_meta(html, URL)
    assert out.url == URL


# --------------------------------------------------------------------------- #
# The parsing primitives the link tools share
# --------------------------------------------------------------------------- #


def test_meta_index_takes_the_first_occurrence():
    """Left-to-right `re.search` semantics, preserved deliberately."""
    doc = html_parse.parse_document(
        '<meta property="og:title" content="first">'
        '<meta property="og:title" content="second">'
    )
    assert html_parse.og(html_parse.meta_index(doc), "title") == "first"


def test_element_text_keeps_line_breaks_and_drops_markup():
    doc = html_parse.parse_document(
        '<div class="post">One<br>Two<span> and three</span> &amp; four</div>'
    )
    el = next(doc.iter("div"))
    assert html_parse.element_text(el) == "One\nTwo and three & four"


def test_element_text_does_not_stop_at_a_nested_close_tag():
    """The old `(.*?)</div>` truncated at the first nested `</div>`, silently
    dropping the tail of any post with inline markup."""
    doc = html_parse.parse_document(
        '<div class="post">Start <div>nested</div> and the tail that was lost</div>'
    )
    el = next(doc.iter("div"))
    assert "tail that was lost" in html_parse.element_text(el)


def test_parse_document_bounds_what_it_hands_libxml2():
    """Linear time still allocates a tree; a caller that forgot to bound its
    download must not turn a huge page into a huge DOM."""
    oversized = "<p>x</p>" * (html_parse.MAX_PARSE_BYTES // 4)
    assert len(oversized) > html_parse.MAX_PARSE_BYTES

    doc = html_parse.parse_document(oversized)

    assert doc is not None
    assert len(list(doc.iter("p"))) <= html_parse.MAX_PARSE_BYTES // 8 + 1
