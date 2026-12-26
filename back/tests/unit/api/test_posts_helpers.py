"""Pure helpers that live inside ``app.api.routes.posts`` (no session, no client).

Three functions carry real product logic outside any route decorator:

* ``_resolve_thread_parts`` / ``_strings_to_parts`` turn a ragged client payload into the
  canonical part list. The subtle contract is ``rstrip`` (not ``strip``) — a user who indents
  a code block in a tweet keeps their leading whitespace — plus "a part with media but no text
  is a real media-only tweet and must survive", which is the difference between the publisher
  posting an image and silently dropping it.
* ``_post_to_response`` is the single Post→JSON shaper every posts route returns through. It
  regroups a flat media list onto part 1 vs. each segment by ``segment_id`` and sorts both
  segments and media by ``position`` — the FE renders straight from that order.
* ``_capture_post_created`` is the analytics contract; product funnels depend on the exact
  property names, and it must stay silent for ``session_shadow`` rows (chat scaffolding, not a
  user draft).

The basic resolver rows (parts=None fallback, blank-strip, media-only survival, all-blank
fallback) are already green in ``tests/unit/services/test_threads_util.py``; this file adds the
cases that file omits (rstrip-not-strip, id+media_ids preservation, None handling) and the
response/analytics shapers it never touches.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from app.api.routes.posts import (
    _capture_post_created,
    _post_to_response,
    _resolve_thread_parts,
    _strings_to_parts,
)
from app.schemas.post import PartInput


# ─── _resolve_thread_parts / _strings_to_parts ───────────────────────────────


def _contents(parts):
    return [p.content for p in parts]


def test_resolve_parts_rstrips_trailing_keeps_leading():
    """Rstrip, NOT strip — indented code in a tweet keeps its leading whitespace."""
    resolved = _resolve_thread_parts("x", [PartInput(content="  a  ")])
    assert resolved[0].content == "  a"


def test_resolve_parts_preserves_id_and_media_ids():
    """An upsert matches segments by client id and re-homes media by id — both must
    ride through the cleaner untouched or edits reorder/lose a part's media."""
    seg_id = uuid4()
    media_id = uuid4()
    resolved = _resolve_thread_parts(
        "part1",
        [
            PartInput(content="part1"),
            PartInput(id=seg_id, content="part2", media_ids=[media_id]),
        ],
    )
    assert resolved[1].id == seg_id
    assert resolved[1].media_ids == [media_id]


def test_resolve_parts_content_none_and_parts_none():
    """Both None must yield a single empty part, never a TypeError on ``content or ''``."""
    resolved = _resolve_thread_parts(None, None)
    assert _contents(resolved) == [""]


def test_strings_to_parts_drops_blanks_and_empties_media():
    """Session string parts carry no media; blank-only entries are dropped."""
    resolved = _strings_to_parts(["a", " ", "b"], "fallback")
    assert _contents(resolved) == ["a", "b"]
    assert all(p.media_ids == [] for p in resolved)


def test_strings_to_parts_none_content_and_none_parts():
    """U9: (None, None) collapses to a single empty part; no parts at all fall back to the content."""
    assert _contents(_strings_to_parts(None, None)) == [""]
    assert _contents(_strings_to_parts(None, "fallback")) == ["fallback"]


def test_strings_to_parts_drops_none_entries():
    """A list carrying None entries must not crash the ``p and p.strip()`` guard."""
    assert _contents(_strings_to_parts(["a", None, "b"], "fb")) == ["a", "b"]


# ─── _post_to_response ───────────────────────────────────────────────────────


def _media(**over):
    base = dict(
        id=uuid4(),
        public_url="https://cdn/x.png",
        media_type="image",
        mime_type="image/png",
        file_size=10,
        file_name="x.png",
        status="uploaded",
        position=0,
        uploaded_at=None,
        expires_at=None,
        segment_id=None,
        duration_seconds=None,
        width=None,
        height=None,
        frame_rate=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


def _seg(**over):
    base = dict(id=uuid4(), content="seg", position=1, media=[])
    base.update(over)
    return SimpleNamespace(**base)


def _post(**over):
    now = datetime(2026, 7, 15, 10, 30, tzinfo=timezone.utc)
    base = dict(
        id=uuid4(),
        content="body",
        segments=[],
        is_thread=False,
        status="draft",
        model=None,
        social_connection_id=None,
        topic_tag=None,
        community_id=None,
        share_with_followers=True,
        is_ghost=False,
        per_connection_settings={},
        media=[],
        created_at=now,
        updated_at=now,
        event_date=now,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_post_to_response_reads_orm_relationships_when_media_list_none():
    """media_list omitted → part-1 media from ``post.media``, per-segment from ``s.media``."""
    m1 = _media(position=0)
    m2 = _media(position=0)
    seg = _seg(media=[m2])
    post = _post(media=[m1], segments=[seg], is_thread=True)

    resp = _post_to_response(post)

    assert [m.id for m in resp.media] == [m1.id]
    assert [m.id for m in resp.segments[0].media] == [m2.id]


def test_post_to_response_groups_media_list_by_segment_id():
    """A flat media_list splits — segment_id NULL is part 1, the rest onto the matching
    SegmentResponse. This is what keeps a thread's per-part images on the right part."""
    seg = _seg()
    top = _media(segment_id=None, position=0)
    on_seg = _media(segment_id=seg.id, position=0)
    post = _post(segments=[seg], is_thread=True)

    resp = _post_to_response(post, media_list=[top, on_seg])

    assert [m.id for m in resp.media] == [top.id]
    assert [m.id for m in resp.segments[0].media] == [on_seg.id]


def test_post_to_response_sorts_part1_media_by_position():
    """Media supplied out of order come back sorted by position."""
    ms = [_media(segment_id=None, position=p) for p in (2, 0, 1)]
    resp = _post_to_response(_post(), media_list=ms)
    assert [m.position for m in resp.media] == [0, 1, 2]


def test_post_to_response_sorts_segments_ascending():
    """Segments come back in position order regardless of relationship order."""
    segs = [_seg(content="b", position=2), _seg(content="a", position=1)]
    resp = _post_to_response(_post(segments=segs, is_thread=True), media_list=[])
    assert [s.content for s in resp.segments] == ["a", "b"]


def test_post_to_response_per_connection_settings_none_becomes_empty_dict():
    """The response contract is a dict, never None (FE indexes it directly)."""
    resp = _post_to_response(_post(per_connection_settings=None))
    assert resp.per_connection_settings == {}


def test_post_to_response_connection_none_nulls_platform_fields():
    """No connection → platform/username/avatar are all null, not an AttributeError."""
    resp = _post_to_response(_post(), connection=None)
    assert resp.social_connection_platform is None
    assert resp.social_connection_username is None
    assert resp.social_connection_avatar_url is None


def test_post_to_response_segment_without_media_is_empty_list():
    """A segment with no media renders ``media == []`` (present key), not a missing key."""
    seg = _seg()
    top = _media(segment_id=None, position=0)
    resp = _post_to_response(_post(segments=[seg], is_thread=True), media_list=[top])
    assert resp.segments[0].media == []


def test_post_to_response_carries_alt_text_and_library_asset():
    """Plan E3 step 2: each attachment's alt text and library file reach the post
    body (part 1 and a later part), so the composer shows and keeps the alt."""
    asset = uuid4()
    seg = _seg()
    top = _media(segment_id=None, alt_text="A red bike", asset_id=asset)
    on_seg = _media(segment_id=seg.id, alt_text="Chart of sales")
    plain = _media(segment_id=None, position=1)
    resp = _post_to_response(_post(segments=[seg], is_thread=True), media_list=[top, on_seg, plain])
    assert (resp.media[0].alt_text, resp.media[0].asset_id) == ("A red bike", asset)
    assert (resp.media[1].alt_text, resp.media[1].asset_id) == (None, None)
    assert resp.segments[0].media[0].alt_text == "Chart of sales"


def test_post_to_response_reads_connection_fields():
    """A connection hydrates the platform fields the card header renders."""
    conn = SimpleNamespace(
        platform="x",
        platform_username="@alice",
        platform_display_name="Alice",
        platform_avatar_url="https://cdn/a.png",
    )
    resp = _post_to_response(_post(), connection=conn)
    assert resp.social_connection_platform == "x"
    assert resp.social_connection_username == "@alice"
    assert resp.social_connection_display_name == "Alice"
    assert resp.social_connection_avatar_url == "https://cdn/a.png"


# ─── _capture_post_created ───────────────────────────────────────────────────


def _spy_capture(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(
        "app.services.posts.created_event.analytics_capture",
        lambda **kw: calls.append(kw),
    )
    monkeypatch.setattr(
        "app.services.email_attribution.record_conversion",
        lambda *args, **kwargs: False,
    )
    return calls


def test_capture_skips_session_shadow(monkeypatch):
    """session_shadow rows are chat scaffolding — they must not pollute the funnel."""
    calls = _spy_capture(monkeypatch)
    user = SimpleNamespace(id=uuid4())
    post = SimpleNamespace(status="session_shadow", content="hi", model=None, topic_tag=None, id=uuid4())
    _capture_post_created(
        db=object(), user=user, post=post, source="manual", connection=None
    )
    assert calls == []


def test_capture_draft_emits_full_property_contract(monkeypatch):
    """The property names are the analytics contract the product funnels read by name."""
    calls = _spy_capture(monkeypatch)
    user = SimpleNamespace(id=uuid4())
    conn = SimpleNamespace(platform="threads", id=uuid4())
    post = SimpleNamespace(
        id=uuid4(), status="draft", content="hello", model="sonnet", topic_tag="growth",
        created_at=None,
    )
    _capture_post_created(
        db=object(),
        user=user,
        post=post,
        source="manual",
        connection=conn,
        media_count=3,
    )
    assert len(calls) == 1
    props = calls[0]["properties"]
    assert calls[0]["event"] == "post_created"
    assert props["char_count"] == 5
    assert props["platform"] == "threads"
    assert props["connection_id"] == conn.id
    assert props["media_count"] == 3
    assert props["has_topic_tag"] is True


def test_capture_content_none_char_count_zero(monkeypatch):
    """A media-only post has content=None; char_count must be 0, never a TypeError."""
    calls = _spy_capture(monkeypatch)
    user = SimpleNamespace(id=uuid4())
    post = SimpleNamespace(
        id=uuid4(), status="draft", content=None, model=None, topic_tag=None, created_at=None
    )
    _capture_post_created(
        db=object(), user=user, post=post, source="manual", connection=None
    )
    assert calls[0]["properties"]["char_count"] == 0
    assert calls[0]["properties"]["has_topic_tag"] is False
