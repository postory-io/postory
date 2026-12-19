"""Per-connection copy variants — ``app.services.post_variants`` (pure, no session).

One saved Post can publish different single-post bodies and different platform settings per
connected account, all stored in one ``per_connection_settings`` JSONB blob. Three functions
police it and each guards a real bug that shipped once:

* ``effective_post_content`` decides which body a given connection actually publishes. It must
  never hand the publisher ``None`` (that posts an empty tweet); a stored ``""`` is an
  Instagram/Facebook account's own blank caption, not the shared copy.
* ``effective_connection_settings`` is the no-leak rule: a NON-primary account with no map
  entry must get clean defaults, never the primary account's topic tag / X community / ghost
  flag. The leak posted to the wrong community once — U29/U30 pin it shut.
* ``merge_content_overrides`` writes the blob back JSON-safely: UUID keys stringified, null /
  canonical-equal overrides delete the key (a blank one too, but on Instagram/Facebook), siblings like ``community_id`` preserved,
  and the caller's dict left unmutated.

Absorbs the old top-level ``tests/test_post_variants.py`` and extends it to the branches that
file never reached (non-str overrides, ``settings=None``, explicit-None-stored, key-drop).
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from app.services.post_variants import (
    effective_post_parts,
    effective_connection_settings,
    effective_post_content,
    has_own_version,
    merge_content_overrides,
    merge_platform_settings,
    merge_parts_overrides,
)


# ─── effective_post_content ──────────────────────────────────────────────────


def test_content_override_wins():
    """A stored override is the body this connection publishes."""
    cid = uuid4()
    post = SimpleNamespace(
        content="shared", per_connection_settings={str(cid): {"content_override": "custom"}}
    )
    assert effective_post_content(post, cid) == "custom"


def test_content_no_entry_uses_shared():
    """A connection with no entry inherits the canonical body."""
    post = SimpleNamespace(content="shared", per_connection_settings={})
    assert effective_post_content(post, uuid4()) == "shared"


def test_content_blank_override_is_the_accounts_own():
    """U23: a stored blank is the account's own empty caption — only an
    Instagram/Facebook save writes one — never the shared text; validation judges it."""
    cid = uuid4()
    post = SimpleNamespace(
        content="shared", per_connection_settings={str(cid): {"content_override": ""}}
    )
    assert effective_post_parts(post, cid) == [""]
    assert effective_post_content(post, cid) == ""
    assert has_own_version({"content_override": ""})
    assert not has_own_version({"content_override": None})
    assert not has_own_version({"topic_tag": "t"})


def test_content_non_str_override_falls_back():
    """A corrupt non-string override must not reach the publisher as-is."""
    cid = uuid4()
    for bad in (123, {"a": 1}):
        post = SimpleNamespace(
            content="shared", per_connection_settings={str(cid): {"content_override": bad}}
        )
        assert effective_post_content(post, cid) == "shared"


def test_content_settings_none():
    """A legacy post with no settings map still resolves to its body."""
    post = SimpleNamespace(content="shared", per_connection_settings=None)
    assert effective_post_content(post, uuid4()) == "shared"


def test_content_none_and_no_override_is_empty_string():
    """The publisher must never receive None — an empty body is ''."""
    post = SimpleNamespace(content=None, per_connection_settings={})
    assert effective_post_content(post, uuid4()) == ""


def test_content_uuid_and_str_connection_id_match():
    """The connection key is stringified, so UUID and str resolve identically."""
    cid = uuid4()
    post = SimpleNamespace(
        content="shared", per_connection_settings={str(cid): {"content_override": "custom"}}
    )
    assert effective_post_content(post, cid) == effective_post_content(post, str(cid))


def test_multipart_override_replaces_full_copy():
    cid = uuid4()
    post = SimpleNamespace(
        content="shared one",
        segments=[SimpleNamespace(content="shared two", position=1)],
        per_connection_settings={
            str(cid): {"parts_override": ["custom one", "custom two", "custom three"]}
        },
    )

    assert effective_post_parts(post, cid) == [
        "custom one",
        "custom two",
        "custom three",
    ]
    assert effective_post_content(post, cid) == "custom one"


def test_multipart_override_falls_back_to_canonical_parts():
    post = SimpleNamespace(
        content="shared one",
        segments=[SimpleNamespace(content="shared three", position=2),
                  SimpleNamespace(content="shared two", position=1)],
        per_connection_settings={},
    )

    assert effective_post_parts(post, uuid4()) == [
        "shared one",
        "shared two",
        "shared three",
    ]


def test_corrupt_blank_multipart_slot_is_not_silently_removed():
    cid = uuid4()
    post = SimpleNamespace(
        content="shared",
        segments=[],
        per_connection_settings={
            str(cid): {"parts_override": ["custom one", "  ", "custom three"]}
        },
    )

    assert effective_post_parts(post, cid) == ["custom one", "", "custom three"]


# ─── effective_connection_settings ───────────────────────────────────────────


def _post(**over):
    base = dict(
        social_connection_id=None,
        topic_tag=None,
        community_id=None,
        share_with_followers=True,
        is_ghost=False,
        per_connection_settings={},
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_settings_primary_inherits_top_level():
    """The PRIMARY connection with no map entry inherits the top-level mirror columns."""
    primary = uuid4()
    post = _post(
        social_connection_id=primary,
        topic_tag="growth",
        community_id="c1",
        share_with_followers=False,
        is_ghost=True,
    )
    assert effective_connection_settings(post, primary) == {
        "topic_tag": "growth",
        "community_id": "c1",
        "share_with_followers": False,
        "is_ghost": True,
    }


def test_settings_non_primary_no_leak_from_primary():
    """A non-primary account with no entry gets clean defaults — the crown-jewel no-leak."""
    primary = uuid4()
    other = uuid4()
    post = _post(
        social_connection_id=primary,
        topic_tag="growth",
        community_id="c1",
        share_with_followers=False,
        is_ghost=True,
    )
    assert effective_connection_settings(post, other) == {
        "topic_tag": None,
        "community_id": None,
        "share_with_followers": True,
        "is_ghost": False,
    }


def test_settings_non_primary_entry_only_topic_tag():
    """A partial entry supplies its one key; the other three stay clean defaults."""
    primary = uuid4()
    other = uuid4()
    post = _post(
        social_connection_id=primary,
        topic_tag="growth",
        community_id="c1",
        is_ghost=True,
        per_connection_settings={str(other): {"topic_tag": "other-topic"}},
    )
    assert effective_connection_settings(post, other) == {
        "topic_tag": "other-topic",
        "community_id": None,
        "share_with_followers": True,
        "is_ghost": False,
    }


def test_settings_explicit_share_false_survives():
    """An explicit False must not be coerced back to the True default."""
    cid = uuid4()
    post = _post(per_connection_settings={str(cid): {"share_with_followers": False}})
    assert effective_connection_settings(post, cid)["share_with_followers"] is False


def test_settings_no_primary_id_inherits_nothing():
    """With social_connection_id=None nothing is 'primary', so every key defaults."""
    post = _post(topic_tag="growth", community_id="c1", is_ghost=True)
    assert effective_connection_settings(post, uuid4()) == {
        "topic_tag": None,
        "community_id": None,
        "share_with_followers": True,
        "is_ghost": False,
    }


def test_settings_primary_explicit_none_does_not_fall_back_to_column():
    """An entry that stores topic_tag=None means 'no tag', not 'inherit the column'."""
    primary = uuid4()
    post = _post(
        social_connection_id=primary,
        topic_tag="growth",
        per_connection_settings={str(primary): {"topic_tag": None}},
    )
    assert effective_connection_settings(post, primary)["topic_tag"] is None


# ─── merge_platform_settings ─────────────────────────────────────────────────


def test_merge_platform_settings_keeps_each_platform_in_its_lane():
    """A mixed publish keeps Threads and X options separate in the shared JSONB map."""
    threads = uuid4()
    x = uuid4()
    merged = merge_platform_settings(
        {
            str(threads): {"content_override": "threads copy", "community_id": "stale"},
            str(x): {"content_override": "x copy", "topic_tag": "stale", "is_ghost": True},
        },
        {
            threads: {"topic_tag": "AI", "is_ghost": False},
            x: {"community_id": "123", "share_with_followers": False},
        },
        platforms={str(threads): "threads", str(x): "x"},
    )

    assert merged[str(threads)] == {
        "content_override": "threads copy",
        "topic_tag": "AI",
        "is_ghost": False,
    }
    assert merged[str(x)] == {
        "content_override": "x copy",
        "community_id": "123",
        "share_with_followers": False,
    }


# ─── merge_content_overrides ─────────────────────────────────────────────────


def test_merge_new_override_for_fresh_connection():
    """A brand-new override lands under its stringified connection key."""
    cid = uuid4()
    merged = merge_content_overrides({}, {cid: "custom"}, canonical_content="shared")
    assert merged == {str(cid): {"content_override": "custom"}}


def test_merge_blank_override_removes_key():
    """A whitespace override means 'inherit' — the key is dropped, not stored blank."""
    cid = uuid4()
    merged = merge_content_overrides(
        {str(cid): {"content_override": "old"}}, {cid: "   "}, canonical_content="shared"
    )
    assert str(cid) not in merged


def test_merge_none_override_removes_key():
    """An explicit null override clears the stored override."""
    cid = uuid4()
    merged = merge_content_overrides(
        {str(cid): {"content_override": "old"}}, {cid: None}, canonical_content="shared"
    )
    assert str(cid) not in merged


def test_merge_override_equal_to_canonical_removes_key():
    """An override identical to the shared copy is redundant — drop it so edits propagate."""
    cid = uuid4()
    merged = merge_content_overrides(
        {str(cid): {"content_override": "old"}}, {cid: "shared"}, canonical_content="shared"
    )
    assert str(cid) not in merged


def test_merge_dropping_only_key_removes_whole_entry():
    """Emptying the last key drops the whole connection entry (no empty {} litter)."""
    cid = uuid4()
    merged = merge_content_overrides(
        {str(cid): {"content_override": "old"}}, {cid: None}, canonical_content="shared"
    )
    assert merged == {}


def test_merge_preserves_sibling_community_id_through_set_and_reset():
    """community_id is a sibling setting — it must survive both setting and clearing copy."""
    cid = uuid4()
    after_set = merge_content_overrides(
        {str(cid): {"content_override": "old", "community_id": "c1"}},
        {cid: "  new  "},
        canonical_content="shared",
    )
    assert after_set[str(cid)] == {"content_override": "new", "community_id": "c1"}
    after_reset = merge_content_overrides(
        after_set, {cid: None}, canonical_content="shared"
    )
    assert after_reset[str(cid)] == {"community_id": "c1"}


def test_merge_uuid_keys_become_strings():
    """JSONB keys must be str, so UUID inputs are stringified."""
    cid = uuid4()
    merged = merge_content_overrides({}, {cid: "custom"}, canonical_content="shared")
    assert list(merged.keys()) == [str(cid)]
    assert all(isinstance(k, str) for k in merged)


def test_merge_settings_none_yields_empty_dict():
    """A null settings map is treated as empty, never crashes."""
    assert merge_content_overrides(None, {}, canonical_content="shared") == {}


def test_merge_does_not_mutate_caller_input():
    """The caller's dict (and its nested entries) must be left untouched."""
    cid = uuid4()
    original = {str(cid): {"content_override": "old", "community_id": "c1"}}
    snapshot = {str(cid): {"content_override": "old", "community_id": "c1"}}
    merge_content_overrides(original, {cid: None}, canonical_content="shared")
    assert original == snapshot


def test_merge_strips_stored_override():
    """Surrounding whitespace is trimmed before the override is stored."""
    cid = uuid4()
    merged = merge_content_overrides({}, {cid: "  New copy  "}, canonical_content="shared")
    assert merged[str(cid)]["content_override"] == "New copy"


def test_merge_parts_override_preserves_settings_and_supersedes_legacy_copy():
    cid = uuid4()
    merged = merge_parts_overrides(
        {
            str(cid): {
                "content_override": "legacy",
                "community_id": "c1",
            }
        },
        {cid: [SimpleNamespace(content=" one "), SimpleNamespace(content="two")]},
        canonical_parts=["shared"],
    )

    assert merged[str(cid)] == {
        "parts_override": ["one", "two"],
        "community_id": "c1",
    }


def test_merge_parts_equal_to_canonical_resets_override():
    cid = uuid4()
    merged = merge_parts_overrides(
        {str(cid): {"parts_override": ["old"], "topic_tag": "tag"}},
        {cid: [SimpleNamespace(content="shared")]},
        canonical_parts=["shared"],
    )

    assert merged == {str(cid): {"topic_tag": "tag"}}


# ─── an own blank caption ───────────────────────────────────


def test_merge_blank_is_an_own_caption_on_caption_optional_networks_only():
    """A blank on a caption-optional network's account (Instagram, Facebook, X…, with media)
    is stored as its own ``""``; on every other network a blank still
    inherits the shared text."""
    ids = {name: uuid4() for name in ("instagram", "facebook", "x", "threads", "bluesky", "linkedin")}
    platforms = {str(cid): name for name, cid in ids.items()}
    stored = {str(cid): {"content_override": "old"} for cid in ids.values()}
    merged = merge_content_overrides(
        stored, {cid: "  " for cid in ids.values()}, canonical_content="hello", platforms=platforms
    )
    assert merged == {
        str(ids["instagram"]): {"content_override": ""},
        str(ids["facebook"]): {"content_override": ""},
        str(ids["x"]): {"content_override": ""},
    }


def test_merge_null_and_canonical_still_inherit_on_instagram():
    ig, fb = uuid4(), uuid4()
    platforms = {str(ig): "instagram", str(fb): "facebook"}
    stored = {str(ig): {"content_override": ""}, str(fb): {"content_override": "old"}}
    merged = merge_content_overrides(
        stored, {ig: None, fb: "hello"}, canonical_content="hello", platforms=platforms
    )
    assert merged == {}


def test_merge_blank_without_platforms_inherits():
    """A caller that names no platforms keeps the old rule."""
    cid = uuid4()
    assert merge_content_overrides({}, {cid: ""}, canonical_content="hello") == {}


def test_parts_clear_keeps_an_own_blank_caption_and_a_new_version_supersedes_it():
    """The composer sends an own blank caption beside a clear of a stored parts version;
    the clear must not drop the caption. A real parts version still replaces it."""
    cid = uuid4()
    cleared = merge_parts_overrides(
        {str(cid): {"content_override": "", "parts_override": ["a", "b"]}},
        {cid: None},
        canonical_parts=["hello"],
    )
    assert cleared == {str(cid): {"content_override": ""}}
    replaced = merge_parts_overrides(cleared, {cid: ["one", "two"]}, canonical_parts=["hello"])
    assert replaced == {str(cid): {"parts_override": ["one", "two"]}}
    legacy = merge_parts_overrides(
        {str(cid): {"content_override": "old", "parts_override": ["a", "b"]}},
        {cid: None},
        canonical_parts=["hello"],
    )
    assert legacy == {}
