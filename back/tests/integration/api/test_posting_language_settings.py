"""The account's posting language on ``GET/PUT /accounts/{id}/settings``.

The Writing profile card shows the language new posts are written in; the user may set
it (then no read overwrites it) or put it back on the one read from the posts. A first
view of an account never read starts one read after the response — patched here: no
model call in tests.
"""

from __future__ import annotations

import pytest

from app.api.routes import connectors as route
from tests.factories import auth_headers, make_paid_user, make_threads_connection
from tests.factories.x_archive import make_x_imported_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

SETTINGS = "/api/accounts/{}/settings"


@pytest.fixture
def reads(monkeypatch):
    from app.agents.graph.pipeline import account_language

    started: list[str] = []

    async def _read(connection_id):
        started.append(str(connection_id))

    monkeypatch.setattr(route.account_voice, "read_card_language", _read)
    monkeypatch.setattr(account_language, "_CARD_READS", {})
    return started


def test_a_first_view_starts_one_read(client, db, reads):
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)
    for i in range(5):
        make_x_imported_post(db, user, conn, text=f"post {i}")
    db.flush()

    body = client.get(SETTINGS.format(conn.id), headers=auth_headers(user)).json()
    assert body["posting_language"] is None and body["posting_language_reading"] is True
    again = client.get(SETTINGS.format(conn.id), headers=auth_headers(user)).json()
    assert again["posting_language_reading"] is True  # the same read, still running
    assert reads == [str(conn.id)]


def test_too_few_posts_or_already_read_starts_none(client, db, reads):
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)
    body = client.get(SETTINGS.format(conn.id), headers=auth_headers(user)).json()
    assert body["posting_language_reading"] is False and reads == []


def test_the_user_sets_it_and_resets_it(client, db, reads):
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)
    conn.posting_language = "English"
    db.flush()

    body = client.put(SETTINGS.format(conn.id), json={"posting_language": "ukrainian"},
                      headers=auth_headers(user)).json()
    assert (body["posting_language"], body["posting_language_source"]) == ("Ukrainian", "user")
    assert body["posting_language_at"] is not None
    db.refresh(conn)
    assert conn.posting_language_source == "user"

    body = client.put(SETTINGS.format(conn.id), json={"posting_language": None},
                      headers=auth_headers(user)).json()
    assert (body["posting_language"], body["posting_language_source"]) == (None, None)


def test_detect_after_a_card_read_reads_again(client, db, reads):
    """qa: a Detect click within 15 min of the card-open read was swallowed by its dedupe."""
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)
    for i in range(5):
        make_x_imported_post(db, user, conn, text=f"post {i}")
    db.flush()
    client.get(SETTINGS.format(conn.id), headers=auth_headers(user))  # the card-open read
    client.put(SETTINGS.format(conn.id), json={"posting_language": "German"}, headers=auth_headers(user))

    body = client.put(SETTINGS.format(conn.id), json={"posting_language": None},
                      headers=auth_headers(user)).json()
    assert body["posting_language_reading"] is True
    assert reads == [str(conn.id), str(conn.id)]  # one read per click


def test_detect_keeps_a_read_language_when_no_read_can_run(client, db, reads):
    user = make_paid_user(db, plan="pro")
    conn = make_threads_connection(db, user)
    conn.posting_language = "English"
    db.flush()
    body = client.put(SETTINGS.format(conn.id), json={"posting_language": None},
                      headers=auth_headers(user)).json()
    assert (body["posting_language"], body["posting_language_reading"]) == ("English", False)
    assert reads == []
