"""/api/feeds on the login session: preview, add (seeds), check now (drafting
enqueued), items list, change, delete — and another user's feed is a 404.
The fetch is patched; no network."""

from __future__ import annotations

import pytest

from app.models.feed import FeedEntry, FeedSource
from app.services.feeds import ingest, sources
from app.services.feeds.fetch import FeedFetchError, FetchResult
from tests.factories import auth_headers, make_connection, make_user

pytestmark = pytest.mark.db

URL = "https://blog.example.com/feed"


def rss(*slugs: str) -> bytes:
    items = "".join(f"<item><title>T {s}</title><link>https://blog.example.com/{s}</link></item>" for s in slugs)
    return f"<rss><channel><title>Blog</title><link>https://blog.example.com/</link>{items}</channel></rss>".encode()


@pytest.fixture()
def feed(monkeypatch):
    state = {"body": rss("a", "b", "c", "d"), "error": None}

    def fake(url, *, etag=None, last_modified=None):
        if state["error"]:
            raise FeedFetchError(state["error"])
        return FetchResult(modified=True, body=state["body"])

    monkeypatch.setattr(sources, "fetch_feed", fake)
    monkeypatch.setattr(ingest, "fetch_feed", fake)
    enqueued: list[str] = []
    polls: list[str] = []
    monkeypatch.setattr("app.tasks.feeds.draft_feed.delay", lambda source_id: enqueued.append(source_id))
    monkeypatch.setattr("app.tasks.feeds.poll_feed.delay", lambda source_id: polls.append(source_id))
    state["enqueued"], state["polls"] = enqueued, polls
    return state


def test_refusals_are_codes(client, db, feed):
    user = make_user(db)
    x = make_connection(db, user)
    other_conn = make_connection(db, make_user(db))
    headers = auth_headers(user)

    feed["error"] = "private_address"
    refused = client.post("/api/feeds/preview", headers=headers, json={"url": "http://10.0.0.1/feed"})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "private_address"
    feed["error"] = None
    feed["body"] = b"<html>no feed</html>"
    assert client.post("/api/feeds", headers=headers, json={"url": URL, "connection_ids": [str(x.id)]}).json()["detail"]["code"] == "not_a_feed"
    feed["body"] = rss("a")
    foreign = client.post("/api/feeds", headers=headers, json={"url": URL, "connection_ids": [str(other_conn.id)]})
    assert foreign.status_code == 422 and foreign.json()["detail"] == {"code": "invalid_argument", "field": "connection_ids"}
    assert db.query(FeedSource).count() == 0


def test_another_users_feed_is_a_404(client, db, feed):
    owner = make_user(db)
    x = make_connection(db, owner)
    created = client.post("/api/feeds", headers=auth_headers(owner), json={"url": URL, "connection_ids": [str(x.id)]})
    feed_id = created.json()["feed"]["id"]
    stranger = auth_headers(make_user(db))
    for method, path, json in [
        ("get", f"/api/feeds/{feed_id}", None),
        ("get", f"/api/feeds/{feed_id}/entries", None),
        ("post", f"/api/feeds/{feed_id}/check", None),
        ("patch", f"/api/feeds/{feed_id}", {"is_active": False}),
        ("delete", f"/api/feeds/{feed_id}", None),
    ]:
        kwargs = {"headers": stranger} | ({"json": json} if json else {})
        response = getattr(client, method)(path, **kwargs)
        assert response.status_code == 404 and response.json()["detail"]["code"] == "not_found", (method, path)
    assert client.get("/api/feeds", headers=stranger).json()["feeds"] == []
    assert db.get(FeedSource, feed_id).is_active is True


def test_one_feed_reads_back_and_waiting_items_say_why(client, db, feed, monkeypatch):
    """GET /api/feeds/{id} is the card's row; a waiting item carries the
    feed's reason as a code (off here), and turning the feed on kicks a check."""
    monkeypatch.setattr("app.services.feeds.drafts.has_credits", lambda db_, user: True)
    user = make_user(db)
    x = make_connection(db, user)
    headers = auth_headers(user)
    feed_id = client.post("/api/feeds", headers=headers, json={"url": URL, "connection_ids": [str(x.id)]}).json()["feed"]["id"]

    one = client.get(f"/api/feeds/{feed_id}", headers=headers)
    assert one.status_code == 200, one.text
    assert one.json()["id"] == feed_id and one.json()["wait_reason"] is None and one.json()["waiting_count"] == 0

    client.patch(f"/api/feeds/{feed_id}", headers=headers, json={"is_active": False})
    feed["body"] = rss("e", "a", "b", "c", "d")
    checked = client.post(f"/api/feeds/{feed_id}/check", headers=headers).json()
    assert checked["poll"]["new_entries"] == 1
    assert checked["feed"]["waiting_count"] == 1 and checked["feed"]["wait_reason"] == "off"
    entries = client.get(f"/api/feeds/{feed_id}/entries", headers=headers).json()["entries"]
    reasons = {row["title"]: row["wait_reason"] for row in entries}
    assert reasons["T e"] == "off" and reasons["T a"] is None  # a seen item has no reason

    feed["polls"].clear()
    turned_on = client.patch(f"/api/feeds/{feed_id}", headers=headers, json={"is_active": True})
    assert turned_on.json()["status"] == "active" and turned_on.json()["wait_reason"] is None
    assert feed["polls"] == [feed_id]


def test_check_now_lifts_a_credits_pause_the_balance_covers(client, db, feed, monkeypatch):
    balance = {"ok": False}
    monkeypatch.setattr("app.services.feeds.drafts.has_credits", lambda db_, user: balance["ok"])
    user = make_user(db)
    x = make_connection(db, user)
    headers = auth_headers(user)
    feed_id = client.post("/api/feeds", headers=headers, json={"url": URL, "connection_ids": [str(x.id)]}).json()["feed"]["id"]
    source = db.get(FeedSource, feed_id)
    source.paused_reason = "credits"
    db.commit()

    feed["body"] = rss("e", "a", "b", "c", "d")
    still = client.post(f"/api/feeds/{feed_id}/check", headers=headers).json()["feed"]
    assert still["status"] == "paused_credits" and still["wait_reason"] == "credits"

    balance["ok"] = True  # bought credits
    lifted = client.post(f"/api/feeds/{feed_id}/check", headers=headers).json()["feed"]
    assert lifted["status"] == "active" and lifted["wait_reason"] is None and lifted["waiting_count"] == 1
