"""Instagram and Facebook Page data, read back.

* every link on a received comment opens on the connection's own network — the
  stored permalink, the archived post's permalink for its parent, or none —
  never an x.com link built from a Graph id;
* an answer Postory sent to a comment shows its text ("Your answer");
* the connection detail carries every profile count the refresh read;
* an owner who lost preview access is refused the data routes, 403
  ``network_not_available``, as MCP refuses them.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app import edition
from app.models.post import Post
from app.models.x_import import XImportedPost
from app.models.x_received_reply import XReceivedReply
from app.services.networks.registry import NETWORK_NOT_AVAILABLE
from app.services.x_data import received_read, writeback
from tests.factories import auth_headers, grant_channels, make_connection, make_user, make_x_connection

pytestmark = pytest.mark.db

_WHEN = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=1)
IG_POST = "https://www.instagram.com/p/ABC123/"
FB_POST = "https://www.facebook.com/100000000000001/posts/2222"
FB_COMMENT = "https://www.facebook.com/100000000000001/posts/2222?comment_id=3333"


def _instagram(db, user):
    return make_connection(
        db, user, platform="instagram", platform_user_id="17841400000000001", platform_username="me",
        platform_auth_meta=json.dumps({"auth_variant": "instagram_login"}), auth_version="oauth2",
        token_expires_at=None, followers_count=120, following_count=80, tweet_count=34,
    )


def _page(db, user):
    return make_connection(
        db, user, platform="facebook", platform_user_id="100000000000001", platform_username="reverie.example",
        platform_auth_meta=json.dumps({"page_id": "100000000000001"}), auth_version="oauth2",
        token_expires_at=None, followers_count=6100, following_count=None, tweet_count=None,
    )


def _post(db, conn, pid, permalink):
    db.add(XImportedPost(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=pid,
        text="photo post", posted_at=_WHEN, permalink=permalink,
        likes=1, replies=1, reposts=0, quotes=0, views=0,
    ))
    db.flush()


def _comment(db, conn, cid, parent, permalink, **extra):
    row = XReceivedReply(
        user_id=conn.user_id, social_connection_id=conn.id, platform_post_id=cid,
        parent_post_id=parent, parent_kind="post", conversation_id=parent, text="love it",
        author_username="fan", posted_at=_WHEN + timedelta(minutes=5), permalink=permalink, **extra,
    )
    db.add(row)
    db.flush()
    return row


def _links(item: dict) -> list:
    answer = item.get("my_answer") or {}
    return [item["permalink"], item["in_reply_to"]["permalink"], answer.get("permalink")]


def test_an_instagram_comment_links_only_to_instagram(db):
    user = make_user(db, is_app_reviewer=True)
    ig = _instagram(db, user)
    _post(db, ig, "17900000000000001", IG_POST)
    _comment(db, ig, "17800000000000001", "17900000000000001", IG_POST,
             answered_reply_id="17800000000000009", answered_at=_WHEN + timedelta(hours=1))
    # A comment the walk stored without its post's link: no link, never X's.
    _comment(db, ig, "17800000000000002", "17900000000000077", None)

    page = received_read.list_content(db, ig.id)
    by_id = {i["id"]: i for i in page["items"]}
    first = by_id["17800000000000001"]
    assert first["permalink"] == IG_POST
    assert first["in_reply_to"]["permalink"] == IG_POST, "the parent is the archived post"
    assert first["my_answer"]["permalink"] is None, "a Graph id builds no URL"
    assert _links(by_id["17800000000000002"]) == [None, None, None]
    for item in page["items"]:
        assert not any("x.com" in (link or "") for link in _links(item))


def test_a_facebook_comment_links_to_facebook(db):
    user = make_user(db, is_app_reviewer=True)
    fb = _page(db, user)
    _post(db, fb, "100000000000001_2222", FB_POST)
    _comment(db, fb, "2222_3333", "100000000000001_2222", FB_COMMENT)

    (item,) = received_read.list_content(db, fb.id)["items"]
    assert item["permalink"] == FB_COMMENT
    assert item["in_reply_to"]["permalink"] == FB_POST
    assert received_read.platform_of(db.query(XReceivedReply).one()) == "facebook"


def test_x_and_bluesky_still_build_their_links(db):
    user = make_user(db)
    x = make_x_connection(db, user)
    _comment(db, x, "1900000000000000002", "1900000000000000001", None)
    (item,) = received_read.list_content(db, x.id)["items"]
    assert item["permalink"] == "https://x.com/i/web/status/1900000000000000002"
    assert item["in_reply_to"]["permalink"] == "https://x.com/i/web/status/1900000000000000001"
    uri = "at://did:plc:abc/app.bsky.feed.post/3k"
    assert received_read.status_url(uri, "bluesky") == "https://bsky.app/profile/did:plc:abc/post/3k"
    assert received_read.status_url("123", "threads") is None


def test_an_answer_sent_to_an_instagram_comment_shows_its_text(db):
    user = make_user(db, is_app_reviewer=True)
    ig = _instagram(db, user)
    _post(db, ig, "17900000000000001", IG_POST)
    _comment(db, ig, "17800000000000001", "17900000000000001", IG_POST)
    post = Post(user_id=user.id, content="thank you!", social_connection_id=ig.id,
                reply_to_platform_post_id="17800000000000001", reply_to_author_username="fan",
                reply_to_text="love it", status="archived")
    db.add(post)
    db.flush()

    assert writeback.record_published_post(
        db, ig, post_id=post.id, parts=[("thank you!", None)], tweet_ids=["17800000000000009"],
    ) == 1

    db.expire_all()
    (item,) = received_read.list_content(db, ig.id, answered=True)["items"]
    assert item["answered"] is True
    assert item["my_answer"]["id"] == "17800000000000009"
    assert item["my_answer"]["text"] == "thank you!"
    # Sent twice (a retried write-back): one answer, never a second row.
    writeback.record_published_post(
        db, ig, post_id=post.id, parts=[("thank you!", None)], tweet_ids=["17800000000000009"],
    )
    assert len(received_read.list_content(db, ig.id)["items"]) == 1


# The shared channel shape (ChannelProfileInsights) also carries TikTok's
# total_likes and profile links: None on Instagram and Pages.
_NO_TIKTOK_FIELDS = {"total_likes": None, "profile_url": None, "profile_web_url": None}
_IG_COUNTS = {"followers_count": 120, "following_count": 80, "posts_count": 34, **_NO_TIKTOK_FIELDS}
_FB_COUNTS = {"followers_count": 6100, "following_count": None, "posts_count": None, **_NO_TIKTOK_FIELDS}


def test_the_detail_shows_every_instagram_profile_count(client, db):
    user = make_user(db, is_app_reviewer=True)
    grant_channels(db, user, 2)  # every channel usable: a paused one is a 404
    ig, fb = _instagram(db, user), _page(db, user)

    body = client.get(f"/api/accounts/{ig.id}/detail", headers=auth_headers(user)).json()
    assert body["profile_insights"] == _IG_COUNTS
    page = client.get(f"/api/accounts/{fb.id}/detail", headers=auth_headers(user)).json()
    assert page["profile_insights"] == _FB_COUNTS


def test_an_owner_without_preview_access_is_refused_the_data_routes(client, db, monkeypatch, meta_preview):
    """Instagram put back in preview (public since 2026-12-11)."""
    from app.tasks import x_import

    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    user = make_user(db, is_app_reviewer=True)
    ig = _instagram(db, user)
    user.is_app_reviewer = False  # the flag taken back
    db.commit()

    headers = auth_headers(user)
    for method, path in (
        ("post", f"/api/accounts/{ig.id}/data/refresh"),
        ("get", f"/api/accounts/{ig.id}/data"),
        ("get", f"/api/accounts/{ig.id}/data/content?stream=received_replies"),
        ("get", f"/api/accounts/{ig.id}/data/runs"),
    ):
        response = getattr(client, method)(path, headers=headers, **({"json": {}} if method == "post" else {}))
        assert response.status_code == 403, (path, response.text)
        assert response.json()["code"] == NETWORK_NOT_AVAILABLE


@pytest.mark.skipif(edition.CLOUD, reason="no one reads another user's channel in the open edition alone")
def test_a_servers_owner_reads_no_other_users_channel_data(client, db):
    """On a server of one's own its owner sees only their own channels: a foreign id is a 404."""
    ig = _instagram(db, make_user(db, is_app_reviewer=True))
    owner = make_user(db, is_admin=True)
    assert client.get(f"/api/accounts/{ig.id}/data", headers=auth_headers(owner)).status_code == 404


def test_a_channel_without_data_is_told_the_networks_from_the_registry(client, db):
    """S7-T1: the 400 names the archive networks open to the
    caller (was a hard-coded "X, Threads and Bluesky")."""
    from tests.factories import make_linkedin_connection

    user = make_user(db)
    linkedin = make_linkedin_connection(db, user)
    resp = client.get(f"/api/accounts/{linkedin.id}/data", headers=auth_headers(user))
    assert resp.status_code == 400
    assert resp.json()["detail"] == (
        "Account data is available for X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest accounts only")

    reviewer = make_user(db, is_app_reviewer=True)
    theirs = make_linkedin_connection(db, reviewer)
    detail = client.get(f"/api/accounts/{theirs.id}/data", headers=auth_headers(reviewer)).json()["detail"]
    assert "Instagram" in detail and "Facebook" in detail and "LinkedIn" not in detail
    analytics = client.get("/api/analytics/overview", params={"connection_id": str(theirs.id)}, headers=auth_headers(reviewer))
    assert analytics.status_code == 400
    assert analytics.json()["detail"].startswith("Analytics is available for X, Threads, Bluesky, ")


