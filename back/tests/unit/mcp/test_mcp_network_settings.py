"""``network_settings`` on ``create_draft`` / ``update_draft``
— an account's own post settings, as the composer sets them.

``{connection_id: {field: value}}`` goes through the composer's one validator
(``post_variants.merge_platform_settings``, the network's model); only what is
passed changes, ``null`` clears; an id that is not an account of the draft, a
field the network has not, a value its model refuses and a cover that is not
the user's live library image are refused with nothing saved. Answers show each
account's settings off the defaults.
The REST half: ``tests/unit/api_v1/test_v1_network_settings.py``.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.schemas.post import ConnectionPlatformSettingsInput
from app.services.networks.registry import PROVIDERS
from tests.factories import make_bluesky_connection, make_connection, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import make_asset

pytestmark = pytest.mark.db

YOUTUBE = {
    "title": "Launch day", "privacy_status": "unlisted", "made_for_kids": False,
    "tags": ["launch", "#postory"], "category_id": "28", "notify_subscribers": False,
    "has_paid_product_placement": True,
}


@pytest.fixture()
def accounts(db, monkeypatch):
    user = make_user(db)
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    x = make_x_connection(db, user, platform_username="me_x")
    bsky = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    as_caller(monkeypatch, db, user)
    return user, yt, x, bsky


def _entry(db, post_id, conn) -> dict:
    db.expire_all()
    post = db.get(Post, uuid.UUID(post_id))
    return (post.per_connection_settings or {}).get(str(conn.id)) or {}


async def _create(**kw):
    from app.mcp.tools_drafts import create_draft

    kw.setdefault("parts", [{"text": "Launch day"}])
    return await create_draft(**kw)


async def _update(**kw):
    from app.mcp.tools_drafts import update_draft

    return await update_draft(**kw)


async def _refused(call, **kw) -> dict:
    with pytest.raises(ToolError) as raised:
        await call(**kw)
    return json.loads(str(raised.value))


def test_every_network_setting_is_a_save_field():
    """A setting the save input lacks would be dropped silently."""
    keys = set().union(*(p.setting_keys() for p in PROVIDERS.values()))
    assert keys <= set(ConnectionPlatformSettingsInput.model_fields)


async def test_youtube_settings_set_and_read_back(db, fake_redis, accounts):
    user, yt, _, _ = accounts
    cover = make_asset(db, user, name="cover.png")
    settings = {**YOUTUBE, "thumbnail_media_id": str(cover.id)}
    draft = (await _create(connection_ids=[str(yt.id)], network_settings={str(yt.id): settings}))["draft"]

    entry = _entry(db, draft["id"], yt)
    assert entry["title"] == "Launch day" and entry["privacy_status"] == "unlisted"
    assert entry["made_for_kids"] is False and entry["tags"] == ["launch", "postory"]
    assert entry["thumbnail_media_id"] == str(cover.id)
    shown = draft["network_settings"]
    assert shown["category_id"] == "28" and shown["notify_subscribers"] is False
    assert shown["has_paid_product_placement"] is True and shown["thumbnail_media_id"] == str(cover.id)
    codes = {issue["code"] for issue in draft["validation"]["issues"]}
    assert "setting_required" not in codes and not any(c.startswith("cover_") for c in codes)

    from app.mcp.tools_drafts import get_draft

    assert (await get_draft(post_id=draft["id"]))["draft"]["network_settings"] == shown


async def test_partial_update_keeps_the_rest_and_null_clears(db, fake_redis, accounts):
    _, yt, _, _ = accounts
    draft = (await _create(connection_ids=[str(yt.id)], network_settings={str(yt.id): YOUTUBE}))["draft"]

    body = await _update(post_id=draft["id"], network_settings={str(yt.id): {"title": "New title"}})
    entry = _entry(db, draft["id"], yt)
    assert entry["title"] == "New title" and entry["privacy_status"] == "unlisted" and entry["tags"]

    body = await _update(post_id=draft["id"], network_settings={str(yt.id): {"privacy_status": None, "title": ""}})
    entry = _entry(db, draft["id"], yt)
    assert entry.get("privacy_status") is None and entry.get("title") is None
    assert entry["made_for_kids"] is False
    assert "privacy_status" not in body["draft"]["network_settings"]
    missing = {i["field"] for i in body["draft"]["validation"]["issues"] if i["code"] == "setting_required"}
    assert missing == {"settings.title", "settings.privacy_status"}


async def test_unset_youtube_draft_lists_what_to_set(db, fake_redis, accounts):
    _, yt, _, _ = accounts
    draft = (await _create(connection_ids=[str(yt.id)]))["draft"]
    assert "network_settings" not in draft
    missing = {i["field"] for i in draft["validation"]["issues"] if i["code"] == "setting_required"}
    assert missing == {"settings.title", "settings.privacy_status", "settings.made_for_kids"}


async def test_an_id_not_of_the_draft_is_refused(db, fake_redis, accounts):
    user, yt, x, _ = accounts
    error = await _refused(_create, connection_ids=[str(yt.id)], network_settings={str(x.id): {"title": "t"}})
    assert error["code"] == "invalid_argument"
    assert [a["connection_id"] for a in error["accounts"]] == [str(yt.id)]
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


async def test_an_unknown_field_lists_the_networks_settings(db, fake_redis, accounts):
    user, yt, _, _ = accounts
    error = await _refused(_create, connection_ids=[str(yt.id)], network_settings={str(yt.id): {"reply_gate": "nobody"}})
    assert error["code"] == "invalid_argument" and error["fields"] == ["reply_gate"]
    assert "privacy_status" in error["settings"] and error["platform"] == "youtube"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


async def test_a_bad_value_is_network_settings_invalid(db, fake_redis, accounts):
    user, yt, _, _ = accounts
    for bad in ({"privacy_status": "friends"}, {"made_for_kids": "maybe"}, {"title": "a <b>"}):
        error = await _refused(_create, connection_ids=[str(yt.id)], network_settings={str(yt.id): bad})
        assert error["code"] == "network_settings_invalid", error
        assert error["platform"] == "youtube" and error["connection_id"] == str(yt.id)
        assert [e["field"] for e in error["errors"]] == list(bad)
    # One refusal names every bad field, the type error and the model's alike.
    error = await _refused(_create, connection_ids=[str(yt.id)],
                           network_settings={str(yt.id): {"privacy_status": "friends", "made_for_kids": "maybe"}})
    assert sorted(e["field"] for e in error["errors"]) == ["made_for_kids", "privacy_status"]
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


async def test_a_cover_that_is_not_the_users_live_image_is_refused(db, fake_redis, accounts):
    user, yt, _, _ = accounts
    other = make_user(db)
    theirs = make_asset(db, other, name="theirs.png")
    gone = make_asset(db, user, name="gone.png", deleted=True)
    video = make_asset(db, user, name="clip.mp4", media_type="video")
    for asset, code in ((theirs, "cover_unavailable"), (gone, "cover_unavailable"),
                        (video, "cover_unsupported_type")):
        error = await _refused(_create, connection_ids=[str(yt.id)],
                               network_settings={str(yt.id): {"thumbnail_media_id": str(asset.id)}})
        assert error["code"] == code and error["field"] == "thumbnail_media_id"
    assert db.query(Post).filter(Post.user_id == user.id).count() == 0


async def test_generic_on_two_other_networks(db, fake_redis, accounts):
    _, _, x, bsky = accounts
    body = await _create(connection_ids=[str(x.id), str(bsky.id)], network_settings={
        str(x.id): {"reply_settings": "following"},
        str(bsky.id): {"reply_gate": "custom", "reply_allow": ["mention"], "allow_quotes": False},
    })
    draft = body["draft"]
    by_id = {a["connection_id"]: a for a in draft["accounts"]}
    assert by_id[str(x.id)]["network_settings"] == {"reply_settings": "following"}
    assert by_id[str(bsky.id)]["network_settings"] == {
        "reply_gate": "custom", "reply_allow": ["mention"], "allow_quotes": False}

    # The stored rule (custom gate) still binds a partial edit: a gate rule alone is checked over it.
    error = await _refused(_update, post_id=draft["id"], network_settings={str(bsky.id): {"reply_allow": []}})
    assert error["code"] == "network_settings_invalid" and error["platform"] == "bluesky"
    await _update(post_id=draft["id"], network_settings={str(bsky.id): {"reply_gate": None}})
    assert _entry(db, draft["id"], bsky).get("reply_gate") is None
    assert _entry(db, draft["id"], x)["reply_settings"] == "following"


async def test_network_settings_win_over_the_calls_fields(db, fake_redis, accounts):
    _, _, x, _ = accounts
    draft = (await _create(connection_ids=[str(x.id)], community_id="123",
                           network_settings={str(x.id): {"community_id": "456"}}))["draft"]
    assert _entry(db, draft["id"], x)["community_id"] == "456"
    await _update(post_id=draft["id"], community_id="789", network_settings={str(x.id): {"community_id": "999"}})
    db.expire_all()
    post = db.get(Post, uuid.UUID(draft["id"]))
    assert post.community_id == "999" and _entry(db, draft["id"], x)["community_id"] == "999"


async def test_posts_items_take_their_own_or_the_calls(db, fake_redis, accounts):
    user, yt, _, _ = accounts
    body = await _create(
        parts=None, connection_ids=[str(yt.id)], network_settings={str(yt.id): {"title": "Shared"}},
        posts=[{"parts": [{"text": "one"}]},
               {"parts": [{"text": "two"}], "network_settings": {str(yt.id): {"title": "Own"}}}],
    )
    first, second = (d["id"] for d in body["drafts"])
    assert (_entry(db, first, yt)["title"], _entry(db, second, yt)["title"]) == ("Shared", "Own")

    error = await _refused(_create, parts=None, connection_ids=[str(yt.id)], posts=[
        {"parts": [{"text": "a"}]}, {"parts": [{"text": "b"}], "network_settings": {str(yt.id): {"privacy_status": "x"}}}])
    assert error["code"] == "network_settings_invalid" and error["post"] == 1
    assert db.query(Post).filter(Post.user_id == user.id).count() == 2  # the first call's two only
