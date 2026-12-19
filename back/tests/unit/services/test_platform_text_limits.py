"""Platform text limits & grapheme counting — pure, no session.

Two independent concerns meet here because both decide "does this text fit / is this a thread":

* ``app.services.threads_util`` — which platforms allow reply-chain threads and the ordered
  part list (a part's character cap is its network provider's, tested in
  ``tests/unit/services/networks/test_registry.py``). The happy-path rows (x/threads->True,
  single-post and position-ordered ``get_thread_parts``) are already green in
  ``tests/unit/services/test_threads_util.py``; this file adds the boundary values that file
  omits — Bluesky and the empty string for ``can_thread``, and ``segments=None``.
* ``app.services.bluesky.core.grapheme_len`` — Bluesky counts graphemes, not code points, so a
  ZWJ emoji family or a combining mark is ONE character to the 300-grapheme cap even though
  ``len()`` sees many. If ``regex`` is ever unavailable the function must degrade to ``len()``
  rather than raise into the publish path.

All exotic Unicode is written with explicit escapes so the source carries no invisible chars.
"""

from __future__ import annotations

import builtins
from types import SimpleNamespace

import pytest

from app.services.bluesky.core import grapheme_len
from app.services.threads_util import can_thread, get_thread_parts


# man ZWJ woman ZWJ girl ZWJ boy — 4 emoji joined by 3 ZWJ (U+200D) = 7 code points, 1 grapheme.
_ZWJ_FAMILY = (
    "\U0001F468‍\U0001F469‍\U0001F467‍\U0001F466"
)
# 'e' + U+0301 COMBINING ACUTE ACCENT = 2 code points, 1 grapheme.
_E_COMBINING = "é"
# Regional-indicator pair for the flag of Ukraine = 2 code points, 1 grapheme.
_FLAG = "\U0001F1FA\U0001F1E6"


# ─── threads_util boundary values ────────────────────────────────────────────


@pytest.mark.parametrize(
    "platform, expected",
    [
        ("x", True),
        ("threads", True),
        ("linkedin", False),
        ("bluesky", True),  # Bluesky publishes reply-chain threads since multipart posts
        (None, False),
        ("", False),
    ],
)
def test_can_thread_full_contract(platform, expected):
    """The complete platform matrix — Bluesky and '' are the ones test_threads_util omits."""
    assert can_thread(platform) is expected


def test_get_thread_parts_segments_none():
    """A post whose ``segments`` is None (not []) still yields ``[content]`` without crashing."""
    post = SimpleNamespace(content="solo", segments=None)
    assert get_thread_parts(post) == ["solo"]


# ─── grapheme_len ────────────────────────────────────────────────────────────


def test_grapheme_len_ascii():
    """Plain text counts one per character."""
    assert grapheme_len("hello") == 5


def test_grapheme_len_zwj_family_is_one():
    """A ZWJ emoji family is ONE grapheme though it is 7 code points — the whole point of
    grapheme counting for the Bluesky cap."""
    assert len(_ZWJ_FAMILY) == 7
    assert grapheme_len(_ZWJ_FAMILY) == 1


def test_grapheme_len_combining_mark_is_one():
    """Base letter + combining acute is one grapheme, two code points."""
    assert len(_E_COMBINING) == 2
    assert grapheme_len(_E_COMBINING) == 1


def test_grapheme_len_regional_indicator_pair_is_one():
    """A flag is a pair of regional indicators — one grapheme."""
    assert len(_FLAG) == 2
    assert grapheme_len(_FLAG) == 1


def test_grapheme_len_falls_back_to_len_when_regex_missing(monkeypatch):
    """If ``import regex`` fails, degrade to ``len(text)`` — never raise into publishing."""
    real_import = builtins.__import__

    def _no_regex(name, *args, **kwargs):
        if name == "regex":
            raise ImportError("regex unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _no_regex)
    # A ZWJ family would be 1 with regex; the fallback counts code points instead.
    assert grapheme_len(_ZWJ_FAMILY) == len(_ZWJ_FAMILY) == 7
