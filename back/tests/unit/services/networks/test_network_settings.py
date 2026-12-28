"""Per-network settings models: schema export, validation codes,
the save hook in ``post_variants.merge_platform_settings``, and the Bluesky gates."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.services.coded_http_error import CodedHTTPException
from app.services.networks.bluesky_gates import (
    POSTGATE,
    THREADGATE,
    apply_writes_body,
    gate_records,
    new_tid,
)
from app.services.networks.registry import PROVIDERS, describe, get_provider
from app.services.networks.settings_models import SETTINGS_INVALID, NetworkSettingsInvalid
from app.services.post_variants import (
    PLATFORM_ALLOWED_SETTINGS,
    PLATFORM_SETTING_KEYS,
    merge_platform_settings,
)

# ─── schema export ───────────────────────────────────────────────────────────

EXPECTED_FIELDS = {
    "x": {"community_id", "share_with_followers", "reply_settings"},
    "threads": {"topic_tag", "is_ghost", "reply_control"},
    "bluesky": {"reply_gate", "reply_allow", "allow_quotes"},
    "linkedin": {"thumbnail_media_id"},
    "instagram": {"post_type", "collaborators", "share_to_feed", "trial_reel", "thumbnail_media_id",
                  "video_cover_timestamp_ms"},
    "facebook": {"post_type", "thumbnail_media_id"},
    "tiktok": {"post_type", "post_mode", "privacy_level", "allow_comment", "allow_duet", "allow_stitch",
               "brand_organic_toggle", "brand_content_toggle", "is_aigc", "photo_title", "photo_cover_index", "video_cover_timestamp_ms"},
    "pinterest": {"board_id", "title", "link", "thumbnail_media_id", "video_cover_timestamp_ms"},
    "snapchat": {"post_type", "title", "link", "story_duration", "locale"},
    "google_business": {"post_type", "call_to_action", "call_to_action_url", "event_title", "event_start", "event_end",
                        "offer_coupon_code", "offer_redeem_url", "offer_terms"},
    "mastodon": {"visibility", "spoiler_text", "thumbnail_media_id"},
    "telegram": {"silent", "disable_link_preview", "protect_content", "thumbnail_media_id"},
    "discord": {"channel_id", "silent", "disable_link_preview"},
    "youtube": {"title", "privacy_status", "made_for_kids", "has_paid_product_placement", "tags", "category_id",
                "notify_subscribers", "thumbnail_media_id"},
}
#: Networks whose settings every part of a thread carries (the rest: the first part only).
EVERY_PART = {"mastodon", "telegram", "discord"}
#: The fields of such a network the first part alone carries: a Discord thread stays in one channel; a video's
#: cover is part 1's video's.
FIRST_PART_ONLY = {("discord", "channel_id"), ("mastodon", "thumbnail_media_id"), ("telegram", "thumbnail_media_id")}


@pytest.mark.parametrize("platform", sorted(EXPECTED_FIELDS))
def test_every_provider_exports_its_settings_schema(platform):
    schema = get_provider(platform).settings_schema()
    assert schema["type"] == "object"
    assert schema.get("additionalProperties") is False
    props = schema.get("properties", {})
    assert set(props) == EXPECTED_FIELDS[platform]
    for name, prop in props.items():
        assert prop["x-postory-applies-to"] == (
            "every_part" if platform in EVERY_PART and (platform, name) not in FIRST_PART_ONLY else "first_part"), name
    assert describe(platform)["settings_schema"] == schema


def test_schema_enums_are_the_platforms_values():
    x = get_provider("x").settings_schema()["properties"]["reply_settings"]
    assert x["enum"] == ["everyone", "following", "mentionedUsers", "subscribers", "verified"]
    assert x["default"] == "everyone"
    threads = get_provider("threads").settings_schema()["properties"]["reply_control"]
    assert threads["enum"] == [
        "everyone", "accounts_you_follow", "mentioned_only", "parent_post_author_only", "followers_only",
    ]
    bsky = get_provider("bluesky").settings_schema()["properties"]
    assert bsky["reply_gate"]["enum"] == ["everyone", "nobody", "custom"]
    assert bsky["reply_allow"]["items"]["enum"] == ["mention", "follower", "following"]
    assert bsky["allow_quotes"]["default"] is True


def test_widget_and_requires_hints():
    threads = get_provider("threads").settings_schema()["properties"]
    assert threads["topic_tag"]["x-postory-widget"] == "topic_tag"
    assert threads["is_ghost"]["x-postory-requires"] == ["single_part", "no_media"]
    assert get_provider("x").settings_schema()["properties"]["community_id"]["x-postory-widget"] == "community_id"


def test_reply_control_capability_is_available_on_the_three_networks():
    for platform in ("x", "threads", "bluesky"):
        assert get_provider(platform).capabilities.reply_control == "available"


def test_allowed_keys_are_views_over_the_models():
    assert PLATFORM_ALLOWED_SETTINGS == {p: EXPECTED_FIELDS[p] for p in PROVIDERS}
    assert PLATFORM_SETTING_KEYS == set().union(*EXPECTED_FIELDS.values())


# ─── validation codes ────────────────────────────────────────────────────────


@pytest.mark.parametrize("platform, values, field, code", [
    ("x", {"reply_settings": "friends"}, "reply_settings", "literal_error"),
    ("threads", {"reply_control": "nobody"}, "reply_control", "literal_error"),
    ("bluesky", {"reply_gate": "followers"}, "reply_gate", "literal_error"),
    ("bluesky", {"reply_gate": "custom", "reply_allow": ["list"]}, "reply_allow.0", "literal_error"),
    ("bluesky", {"reply_gate": "custom", "reply_allow": []}, "__root__", "reply_allow_required"),
    ("x", {"reply_control": "everyone"}, "reply_control", "extra_forbidden"),
    ("youtube", {"title": "a <b> title"}, "title", "string_pattern_mismatch"),
    ("youtube", {"title": "t" * 101}, "title", "string_too_long"),
    ("youtube", {"privacy_status": "friends"}, "privacy_status", "literal_error"),
    ("youtube", {"category_id": "99"}, "category_id", "literal_error"),
    ("youtube", {"tags": ["x" * 300, "y" * 300]}, "__root__", "tags_too_long"),
    ("youtube", {"thumbnail_media_id": "cover.jpg"}, "thumbnail_media_id", "string_pattern_mismatch"),
])
def test_validation_refuses_with_a_field_and_a_code(platform, values, field, code):
    with pytest.raises(NetworkSettingsInvalid) as refused:
        get_provider(platform).validate_settings(values)
    assert refused.value.code == SETTINGS_INVALID
    assert refused.value.platform == platform
    assert {"field": field, "code": code} in refused.value.errors


def test_bluesky_rules_only_with_a_custom_gate_and_deduplicated():
    p = get_provider("bluesky")
    assert p.validate_settings({"reply_gate": "nobody", "reply_allow": ["mention"]}).reply_allow == []
    custom = p.validate_settings({"reply_gate": "custom", "reply_allow": ["mention", "follower", "mention"]})
    assert custom.reply_allow == ["mention", "follower"]


def test_youtube_tags_count_as_youtube_counts_them():
    """Trimmed, "#" and blanks dropped, a repeat once; a tag with a space counts
    its quotes and each comma between two counts (500 in all)."""
    from app.services.networks.settings_models import youtube_tags_length

    p = get_provider("youtube")
    assert p.validate_settings({"tags": [" #travel ", "", "travel", "road trip"]}).tags == ["travel", "road trip"]
    assert youtube_tags_length(["travel", "road trip"]) == 6 + 1 + 11
    assert p.validate_settings({"tags": ["a" * 249, "b" * 249]}).tags  # 499 + 1 comma = 500
    with pytest.raises(NetworkSettingsInvalid):
        p.validate_settings({"tags": ["a" * 249, "b b" + "b" * 247]})  # quotes make it 503


def test_youtube_cover_is_a_library_file_id_with_its_own_widget():
    """The cover is a setting (a library file's id), drawn by the "cover" widget."""
    p = get_provider("youtube")
    assert p.settings_schema()["properties"]["thumbnail_media_id"]["x-postory-widget"] == "cover"
    asset = str(uuid4())
    assert p.validate_settings({"thumbnail_media_id": f" {asset} "}).thumbnail_media_id == asset
    assert p.validate_settings({"thumbnail_media_id": "  "}).thumbnail_media_id is None


def test_merge_stores_the_youtube_cover_and_null_removes_it():
    y, asset = uuid4(), str(uuid4())
    merged = merge_platform_settings({}, {y: {"thumbnail_media_id": asset}}, platforms={str(y): "youtube"})
    assert merged[str(y)] == {"thumbnail_media_id": asset}
    assert merge_platform_settings(merged, {y: {"thumbnail_media_id": None}}, platforms={str(y): "youtube"}) == {}


# ─── the save hook ───────────────────────────────────────────────────────────


def test_merge_keeps_youtube_made_for_kids_false_and_null_unsets_it():
    """``made_for_kids`` has no default: ``False`` is a choice the save keeps, ``null`` unsets it."""
    y = uuid4()
    merged = merge_platform_settings({}, {y: {"made_for_kids": False, "privacy_status": "unlisted",
                                              "title": "  My video  ", "tags": ["a", "a"]}},
                                     platforms={str(y): "youtube"})
    assert merged[str(y)] == {"made_for_kids": False, "privacy_status": "unlisted", "title": "My video", "tags": ["a"]}
    again = merge_platform_settings(merged, {y: {"made_for_kids": None}}, platforms={str(y): "youtube"})
    assert "made_for_kids" not in again[str(y)]



def test_merge_stores_each_networks_new_setting_in_its_lane():
    x, threads, bsky = uuid4(), uuid4(), uuid4()
    merged = merge_platform_settings(
        {str(threads): {"content_override": "t"}},
        {
            x: {"reply_settings": "following", "reply_control": "mentioned_only"},
            threads: {"reply_control": "mentioned_only", "reply_settings": "verified"},
            bsky: {"reply_gate": "custom", "reply_allow": ["following", "mention"], "allow_quotes": False},
        },
        platforms={str(x): "x", str(threads): "threads", str(bsky): "bluesky"},
    )
    assert merged[str(x)] == {"reply_settings": "following"}
    assert merged[str(threads)] == {"content_override": "t", "reply_control": "mentioned_only"}
    assert merged[str(bsky)] == {
        "reply_gate": "custom", "reply_allow": ["following", "mention"], "allow_quotes": False,
    }


def test_merge_refuses_a_bad_value_with_a_coded_422_and_merges_nothing():
    x = uuid4()
    before = {str(x): {"community_id": "123"}}
    with pytest.raises(CodedHTTPException) as refused:
        merge_platform_settings(before, {x: {"reply_settings": "friends"}}, platforms={str(x): "x"})
    exc = refused.value
    assert exc.status_code == 422
    body = exc.body()
    assert body["code"] == "network_settings_invalid"
    assert body["platform"] == "x"
    assert body["errors"] == [{"field": "reply_settings", "code": "literal_error"}]
    assert before == {str(x): {"community_id": "123"}}


def test_merge_names_the_refused_field_in_its_422():
    yt = uuid4()
    with pytest.raises(CodedHTTPException) as refused:
        merge_platform_settings({}, {yt: {"title": "a <b> c"}}, platforms={str(yt): "youtube"})
    assert refused.value.detail == "These post settings are not valid for this network: title."
    assert refused.value.body()["errors"] == [{"field": "title", "code": "string_pattern_mismatch"}]


def test_merge_refuses_a_custom_bluesky_gate_with_no_group():
    b = uuid4()
    with pytest.raises(CodedHTTPException) as refused:
        merge_platform_settings({}, {b: {"reply_gate": "custom"}}, platforms={str(b): "bluesky"})
    assert refused.value.body()["errors"] == [{"field": "__root__", "code": "reply_allow_required"}]


def test_merge_null_returns_a_new_setting_to_its_default():
    x = uuid4()
    merged = merge_platform_settings(
        {str(x): {"reply_settings": "following", "community_id": "1"}},
        {x: {"reply_settings": None}},
        platforms={str(x): "x"},
    )
    assert merged == {str(x): {"community_id": "1"}}


def test_input_schema_takes_the_new_keys_and_leaves_the_values_to_the_network_model():
    """The request documents each network's choices but takes any string: the
    save's network model refuses a wrong one with the coded envelope (above),
    never a bare request-level 422."""
    from app.schemas.post import ConnectionPlatformSettingsInput

    value = ConnectionPlatformSettingsInput(reply_settings="following", reply_allow=["mention"])
    assert value.model_dump(exclude_unset=True) == {"reply_settings": "following", "reply_allow": ["mention"]}
    assert ConnectionPlatformSettingsInput(reply_control="friends").reply_control == "friends"
    schema = ConnectionPlatformSettingsInput.model_json_schema()["properties"]["reply_control"]
    assert schema["anyOf"][0]["enum"] == [
        "everyone", "accounts_you_follow", "mentioned_only", "parent_post_author_only", "followers_only",
    ]


def test_input_schema_carries_every_network_setting_key():
    """A key a network model declares but the request lacks is dropped before
    the save (S5-T3: Instagram's and Facebook's post_type never stored)."""
    from app.schemas.post import ConnectionPlatformSettingsInput

    assert PLATFORM_SETTING_KEYS <= set(ConnectionPlatformSettingsInput.model_fields)


def test_tiktok_draft_round_trip_preserves_options_without_claiming_consent():
    from app.schemas.post import ConnectionPlatformSettingsInput

    account = uuid4()
    values = {"post_type": "photo", "post_mode": "MEDIA_UPLOAD", "photo_cover_index": 2, "allow_comment": False}
    request = ConnectionPlatformSettingsInput(**values)
    saved = merge_platform_settings({}, {account: request.model_dump(exclude_unset=True)},
                                    platforms={str(account): "tiktok"})
    assert saved == {str(account): values}
    assert "consent" not in ConnectionPlatformSettingsInput.model_fields


def test_instagram_post_type_collaborators_and_feed_round_trip_through_the_save():
    from app.schemas.post import ConnectionPlatformSettingsInput

    ig = uuid4()
    value = ConnectionPlatformSettingsInput(post_type="reel", collaborators=["@ana", "bo"], share_to_feed=False)
    merged = merge_platform_settings(
        {}, {ig: value.model_dump(exclude_unset=True)}, platforms={str(ig): "instagram"},
    )
    assert merged == {str(ig): {"post_type": "reel", "collaborators": ["ana", "bo"], "share_to_feed": False}}
    with pytest.raises(CodedHTTPException):
        merge_platform_settings(
            {}, {ig: ConnectionPlatformSettingsInput(post_type="pin").model_dump(exclude_unset=True)},
            platforms={str(ig): "instagram"},
        )


@pytest.mark.parametrize("update", [
    {"trial_reel": "auto"}, {"trial_reel": "manual", "post_type": "post"}, {"trial_reel": "auto", "post_type": "story"},
])
def test_a_trial_without_the_reel_type_is_refused_never_sent_to_followers(update):
    ig = str(uuid4())
    with pytest.raises(CodedHTTPException) as refused:
        merge_platform_settings({}, {ig: update}, platforms={ig: "instagram"})
    assert refused.value.fields["errors"] == [{"field": "trial_reel", "code": "trial_needs_reel"}]


def test_a_trial_saves_with_its_reel_and_ends_when_the_type_changes():
    ig = str(uuid4())
    platforms = {ig: "instagram"}
    saved = merge_platform_settings({}, {ig: {"trial_reel": "auto", "post_type": "reel"}}, platforms=platforms)
    assert saved == {ig: {"trial_reel": "auto", "post_type": "reel"}}
    # Another setting keeps it; a change away from Reel ends it, whoever makes it.
    assert merge_platform_settings(saved, {ig: {"share_to_feed": False}}, platforms=platforms)[ig]["trial_reel"] == "auto"
    assert merge_platform_settings(saved, {ig: {"post_type": "story"}}, platforms=platforms) == {ig: {"post_type": "story"}}
    assert merge_platform_settings(saved, {ig: {"post_type": None}}, platforms=platforms) == {}


def test_a_reels_cover_ends_when_the_type_moves_off_reel():
    """The cover picture and frame mean something on a reel alone."""
    ig, cover = str(uuid4()), str(uuid4())
    platforms = {ig: "instagram"}
    saved = merge_platform_settings(
        {}, {ig: {"post_type": "reel", "thumbnail_media_id": cover, "video_cover_timestamp_ms": 1500}},
        platforms=platforms)
    assert saved == {ig: {"post_type": "reel", "thumbnail_media_id": cover, "video_cover_timestamp_ms": 1500}}
    assert merge_platform_settings(saved, {ig: {"share_to_feed": False}}, platforms=platforms)[ig]["thumbnail_media_id"] == cover
    assert merge_platform_settings(saved, {ig: {"post_type": "post"}}, platforms=platforms) == {ig: {"post_type": "post"}}


# ─── Bluesky gates ───────────────────────────────────────────────────────────


def test_tid_has_the_spec_shape():
    assert new_tid(0, 0) == "2222222222222"
    tid = new_tid()
    assert len(tid) == 13 and tid[0] in "234567abcdefghij"
    assert set(tid) <= set("234567abcdefghijklmnopqrstuvwxyz")
    assert new_tid(2_000_000, 0) > new_tid(1_000_000, 1023)  # sortable by time


def test_gate_records_follow_the_lexicons():
    uri, at = "at://did:plc:a/app.bsky.feed.post/3abc", "2026-11-14T00:00:00Z"
    assert gate_records({"reply_gate": "everyone", "allow_quotes": True}, post_uri=uri, created_at=at, is_root=True) == []
    nobody = gate_records({"reply_gate": "nobody"}, post_uri=uri, created_at=at, is_root=True)
    assert nobody == [(THREADGATE, {"$type": THREADGATE, "post": uri, "allow": [], "createdAt": at})]
    custom = gate_records(
        {"reply_gate": "custom", "reply_allow": ["mention", "following"], "allow_quotes": False},
        post_uri=uri, created_at=at, is_root=True,
    )
    assert [rec["$type"] for _, rec in custom] == [THREADGATE, POSTGATE]
    assert custom[0][1]["allow"] == [
        {"$type": f"{THREADGATE}#mentionRule"}, {"$type": f"{THREADGATE}#followingRule"},
    ]
    assert custom[1][1]["embeddingRules"] == [{"$type": f"{POSTGATE}#disableRule"}]


def test_a_reply_root_gets_no_threadgate_but_keeps_its_postgate():
    recs = gate_records(
        {"reply_gate": "nobody", "allow_quotes": False},
        post_uri="at://x/app.bsky.feed.post/r", created_at="t", is_root=False,
    )
    assert [coll for coll, _ in recs] == [POSTGATE]


def test_apply_writes_body_shares_one_rkey():
    record = {"$type": "app.bsky.feed.post", "text": "hi", "createdAt": "2026-11-14T00:00:00Z"}
    assert apply_writes_body("did:plc:a", record, {"reply_gate": "everyone"}, is_root=True, rkey="3abc") is None
    body = apply_writes_body("did:plc:a", record, {"reply_gate": "nobody", "allow_quotes": False}, is_root=True, rkey=new_tid())
    writes = body["writes"]
    assert body["repo"] == "did:plc:a"
    assert [w["collection"] for w in writes] == ["app.bsky.feed.post", THREADGATE, POSTGATE]
    rkey = writes[0]["rkey"]
    assert {w["rkey"] for w in writes} == {rkey}
    assert all(w["$type"] == "com.atproto.repo.applyWrites#create" for w in writes)
    assert writes[0]["value"] is record
    assert writes[1]["value"]["post"] == f"at://did:plc:a/app.bsky.feed.post/{rkey}"
