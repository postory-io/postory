"""One post for several accounts is ONE draft.

In a real Claude chat "a post for all three" became three
drafts, while the app already holds one Post for many accounts — the shared
copy on the Post, an account's own copy and settings in
``per_connection_settings[<id>]``. So ``create_draft`` takes ``connection_ids``
(the first is the primary, every other one is marked ``target``) and
``versions`` (an account's own text); ``get_draft`` counts each account on its
own platform; ``list_drafts`` lists the draft under each of its accounts. The
guard that refused the same text on a second account is gone, and a
one-account draft answers exactly as before.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastmcp.exceptions import ToolError

from app.models.post import Post
from app.services.post_variants import TARGET_KEY, draft_target_ids, retarget_settings
from tests.factories import (
    make_bluesky_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

_AT = datetime(2026, 1, 1, tzinfo=timezone.utc)
TEXT = "Our new feature is live"


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def trio(db, monkeypatch):
    """X (Premium: 25,000), Threads and Bluesky accounts, no default."""
    user = make_user(db)
    x = make_x_connection(db, user, platform_user_id="1", platform_username="me_x",
                          verified_type="blue", created_at=_AT)
    threads = make_threads_connection(db, user, platform_username="me_threads",
                                      created_at=_AT + timedelta(seconds=1))
    bluesky = make_bluesky_connection(db, user, platform_username="me.bsky.social",
                                      created_at=_AT + timedelta(seconds=2))
    as_caller(monkeypatch, db, user)
    return SimpleNamespace(user=user, x=x, threads=threads, bluesky=bluesky,
                           all=[str(x.id), str(threads.id), str(bluesky.id)])


def _posts(db, user) -> list[Post]:
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id).all()


def _post(db, draft) -> Post:
    db.expire_all()
    return db.get(Post, uuid.UUID(draft["id"]))


async def _create(**kw):
    from app.mcp.tools_drafts import create_draft

    kw.setdefault("parts", [{"text": TEXT}])
    return await create_draft(**kw)


async def _update(**kw):
    from app.mcp.tools_drafts import update_draft

    return await update_draft(**kw)


async def _get(post_id):
    from app.mcp.tools_drafts import get_draft

    return (await get_draft(post_id=post_id))["draft"]


# --------------------------------------------------------------------------- #
# create
# --------------------------------------------------------------------------- #
async def test_one_call_saves_one_draft_for_three_accounts(db, fake_redis, trio):
    body = await _create(connection_ids=[str(trio.bluesky.id), str(trio.x.id),
                                         str(trio.threads.id), str(trio.x.id)])
    draft = body["draft"]

    [post] = _posts(db, trio.user)
    # The first named is the primary; the others are marked, once each.
    assert post.social_connection_id == trio.bluesky.id
    settings = post.per_connection_settings
    assert settings[str(trio.x.id)][TARGET_KEY] is True
    assert settings[str(trio.threads.id)][TARGET_KEY] is True
    assert TARGET_KEY not in settings.get(str(trio.bluesky.id), {})
    # Primary first, then X, Threads, Bluesky.
    assert [a["connection_id"] for a in draft["accounts"]] == [
        str(trio.bluesky.id), str(trio.x.id), str(trio.threads.id)]
    assert [a["label"] for a in draft["accounts"]] == [
        "@me.bsky.social · Bluesky", "@me_x · X", "@me_threads · Threads"]
    # The top level stays the primary's for old readers; the shared parts
    # carry no count (no single platform), each account its own.
    assert (draft["connection_id"], draft["platform"]) == (str(trio.bluesky.id), "bluesky")
    assert draft["parts"] == [{"n": 1, "id": None, "media_ids": []}]
    x_entry = draft["accounts"][1]
    assert x_entry["own_text"] is False and "text" not in x_entry
    assert x_entry["parts"] == [{"n": 1, "chars": len(TEXT), "limit": 25000, "fits": True}]
    # `acting_as` names the primary and lists the others.
    assert body["acting_as"]["bluesky"] == "me.bsky.social"
    assert body["acting_as"]["also"] == ["@me_x · X", "@me_threads · Threads"]


async def test_none_named_takes_the_default_or_asks(db, fake_redis, trio):
    with pytest.raises(ToolError) as raised:
        await _create()
    assert _error(raised)["code"] == "account_choice_required"
    assert "connection_ids" in _error(raised)["hint"]
    assert _posts(db, trio.user) == []

    trio.user.mcp_default_connection_id = trio.threads.id
    db.flush()
    draft = (await _create())["draft"]
    assert draft["connection_id"] == str(trio.threads.id)
    assert "accounts" not in draft


async def test_a_stale_catalog_still_works(db, fake_redis, trio):
    # `connection_id` folds into the list; `for_several_accounts` is ignored.
    draft = (await _create(connection_id=str(trio.threads.id),
                           for_several_accounts=True))["draft"]
    assert draft["connection_id"] == str(trio.threads.id)
    assert "accounts" not in draft
    # The same text on another account is no longer refused (is gone).
    again = (await _create(connection_id=str(trio.x.id)))["draft"]
    assert again["connection_id"] == str(trio.x.id)
    # Both at once: the alias first, as the primary.
    both = (await _create(connection_id=str(trio.x.id),
                          connection_ids=[str(trio.bluesky.id)]))["draft"]
    assert [a["connection_id"] for a in both["accounts"]] == [
        str(trio.x.id), str(trio.bluesky.id)]


async def test_separate_drafts_when_the_user_asks(db, fake_redis, trio):
    # "if I ask for separate drafts, it will work
    # correctly?" One draft is the default; asked for separate ones, the AI
    # makes one `create_draft` per account with the SAME text, and each call
    # saves its own one-account draft — no refusal, no merge.
    first = (await _create(connection_ids=[str(trio.x.id)]))["draft"]
    second = (await _create(connection_ids=[str(trio.threads.id)]))["draft"]

    assert first["id"] != second["id"]
    assert (first["connection_id"], second["connection_id"]) == (
        str(trio.x.id), str(trio.threads.id))
    assert "accounts" not in first and "accounts" not in second
    posts = _posts(db, trio.user)
    assert {p.id for p in posts} == {uuid.UUID(first["id"]), uuid.UUID(second["id"])}
    for post in posts:
        assert draft_target_ids(post) == [str(post.social_connection_id)]


async def test_hidden_params_are_accepted_but_not_advertised():
    from app.mcp.server import mcp

    async def props(name):
        tool = await mcp.get_tool(name)
        return tool.to_mcp_tool().model_dump(by_alias=True)["inputSchema"]["properties"]

    create = await props("create_draft")
    assert "connection_ids" in create and "versions" in create
    assert "connection_id" not in create and "for_several_accounts" not in create
    update = await props("update_draft")
    assert "connection_ids" in update and "connection_id" not in update


async def test_a_named_account_must_be_the_users_own(db, fake_redis, trio):
    other = make_x_connection(db, make_user(db), platform_user_id="9")
    with pytest.raises(ToolError) as raised:
        await _create(connection_ids=[str(trio.x.id), str(other.id)])
    assert _error(raised)["code"] == "not_found"
    assert _posts(db, trio.user) == []


async def test_versions_on_create(db, fake_redis, trio):
    draft = (await _create(
        connection_ids=trio.all,
        versions=[
            {"connection_id": str(trio.threads.id),
             "parts": [{"text": "Threads copy"}, {"text": "and a second part"}]},
            # Equal to the shared copy: not stored, the account inherits.
            {"connection_id": str(trio.bluesky.id), "parts": [{"text": TEXT}]},
        ],
    ))["draft"]
    settings = _post(db, draft).per_connection_settings
    assert settings[str(trio.threads.id)]["parts_override"] == [
        "Threads copy", "and a second part"]
    assert "parts_override" not in settings[str(trio.bluesky.id)]
    own = {a["platform"]: a["own_text"] for a in draft["accounts"]}
    assert own == {"x": False, "threads": True, "bluesky": False}

    full = await _get(draft["id"])
    threads = next(a for a in full["accounts"] if a["platform"] == "threads")
    assert threads["text"] == ["Threads copy", "and a second part"]
    assert [p["n"] for p in threads["parts"]] == [1, 2]
    assert all("text" not in a for a in full["accounts"] if not a["own_text"])
    # The shared copy is what top-level parts hold.
    assert [p["text"] for p in full["parts"]] == [TEXT]


async def test_a_version_for_another_account_is_refused(db, fake_redis, trio):
    with pytest.raises(ToolError) as raised:
        await _create(connection_ids=[str(trio.x.id)],
                      versions=[{"connection_id": str(trio.threads.id),
                                 "parts": [{"text": "hi"}]}])
    assert _error(raised)["code"] == "invalid_argument"
    assert _posts(db, trio.user) == []


async def test_platform_settings_go_to_their_platform(db, fake_redis, trio):
    draft = (await _create(connection_ids=[str(trio.bluesky.id), str(trio.x.id),
                                           str(trio.threads.id)],
                           topic_tag="Postory", community_id="123",
                           share_with_followers=False))["draft"]
    post = _post(db, draft)
    settings = post.per_connection_settings
    assert settings[str(trio.threads.id)]["topic_tag"] == "Postory"
    assert "community_id" not in settings[str(trio.threads.id)]
    assert settings[str(trio.x.id)]["community_id"] == "123"
    assert settings[str(trio.x.id)]["share_with_followers"] is False
    assert "topic_tag" not in settings[str(trio.x.id)]
    # A Bluesky primary never carries a Threads tag.
    assert post.topic_tag is None
    tags = {a["platform"]: a.get("topic_tag") for a in draft["accounts"]}
    assert tags["threads"] == "Postory"

    # Refused only when no account of the draft can use it.
    with pytest.raises(ToolError) as raised:
        await _create(parts=[{"text": "other"}],
                      connection_ids=[str(trio.x.id), str(trio.bluesky.id)],
                      topic_tag="Postory")
    assert _error(raised)["code"] == "invalid_argument"


async def test_each_account_reports_its_own_fit(db, fake_redis, trio):
    long_text = "word " * 104  # 520 characters
    draft = (await _create(parts=[{"text": long_text.strip()}],
                           connection_ids=trio.all))["draft"]
    fits = {a["platform"]: a["parts"][0] for a in draft["accounts"]}
    assert fits["x"]["fits"] is True and fits["x"]["limit"] == 25000
    assert fits["threads"]["fits"] is False and fits["threads"]["limit"] == 500
    assert fits["bluesky"]["fits"] is False and fits["bluesky"]["limit"] == 300
    assert fits["threads"]["over_by"] == fits["threads"]["chars"] - 500

    full = await _get(draft["id"])
    assert full["validation"]["ok"] is False
    blocked = {issue["connection_id"] for issue in full["validation"]["issues"]}
    assert blocked == {str(trio.threads.id), str(trio.bluesky.id)}
    by_platform = {a["platform"]: a for a in full["accounts"]}
    assert by_platform["x"]["issues"] == []
    assert by_platform["threads"]["issues"] and by_platform["bluesky"]["issues"]
    assert "chars" not in full["parts"][0]


async def test_an_idempotent_replay_returns_the_same_draft(db, fake_redis, trio):
    key = str(uuid.uuid4())
    made = await _create(connection_ids=trio.all, idempotency_key=key)
    replay = await _create(connection_ids=trio.all, idempotency_key=key)
    assert replay["replayed"] is True
    assert replay["draft"]["id"] == made["draft"]["id"]
    assert len(replay["draft"]["accounts"]) == 3
    assert len(_posts(db, trio.user)) == 1


async def test_a_one_account_draft_answers_as_before(db, fake_redis, trio):
    body = await _create(connection_ids=[str(trio.x.id)])
    draft = body["draft"]
    assert "accounts" not in draft
    assert set(draft) == {
        "id", "status", "created_via", "connection_id", "handle", "parts",
        "community_id", "share_with_followers", "event_date", "created_at",
        "updated_at", "delivered_to", "schedules", "validation", "platform", "url",
        "media_count",
    }
    assert draft["parts"] == [{"n": 1, "id": None, "media_ids": [],
                               "chars": len(TEXT), "limit": 25000, "fits": True}]
    assert "connection_id" not in json.dumps(draft["validation"])
    assert "also" not in body["acting_as"]
    assert _post(db, draft).per_connection_settings == {
        str(trio.x.id): {"topic_tag": None, "community_id": None,
                         "share_with_followers": True, "is_ghost": False}}


# --------------------------------------------------------------------------- #
# update
# --------------------------------------------------------------------------- #
async def test_update_adds_and_removes_accounts(db, fake_redis, trio):
    draft = (await _create(
        connection_ids=[str(trio.x.id), str(trio.threads.id)],
        versions=[{"connection_id": str(trio.threads.id), "parts": [{"text": "T"}]}],
        topic_tag="Postory",
    ))["draft"]

    swapped = (await _update(post_id=draft["id"],
                             connection_ids=[str(trio.x.id), str(trio.bluesky.id)]))["draft"]
    settings = _post(db, draft).per_connection_settings
    # Threads left: its marker, version and tag with it.
    assert str(trio.threads.id) not in settings
    assert settings[str(trio.bluesky.id)][TARGET_KEY] is True
    assert [a["platform"] for a in swapped["accounts"]] == ["x", "bluesky"]

    # One account left, a new primary: the old one's entry goes.
    single = (await _update(post_id=draft["id"],
                            connection_ids=[str(trio.bluesky.id)]))["draft"]
    post = _post(db, draft)
    assert post.social_connection_id == trio.bluesky.id
    assert str(trio.x.id) not in (post.per_connection_settings or {})
    assert TARGET_KEY not in (post.per_connection_settings or {}).get(str(trio.bluesky.id), {})
    assert "accounts" not in single and single["platform"] == "bluesky"
    assert [p["n"] for p in single["parts"]] == [1]


async def test_update_sets_and_clears_a_version(db, fake_redis, trio):
    draft = (await _create(connection_ids=trio.all))["draft"]
    await _update(post_id=draft["id"], versions=[
        {"connection_id": str(trio.bluesky.id), "parts": [{"text": "Short one"}]}])
    entry = _post(db, draft).per_connection_settings[str(trio.bluesky.id)]
    assert entry["parts_override"] == ["Short one"] and entry[TARGET_KEY] is True

    # Editing the shared text leaves the account's own copy alone.
    edited = (await _update(post_id=draft["id"], parts=[{"text": "New shared"}]))["draft"]
    blue = next(a for a in edited["accounts"] if a["platform"] == "bluesky")
    assert blue["own_text"] is True and blue["parts"][0]["chars"] == len("Short one")

    cleared = (await _update(post_id=draft["id"], versions=[
        {"connection_id": str(trio.bluesky.id), "use_shared_text": True}]))["draft"]
    entry = _post(db, draft).per_connection_settings[str(trio.bluesky.id)]
    assert "parts_override" not in entry and entry[TARGET_KEY] is True
    assert len(cleared["accounts"]) == 3

    with pytest.raises(ToolError) as raised:
        await _update(post_id=draft["id"], versions=[
            {"connection_id": str(trio.bluesky.id)}])
    assert _error(raised)["code"] == "invalid_argument"


async def test_update_platform_settings_by_platform(db, fake_redis, trio):
    draft = (await _create(connection_ids=[str(trio.bluesky.id), str(trio.threads.id),
                                           str(trio.x.id)]))["draft"]
    await _update(post_id=draft["id"], topic_tag="News", community_id="77")
    post = _post(db, draft)
    settings = post.per_connection_settings
    assert settings[str(trio.threads.id)]["topic_tag"] == "News"
    assert settings[str(trio.x.id)]["community_id"] == "77"
    assert post.topic_tag is None

    await _update(post_id=draft["id"], topic_tag="")
    assert _post(db, draft).per_connection_settings[str(trio.threads.id)]["topic_tag"] is None


async def test_nothing_to_change_names_the_new_fields(db, fake_redis, trio):
    draft = (await _create(connection_ids=[str(trio.x.id)]))["draft"]
    with pytest.raises(ToolError) as raised:
        await _update(post_id=draft["id"])
    message = _error(raised)["message"]
    assert "connection_ids" in message and "versions" in message


# --------------------------------------------------------------------------- #
# list
# --------------------------------------------------------------------------- #
async def test_list_drafts_shows_the_draft_under_each_account(db, fake_redis, trio):
    from app.mcp.tools_drafts import list_drafts

    multi = (await _create(connection_ids=trio.all))["draft"]
    single = (await _create(parts=[{"text": "only threads"}],
                            connection_ids=[str(trio.threads.id)]))["draft"]

    on_bluesky = (await list_drafts(connection_id=str(trio.bluesky.id)))["items"]
    assert [item["id"] for item in on_bluesky] == [multi["id"]]
    assert on_bluesky[0]["targets"] == [
        {"connection_id": str(trio.x.id), "platform": "x", "handle": "me_x"},
        {"connection_id": str(trio.threads.id), "platform": "threads", "handle": "me_threads"},
        {"connection_id": str(trio.bluesky.id), "platform": "bluesky",
         "handle": "me.bsky.social"},
    ]
    assert "target" not in on_bluesky[0]

    on_threads = {item["id"]: item for item in
                  (await list_drafts(connection_id=str(trio.threads.id)))["items"]}
    assert set(on_threads) == {multi["id"], single["id"]}
    assert on_threads[single["id"]]["target"]["platform"] == "threads"
    assert "targets" not in on_threads[single["id"]]

    # The default account's list holds the drafts it is part of.
    trio.user.mcp_default_connection_id = trio.bluesky.id
    db.flush()
    assert [item["id"] for item in (await list_drafts())["items"]] == [multi["id"]]


# --------------------------------------------------------------------------- #
# the stored marker, against the web's saves and a disconnect
# --------------------------------------------------------------------------- #
async def test_a_web_save_keeps_the_marker(db, fake_redis, trio):
    from app.schemas.post import ConnectionPlatformSettingsInput, UpdatePostRequest
    from app.services import posts as posts_service

    draft = (await _create(connection_ids=trio.all))["draft"]
    posts_service.update_post(db, trio.user, uuid.UUID(draft["id"]), UpdatePostRequest(
        content="Web edit",
        connection_content_overrides={trio.threads.id: "Web threads copy"},
        connection_platform_settings={
            trio.threads.id: ConnectionPlatformSettingsInput(topic_tag="Web"),
            trio.bluesky.id: ConnectionPlatformSettingsInput(topic_tag="dropped"),
        },
    ))
    settings = _post(db, draft).per_connection_settings
    assert settings[str(trio.threads.id)][TARGET_KEY] is True
    assert settings[str(trio.threads.id)]["topic_tag"] == "Web"
    assert settings[str(trio.bluesky.id)] == {TARGET_KEY: True}
    assert len((await _get(draft["id"]))["accounts"]) == 3


async def test_a_disconnected_account_drops_out(db, fake_redis, trio):
    draft = (await _create(connection_ids=trio.all))["draft"]
    db.delete(trio.bluesky)
    db.flush()
    accounts = (await _get(draft["id"]))["accounts"]
    assert [a["platform"] for a in accounts] == ["x", "threads"]
    # The next save that touches versions prunes the dead key too.
    await _update(post_id=draft["id"], versions=[
        {"connection_id": str(trio.threads.id), "parts": [{"text": "T"}]}])
    assert str(trio.bluesky.id) not in _post(db, draft).per_connection_settings


# --------------------------------------------------------------------------- #
# the helpers
# --------------------------------------------------------------------------- #
def test_draft_target_ids_and_retarget():
    p, a, b, c = "p", "a", "b", "c"
    post = SimpleNamespace(social_connection_id=p, per_connection_settings={
        p: {"topic_tag": None},
        a: {TARGET_KEY: True},
        b: {"parts_override": ["own"]},
        c: {"topic_tag": "settings only"},
    })
    assert draft_target_ids(post) == [p, a, b]
    conns = {key: SimpleNamespace(platform=plat, platform_username=handle)
             for key, plat, handle in [(p, "x", "z"), (a, "bluesky", "a"), (b, "x", "b")]}
    assert draft_target_ids(post, conns) == [p, b, a]

    # `a` becomes the primary (no marker, nothing else: no entry), `c` is
    # marked, `p` and `b` left the draft and lose their entries.
    moved = retarget_settings(post.per_connection_settings, [a, c], previous_ids=[p, a, b])
    assert moved == {c: {"topic_tag": "settings only", TARGET_KEY: True}}
