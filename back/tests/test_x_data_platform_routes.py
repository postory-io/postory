"""The web Data routes on Threads and Bluesky.

These pin the HTTP half: which streams each platform's routes read (every
platform the same three content streams; the follow graph left with account
health), the one flat price list, the per-platform metric shape on the
content feed, the card digest's retired schedule, and that X keeps its own
refusal code.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.models.x_import import XImportRun, XImportedPost, XImportedReply
from app.services.x_data import runs
from tests.factories import (
    auth_headers,
    grant_channels,
    make_bluesky_connection,
    make_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)

AT = datetime(2026, 8, 1, tzinfo=timezone.utc)
EARLY = datetime(2024, 1, 5, tzinfo=timezone.utc)


@pytest.fixture()
def no_enqueue(monkeypatch):
    from app.tasks import x_import

    monkeypatch.setattr(x_import.run_x_import_task, "apply_async", lambda *a, **k: None)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)


def _post(db, connection, post_id, posted_at, **kw):
    # Every row a network gave has its link; one without is a legacy stub, its counts never read.
    kw.setdefault("permalink", f"https://example.com/{post_id}")
    db.add(XImportedPost(
        user_id=connection.user_id, social_connection_id=connection.id,
        platform_post_id=post_id, text=f"post {post_id}", posted_at=posted_at,
        media_type="TEXT", likes=3, views=0, **kw,
    ))
    db.commit()


def _url(connection, tail=""):
    return f"/api/accounts/{connection.id}/data{tail}"


@pytest.mark.parametrize("make", [make_x_connection, make_threads_connection, make_bluesky_connection])
def test_the_follow_graph_is_no_route_and_no_stream(client, db, no_enqueue, make):
    """The roster read is gone and no write names a roster stream."""
    user = make_user(db)
    connection = make(db, user)
    headers = auth_headers(user)

    rel = client.get(_url(connection, "/relations?direction=followers"), headers=headers)
    # The settings PATCH and the reset went with the import product.
    auto = client.patch(_url(connection, "/settings"), headers=headers,
                        json={"autoupdate_streams": ["posts", "followers"]})
    reset = client.post(_url(connection, "/reset"), headers=headers,
                        json={"stream": "following", "confirm": True})

    assert rel.status_code == 404, rel.text
    assert auto.status_code in (404, 405), auto.text
    assert reset.status_code in (404, 405), reset.text
    assert db.query(XImportRun).filter_by(social_connection_id=connection.id).count() == 0


def test_bluesky_received_reads_are_served(client, db):
    user = make_user(db)
    bluesky = make_bluesky_connection(db, user)
    recv = client.get(_url(bluesky, "/content?stream=received_replies"), headers=auth_headers(user))
    assert recv.status_code == 200


def test_content_says_what_the_platform_cannot_count(client, db):
    user = make_user(db)
    grant_channels(db, user, 2)  # every channel usable: a paused one is a 404
    bluesky = make_bluesky_connection(db, user)
    threads = make_threads_connection(db, user)
    x = make_x_connection(db, user)
    _post(db, bluesky, "at://did:plc:abc/app.bsky.feed.post/1", AT)
    _post(db, threads, "t-old", EARLY)
    _post(db, threads, "t-new", AT)
    _post(db, x, "1001", AT)
    headers = auth_headers(user)

    (b,) = client.get(_url(bluesky, "/content"), headers=headers).json()["items"]
    t = {i["id"]: i for i in client.get(_url(threads, "/content"), headers=headers).json()["items"]}
    (xi,) = client.get(_url(x, "/content"), headers=headers).json()["items"]

    assert b["views_available"] is False and "views" not in b and b["likes"] == 3
    assert t["t-old"]["metrics_available"] is False and "likes" not in t["t-old"]
    assert "metrics_available" not in t["t-new"] and t["t-new"]["likes"] == 3
    assert xi["views"] == 0 and "views_available" not in xi


def test_reply_parent_links_follow_the_platform(client, db):
    user = make_user(db)
    grant_channels(db, user, 2)  # every channel usable: a paused one is a 404
    bluesky = make_bluesky_connection(db, user)
    threads = make_threads_connection(db, user)
    common = dict(user_id=user.id, text="mine", posted_at=AT, media_type="TEXT")
    db.add(XImportedReply(
        social_connection_id=bluesky.id, platform_post_id="at://did:plc:me/app.bsky.feed.post/2",
        parent_post_id="at://did:plc:them/app.bsky.feed.post/9", **common,
    ))
    db.add(XImportedReply(
        social_connection_id=threads.id, platform_post_id="t-r",
        permalink="https://www.threads.com/@me/post/AbC", parent_post_id="1789", **common,
    ))
    db.commit()
    headers = auth_headers(user)

    (b,) = client.get(_url(bluesky, "/content?stream=replies"), headers=headers).json()["items"]
    (t,) = client.get(_url(threads, "/content?stream=replies"), headers=headers).json()["items"]

    assert b["parent"]["permalink"] == "https://bsky.app/profile/did:plc:them/post/9"
    assert t["parent"]["permalink"] is None


def test_linkedin_is_still_refused(client, db):
    user = make_user(db)
    linkedin = make_connection(db, user, platform="linkedin")

    resp = client.get(_url(linkedin), headers=auth_headers(user))

    assert resp.status_code == 400


def test_a_missing_platform_id_names_threads_not_x(client, db, no_enqueue):
    user = make_user(db)
    threads = make_threads_connection(db, user)
    threads.platform_user_id = ""
    db.commit()

    resp = client.post(_url(threads, "/refresh"), headers=auth_headers(user), json={})

    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "platform_user_id_missing"
    assert "Threads" in resp.json()["detail"]["message"]


def test_the_card_digest_never_reports_an_auto_update(db):
    """The schedule is gone (it has no columns): it reads off."""
    from app.services.x_data.read import data_summaries_for_connections

    user = make_user(db)
    threads = make_threads_connection(db, user)
    x = make_x_connection(db, user)

    out = data_summaries_for_connections(db, [threads.id, x.id])

    for cid in (threads.id, x.id):
        assert out[cid]["autoupdate"]["enabled"] is False
        assert out[cid]["autoupdate"]["paused_reason"] is None
        assert out[cid]["refreshed_at"] is None
