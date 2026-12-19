"""Pure thread-part helpers: `app.services.threads_util` + the posts route's part resolver.

Part 1 of a thread lives on `Post.content` and parts 2..N are `PostSegment` rows, so every
read path has to re-assemble the list in `position` order, and every write path has to turn a
possibly-ragged `PartInput[]` (blank parts, media-only parts, no parts at all) into the
canonical list. Both are pure functions over plain objects — no session, no client.
"""

from types import SimpleNamespace

from app.services.threads_util import can_thread, get_thread_parts
from app.api.routes.posts import _resolve_thread_parts, _strings_to_parts
from app.schemas.post import PartInput


def _pi(*contents):
    """Build a list of PartInput from plain strings (no media)."""
    return [PartInput(content=c) for c in contents]


# ─── threads_util ───────────────────────────────────────────────────────────


def _post(content, segment_contents=()):
    segments = [
        SimpleNamespace(content=c, position=i)
        for i, c in enumerate(segment_contents, start=1)
    ]
    return SimpleNamespace(content=content, segments=segments)


def test_get_thread_parts_single():
    assert get_thread_parts(_post("only")) == ["only"]


def test_get_thread_parts_orders_by_position():
    # Deliberately out of order — get_thread_parts must sort by position.
    post = SimpleNamespace(
        content="p1",
        segments=[
            SimpleNamespace(content="p3", position=2),
            SimpleNamespace(content="p2", position=1),
        ],
    )
    assert get_thread_parts(post) == ["p1", "p2", "p3"]


def test_can_thread():
    assert can_thread("x") is True
    assert can_thread("threads") is True
    assert can_thread("bluesky") is True
    assert can_thread("linkedin") is False
    assert can_thread(None) is False


# ─── _resolve_thread_parts (posts route) ─────────────────────────────────────


def _contents(parts):
    return [p.content for p in parts]


def test_resolve_parts_none_falls_back_to_content():
    assert _contents(_resolve_thread_parts("hello", None)) == ["hello"]


def test_resolve_parts_strips_empty_text_parts():
    assert _contents(_resolve_thread_parts("a", _pi("a", "  ", "b", ""))) == ["a", "b"]


def test_resolve_parts_keeps_media_only_part():
    # A part with no text but with media survives (media-only tweet).
    parts = [PartInput(content=""), PartInput(content="", media_ids=[__import__("uuid").uuid4()])]
    resolved = _resolve_thread_parts("x", parts)
    assert len(resolved) == 1 and resolved[0].media_ids


def test_resolve_parts_all_empty_falls_back():
    assert _contents(_resolve_thread_parts("fallback", _pi("", "  "))) == ["fallback"]


def test_resolve_parts_multi():
    assert _contents(_resolve_thread_parts("a", _pi("a", "b", "c"))) == ["a", "b", "c"]


def test_strings_to_parts_adapter():
    assert _contents(_strings_to_parts(["a", " ", "b"], "fallback")) == ["a", "b"]
    assert _contents(_strings_to_parts(None, "fallback")) == ["fallback"]
