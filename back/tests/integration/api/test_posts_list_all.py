"""GET /api/posts?status=all — the posts list's All tab (the list's default).

Every draft and scheduled post, and every post that went out (a published post
ends ``archived``); a post archived by hand that never went out stays in the
Archive alone. It sorts, pages, filters by date and its client groups by the
day each post goes out (``list_at``): a post that went out its latest delivery,
a scheduled post its next pending one, a draft its ``event_date`` — the day its
card shows, so a day's header never holds another day's card. A post
that went out carries its deliveries as on Published, so its card reads the same.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.factories import make_post, make_publish_task, make_scheduled_post
from tests.factories.connections import make_connection

T0 = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)


def _all(client, headers, **params):
    query = "&".join(f"{k}={v}" for k, v in {"status": "all", **params}.items())
    resp = client.get(f"/api/posts?{query}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _at(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_lists_every_kind_by_the_day_it_goes_out(client, db, user, as_user, x_connection):
    # Each post's event_date says one day, the day it goes out another: the second wins.
    due = make_post(db, user, status="scheduled", event_date=T0)
    make_scheduled_post(db, user, due, x_connection, status="pending", scheduled_at=T0 + timedelta(days=10))
    make_scheduled_post(db, user, due, x_connection, status="pending", scheduled_at=T0 + timedelta(days=12))
    draft = make_post(db, user, status="draft", event_date=T0 + timedelta(days=3))
    failed = make_post(db, user, status="scheduled", event_date=T0 + timedelta(days=9))
    make_scheduled_post(db, user, failed, x_connection, status="failed", scheduled_at=T0 + timedelta(days=2))
    sent = make_post(db, user, status="archived", event_date=T0 + timedelta(days=5))
    make_scheduled_post(db, user, sent, x_connection, status="published",
                        scheduled_at=T0 + timedelta(days=1), published_at=T0 + timedelta(days=1))
    sent_now = make_post(db, user, status="archived", event_date=T0 + timedelta(days=8))
    make_publish_task(db, user, post=sent_now, connection=x_connection, status="success", completed_at=T0)
    hand_archived = make_post(db, user, status="archived", event_date=T0 + timedelta(days=4))
    db.commit()

    posts = _all(client, as_user)["posts"]
    assert [p["id"] for p in posts] == [str(due.id), str(draft.id), str(failed.id), str(sent.id), str(sent_now.id)]
    assert str(hand_archived.id) not in {p["id"] for p in posts}
    by_id = {p["id"]: p for p in posts}
    assert _at(by_id[str(due.id)]["list_at"]) == T0 + timedelta(days=10)  # its next pending delivery
    assert _at(by_id[str(draft.id)]["list_at"]) == T0 + timedelta(days=3)  # its event_date
    assert _at(by_id[str(failed.id)]["list_at"]) == T0 + timedelta(days=2)  # no pending row: its earliest
    assert _at(by_id[str(sent.id)]["list_at"]) == T0 + timedelta(days=1)  # when it went out
    assert _at(by_id[str(sent_now.id)]["list_at"]) == T0
    # A post that went out reads as on Published; the rest carry no delivery.
    assert by_id[str(sent.id)]["published_at"].startswith("2026-06-11")
    assert [d["platform"] for d in by_id[str(sent.id)]["published_deliveries"]] == ["x"]
    assert by_id[str(draft.id)]["published_at"] is None
    assert by_id[str(draft.id)]["published_deliveries"] == []


def test_list_at_is_set_on_all_alone(client, db, user, as_user):
    make_post(db, user, status="draft", event_date=T0)
    db.commit()
    resp = client.get("/api/posts?status=draft", headers=as_user)
    assert resp.status_code == 200, resp.text
    assert [p["list_at"] for p in resp.json()["posts"]] == [None]


def test_pages_by_the_same_key_with_no_repeat_and_no_gap(client, db, user, as_user, x_connection):
    # event_date order (a, b, c, d) is the reverse of the order they go out in.
    a = make_post(db, user, status="archived", event_date=T0 + timedelta(days=4))
    make_scheduled_post(db, user, a, x_connection, status="published",
                        scheduled_at=T0, published_at=T0)
    b = make_post(db, user, status="scheduled", event_date=T0 + timedelta(days=3))
    make_scheduled_post(db, user, b, x_connection, status="pending", scheduled_at=T0 + timedelta(days=6))
    c = make_post(db, user, status="draft", event_date=T0 + timedelta(days=7))
    # Same key as c: the id breaks the tie, across the page boundary too.
    d = make_post(db, user, status="draft", event_date=T0 + timedelta(days=7))
    db.commit()

    seen, cursor = [], None
    while True:
        page = _all(client, as_user, limit=1, **({"cursor": cursor} if cursor else {}))
        seen += page["posts"]
        if not page["has_more"]:
            break
        cursor = page["next_cursor"]
    tied = sorted([str(c.id), str(d.id)], reverse=True)
    assert [p["id"] for p in seen] == [*tied, str(b.id), str(a.id)]
    keys = [_at(p["list_at"]) for p in seen]
    assert keys == sorted(keys, reverse=True)


def test_account_filter_matches_each_kind_as_its_own_tab(client, db, user, as_user, x_connection):
    threads = make_connection(db, user, platform="threads")
    primary = make_post(db, user, status="draft", social_connection_id=threads.id)
    delivered = make_post(db, user, status="scheduled", social_connection_id=x_connection.id)
    make_scheduled_post(db, user, delivered, threads, status="pending")
    sent_now = make_post(db, user, status="archived")
    make_publish_task(db, user, post=sent_now, connection=threads, status="success", completed_at=T0)
    sent_scheduled = make_post(db, user, status="archived", social_connection_id=x_connection.id)
    make_scheduled_post(db, user, sent_scheduled, threads, status="published", published_at=T0)
    # Went out on X and failed on Threads, its primary: not a Threads post (as on Published).
    failed_here = make_post(db, user, status="scheduled", social_connection_id=threads.id)
    make_scheduled_post(db, user, failed_here, x_connection, status="published", published_at=T0)
    make_scheduled_post(db, user, failed_here, threads, status="failed")
    went_elsewhere = make_post(db, user, status="archived", social_connection_id=threads.id)
    make_publish_task(db, user, post=went_elsewhere, connection=x_connection, status="success", completed_at=T0)
    elsewhere = make_post(db, user, status="draft", social_connection_id=x_connection.id)
    db.commit()

    posts = _all(client, as_user, connection_id=str(threads.id))["posts"]
    assert {p["id"] for p in posts} == {str(primary.id), str(delivered.id), str(sent_now.id), str(sent_scheduled.id)}
    # Every copy of a post that went out: this one went to the picked account alone.
    by_id = {p["id"]: p for p in posts}
    assert [d["platform"] for d in by_id[str(sent_scheduled.id)]["published_deliveries"]] == ["threads"]
    # On X: its scheduled post and draft, and the two that went out there; not the one that went out on Threads.
    assert {p["id"] for p in _all(client, as_user, connection_id=str(x_connection.id))["posts"]} == {
        str(delivered.id), str(failed_here.id), str(went_elsewhere.id), str(elsewhere.id),
    }


def test_account_filter_finds_a_draft_by_every_account_it_is_for(client, db, user, as_user, x_connection):
    # A draft is for its primary and each account marked
    # ``target`` or holding its own version — the accounts its card shows — on
    # the Drafts tab and in All's drafts alike (MCP ``list_drafts`` already did).
    bsky = make_connection(db, user, platform="bluesky")
    threads = make_connection(db, user, platform="threads")
    marked = make_post(db, user, status="draft", social_connection_id=x_connection.id,
                       per_connection_settings={str(bsky.id): {"target": True}})
    own_version = make_post(db, user, status="draft", social_connection_id=x_connection.id,
                            per_connection_settings={str(bsky.id): {"content_override": "for bluesky"}})
    own_parts = make_post(db, user, status="draft", social_connection_id=x_connection.id,
                          per_connection_settings={str(bsky.id): {"parts_override": ["one", "two"]}})
    # A stored text, "" included (an own blank caption), is the
    # account's version; a null text and empty parts are not.
    own_blank = make_post(db, user, status="draft", social_connection_id=x_connection.id,
                          per_connection_settings={str(bsky.id): {"content_override": ""}})
    x_only = make_post(db, user, status="draft", social_connection_id=x_connection.id,
                       per_connection_settings={str(bsky.id): {"content_override": None, "parts_override": []}})
    db.commit()

    def ids(status, conn):
        resp = client.get(f"/api/posts?status={status}&connection_id={conn.id}", headers=as_user)
        assert resp.status_code == 200, resp.text
        return {p["id"] for p in resp.json()["posts"]}

    for status in ("draft", "all"):
        assert ids(status, bsky) == {
            str(marked.id), str(own_version.id), str(own_parts.id), str(own_blank.id),
        }, status
        assert ids(status, x_connection) == {
            str(marked.id), str(own_version.id), str(own_parts.id), str(own_blank.id), str(x_only.id),
        }, status
        assert ids(status, threads) == set(), status


def test_date_filter_reads_the_day_it_goes_out(client, db, user, as_user, x_connection):
    inside = make_post(db, user, status="draft", event_date=T0)
    make_post(db, user, status="draft", event_date=T0 + timedelta(days=5))
    # Its event_date is in the window, its delivery is not: out.
    later = make_post(db, user, status="scheduled", event_date=T0)
    make_scheduled_post(db, user, later, x_connection, status="pending", scheduled_at=T0 + timedelta(days=5))
    # Went out in the window, dated outside it: in.
    sent = make_post(db, user, status="archived", event_date=T0 + timedelta(days=5))
    make_scheduled_post(db, user, sent, x_connection, status="published", published_at=T0)
    db.commit()

    window = _all(client, as_user, date_from="2026-06-09T00:00:00Z", date_to="2026-06-11T00:00:00Z")
    assert {p["id"] for p in window["posts"]} == {str(inside.id), str(sent.id)}
