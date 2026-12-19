"""Who-may-reply settings reach the network on the ROOT part only.

Boundary: a real post with its account's settings in ``per_connection_settings``,
the real ``delivery.publish_part`` → provider → connector path, a real DB. Only
the networks' HTTP (respx / the PDS transport), token freshness and sleeps are
faked. Each test sends part 1 and then part 2 as a reply to it, and reads what
crossed the wire.
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.services.publish.delivery import publish_part
from tests.factories import (
    make_bluesky_connection,
    make_post,
    make_threads_connection,
    make_x_connection,
)
from tests.support.fakes.http import mock_threads_graph

pytestmark = pytest.mark.integration


async def _send_two_parts(db, conn, post, *, first_reply_to=None):
    """Part 1 (optionally itself a reply to someone else's post), then part 2 chained to it."""
    first = await publish_part(
        db, platform=conn.platform, user_id=conn.user_id, connection_id=conn.id,
        text="part one", post_id=post.id, media_ids=[], reply_to=first_reply_to, is_first=True,
        finish_prepare=db.commit,
    )
    parent = first.get("thread_id") or first.get("tweet_id")
    await publish_part(
        db, platform=conn.platform, user_id=conn.user_id, connection_id=conn.id,
        text="part two", post_id=post.id, media_ids=[], reply_to=parent, is_first=False,
        finish_prepare=db.commit,
    )


# ─── X ───────────────────────────────────────────────────────────────────────


@pytest.fixture()
def x_tweets(mock_http):
    bodies: list[dict] = []

    def _tweet(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(201, json={"data": {"id": f"tw{len(bodies)}"}})

    mock_http.post("https://api.x.com/2/tweets").mock(side_effect=_tweet)
    return bodies


async def test_x_reply_settings_only_on_the_root_tweet(db, user, x_tweets):
    conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id,
                     per_connection_settings={str(conn.id): {"reply_settings": "following"}})
    db.commit()

    await _send_two_parts(db, conn, post)

    assert x_tweets[0]["reply_settings"] == "following"
    assert "reply_settings" not in x_tweets[1]
    assert x_tweets[1]["reply"] == {"in_reply_to_tweet_id": "tw1"}


async def test_x_default_sends_no_reply_settings(db, user, x_tweets):
    conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id)
    db.commit()

    await _send_two_parts(db, conn, post)

    assert all("reply_settings" not in body for body in x_tweets)


async def test_x_reply_post_root_keeps_the_default(db, user, x_tweets):
    """A first part that answers someone else's tweet starts no thread of ours."""
    conn = make_x_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id,
                     per_connection_settings={str(conn.id): {"reply_settings": "verified"}})
    db.commit()

    await _send_two_parts(db, conn, post, first_reply_to="1999")

    assert all("reply_settings" not in body for body in x_tweets)


# ─── Threads ─────────────────────────────────────────────────────────────────

UID = "tuid-reply"


@pytest.fixture()
def threads_graph(mock_http, monkeypatch):
    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_sleep(*a, **k):
        return None

    monkeypatch.setattr("app.services.token_refresh.ensure_threads_token_fresh", _fresh)
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    containers = mock_threads_graph(mock_http, f"/v1.0/{UID}/threads", {"id": "cid"}, method="POST")
    published = iter(["th-1", "th-2"])
    mock_http.post(f"https://graph.threads.net/v1.0/{UID}/threads_publish").mock(
        side_effect=lambda request: httpx.Response(200, json={"id": next(published)}),
    )
    mock_http.get(url__regex=r"https://graph\.threads\.net/v1\.0/th-\d").mock(
        return_value=httpx.Response(200, json={"permalink": "https://threads.net/p/x"}),
    )
    return containers


def _forms(route) -> list[dict]:
    return [{k: v[0] for k, v in parse_qs(call.request.content.decode()).items()} for call in route.calls]


async def test_threads_reply_control_only_on_the_root_container(db, user, threads_graph):
    conn = make_threads_connection(db, user, platform_user_id=UID, reply_permission=True)
    post = make_post(db, user, social_connection_id=conn.id,
                     per_connection_settings={str(conn.id): {"reply_control": "mentioned_only"}})
    db.commit()

    await _send_two_parts(db, conn, post)

    first, second = _forms(threads_graph)
    assert first["reply_control"] == "mentioned_only"
    assert "reply_control" not in second
    assert second["reply_to_id"] == "th-1"


async def test_threads_default_sends_no_reply_control(db, user, threads_graph):
    conn = make_threads_connection(db, user, platform_user_id=UID, reply_permission=True)
    post = make_post(db, user, social_connection_id=conn.id)
    db.commit()

    await _send_two_parts(db, conn, post)

    assert all("reply_control" not in form for form in _forms(threads_graph))


# ─── Bluesky ─────────────────────────────────────────────────────────────────


@pytest.fixture()
def pds_calls(monkeypatch):
    calls: list[tuple[str, dict]] = []

    async def _fresh(connection, db, **kwargs):
        return True

    async def _no_facets(text):
        return []

    def pds(method, url, session_user, *, body=None, params=None):
        name = url.rsplit(".", 1)[-1]
        calls.append((name, body))
        if name == "applyWrites":
            uri = f"at://{body['repo']}/app.bsky.feed.post/{body['writes'][0]['rkey']}"
            return httpx.Response(200, json={"results": [{"uri": uri, "cid": "root-cid"}]}), "n"
        if name == "getRecord":
            return httpx.Response(200, json={"uri": "x", "cid": "root-cid", "value": {}}), "n"
        return httpx.Response(200, json={"uri": "at://did:plc:a/app.bsky.feed.post/reply", "cid": "c2"}), "n"

    monkeypatch.setattr("app.services.token_refresh.ensure_bluesky_token_fresh", _fresh)
    monkeypatch.setattr("app.services.bluesky.facets.build_facets", _no_facets)
    monkeypatch.setattr("app.services.bluesky.oauth.pds_authed_req", pds)
    return calls


async def test_bluesky_root_and_gates_in_one_apply_writes_reply_carries_none(db, user, pds_calls):
    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id, per_connection_settings={
        str(conn.id): {"reply_gate": "custom", "reply_allow": ["follower"], "allow_quotes": False},
    })
    db.commit()

    await _send_two_parts(db, conn, post)

    names = [name for name, _ in pds_calls]
    assert names == ["applyWrites", "getRecord", "createRecord"]
    batch = pds_calls[0][1]
    writes = batch["writes"]
    assert [w["collection"] for w in writes] == [
        "app.bsky.feed.post", "app.bsky.feed.threadgate", "app.bsky.feed.postgate",
    ]
    rkey = writes[0]["rkey"]
    assert all(w["rkey"] == rkey for w in writes)
    root_uri = f"at://{conn.platform_user_id}/app.bsky.feed.post/{rkey}"
    assert writes[1]["value"]["post"] == root_uri
    assert writes[1]["value"]["allow"] == [{"$type": "app.bsky.feed.threadgate#followerRule"}]
    assert writes[2]["value"]["embeddingRules"] == [{"$type": "app.bsky.feed.postgate#disableRule"}]
    reply = pds_calls[2][1]
    assert reply["collection"] == "app.bsky.feed.post"
    assert reply["record"]["reply"]["parent"]["uri"] == root_uri


async def test_bluesky_default_uses_create_record_only(db, user, pds_calls):
    conn = make_bluesky_connection(db, user)
    post = make_post(db, user, social_connection_id=conn.id)
    db.commit()

    await _send_two_parts(db, conn, post)

    assert [name for name, _ in pds_calls] == ["createRecord", "getRecord", "createRecord"]


# ─── the composer API stores and refuses them ────────────────────────────────


def test_composer_api_saves_each_networks_reply_setting(client, user_token, test_user, db):
    x = make_x_connection(db, test_user)
    threads = make_threads_connection(db, test_user)
    bsky = make_bluesky_connection(db, test_user)
    headers = {"Authorization": f"Bearer {user_token}"}

    created = client.post("/api/posts", headers=headers, json={
        "content": "shared",
        "social_connection_id": str(x.id),
        "connection_platform_settings": {
            str(x.id): {"reply_settings": "mentionedUsers", "reply_control": "followers_only"},
            str(threads.id): {"reply_control": "followers_only"},
        },
    })
    assert created.status_code == 201, created.text
    post_id = created.json()["id"]
    settings = created.json()["per_connection_settings"]
    # The primary also mirrors its top-level legacy fields; the other network's key is dropped.
    assert settings[str(x.id)]["reply_settings"] == "mentionedUsers"
    assert "reply_control" not in settings[str(x.id)]
    assert settings[str(threads.id)] == {"reply_control": "followers_only"}

    updated = client.put(f"/api/posts/{post_id}", headers=headers, json={
        "connection_platform_settings": {
            str(bsky.id): {"reply_gate": "nobody", "allow_quotes": False},
        },
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["per_connection_settings"][str(bsky.id)] == {
        "reply_gate": "nobody", "allow_quotes": False,
    }


def test_composer_api_refuses_bad_values_with_codes(client, user_token, test_user, db):
    x = make_x_connection(db, test_user)
    bsky = make_bluesky_connection(db, test_user)
    headers = {"Authorization": f"Bearer {user_token}"}

    unknown = client.post("/api/posts", headers=headers, json={
        "content": "shared", "social_connection_id": str(x.id),
        "connection_platform_settings": {str(x.id): {"reply_settings": "friends"}},
    })
    assert unknown.status_code == 422, unknown.text
    refused = unknown.json()
    assert refused["code"] == "network_settings_invalid"
    assert refused["platform"] == "x"
    assert refused["errors"] == [{"field": "reply_settings", "code": "literal_error"}]

    # The same envelope on an edit, and on the Bluesky lists.
    draft = client.post("/api/posts", headers=headers, json={
        "content": "shared", "social_connection_id": str(bsky.id),
    })
    assert draft.status_code in (200, 201), draft.text
    bad_rule = client.put(f"/api/posts/{draft.json()['id']}", headers=headers, json={
        "connection_platform_settings": {str(bsky.id): {"reply_gate": "custom", "reply_allow": ["friends"]}},
    })
    assert bad_rule.status_code == 422, bad_rule.text
    assert bad_rule.json()["code"] == "network_settings_invalid"
    assert bad_rule.json()["errors"] == [{"field": "reply_allow.0", "code": "literal_error"}]

    no_group = client.post("/api/posts", headers=headers, json={
        "content": "shared", "social_connection_id": str(bsky.id),
        "connection_platform_settings": {str(bsky.id): {"reply_gate": "custom"}},
    })
    assert no_group.status_code == 422, no_group.text
    body = no_group.json()
    assert body["code"] == "network_settings_invalid"
    assert body["platform"] == "bluesky"
    assert body["errors"] == [{"field": "__root__", "code": "reply_allow_required"}]
