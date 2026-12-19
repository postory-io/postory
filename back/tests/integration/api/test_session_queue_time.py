"""``GET /api/sessions/{id}/posts/{post_id}/queue-time`` on the real database.

The Studio card's button read "Queue · Fri 17:00" (each account's next free slot by the
pace) and the click queued Sat 09:00: the queue turn runs ``schedule_queue.queue_time``
(the post's placed slot, else the spread day, else ``NEXT_SLOT``). The read answers
that same rule's time, for the card's saved draft or, unsaved, a post with no placed
time; only the caller's own session, draft and accounts count. No model is called.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.schedule_queue import queue_time
from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.services.publish import queue
from tests.factories import auth_headers, make_post, make_user, make_x_connection
from tests.factories.adk_sessions import fake_adk, make_session_post  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("no_paused_channels")]  # several unpaid channels

H = timedelta(hours=1)
D = timedelta(days=1)


@pytest.fixture()
def account(db, fake_redis):  # noqa: F811
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.add(ConnectionPublishPrefs(
        connection_id=conn.id, user_id=user.id, slots=[s.as_dict() for s in queue.every_day(("10:00", "18:00"))],
    ))
    db.commit()
    return user, conn


def _read(client, user, sid: str, post_id: str, ids) -> tuple[int, dict]:
    query = "&".join(f"connection_ids={cid}" for cid in ids)
    response = client.get(f"/api/sessions/{sid}/posts/{post_id}/queue-time?{query}", headers=auth_headers(user))
    return response.status_code, response.json()


def _unsaved():
    return SimpleNamespace(status="draft", event_date=None, created_at=None)


def test_an_unsaved_card_reads_the_spread_day_the_queue_takes_not_the_pace_slot(db, client, fake_adk, account):  # noqa: F811
    user, conn = account
    pace = queue.next_slot(db, conn)
    # Another post that day: the spread skips it, the pace alone would not.
    make_post(db, user, social_connection_id=conn.id, status="draft", event_date=pace + 3 * H)
    db.commit()
    card = make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [card]})
    status, body = _read(client, user, sid, card["id"], [conn.id])
    at, how = queue_time(db, user, _unsaved(), [conn.id])
    assert status == 200 and how == "spread"
    assert body["at"] is not None and body["at"].replace("Z", "+00:00") == at.isoformat()
    assert at.date() != pace.date()


def test_a_card_with_a_placed_draft_reads_its_placed_time(db, client, fake_adk, account):  # noqa: F811
    user, conn = account
    placed = queue.next_slot(db, conn) + 3 * D
    draft = make_post(db, user, social_connection_id=conn.id, status="draft", event_date=placed)
    db.commit()
    card = make_session_post(saved_draft_id=str(draft.id))
    sid = fake_adk.seed(user.id, state={"posts": [card]})
    status, body = _read(client, user, sid, card["id"], [conn.id])
    assert queue_time(db, user, draft, [conn.id]) == (placed, "placed")
    assert status == 200 and body["at"].replace("Z", "+00:00") == placed.isoformat()


def test_another_users_session_draft_and_accounts_count_for_nothing(db, client, fake_adk, account):  # noqa: F811
    user, conn = account
    other = make_user(db)
    other_conn = make_x_connection(db, other, platform_user_id="2", platform_username="them")
    theirs = make_post(db, other, social_connection_id=other_conn.id, status="draft",
                       event_date=queue.next_slot(db, conn) + 5 * D)
    db.commit()
    card = make_session_post(saved_draft_id=str(theirs.id))
    sid = fake_adk.seed(user.id, state={"posts": [card]})
    # Their session: not found, as any session not the caller's.
    assert _read(client, other, sid, card["id"], [other_conn.id])[0] == 404
    # A post not on the board: not found.
    assert _read(client, user, sid, "nope", [conn.id])[0] == 404
    # Their draft on the card: never its placed time — read as a card not saved yet.
    status, body = _read(client, user, sid, card["id"], [conn.id])
    assert status == 200 and body["at"].replace("Z", "+00:00") == queue_time(db, user, _unsaved(), [conn.id])[0].isoformat()
    # Only their accounts: no time.
    assert _read(client, user, sid, card["id"], [other_conn.id]) == (200, {"at": None, "times": []})


def test_an_account_id_that_is_no_uuid_is_refused_as_invalid_not_a_server_error(db, client, fake_adk, account):  # noqa: F811
    user, _conn = account
    card = make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [card]})
    assert _read(client, user, sid, card["id"], ["invalid"])[0] == 422


def _every_day_dated(db, user, conn, days: int = 40) -> None:
    """A dated draft on each of the next ``days`` days: the spread has no free day left."""
    start = queue.next_slot(db, conn) - 2 * D
    for n in range(days):
        make_post(db, user, social_connection_id=conn.id, status="draft", event_date=start + n * D + 3 * H)


def _time(value: str):
    from datetime import datetime

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def test_with_no_spread_day_left_it_reads_the_slot_the_schedule_resolves(db, client, fake_adk, account):  # noqa: F811
    from app.mcp.schedule_ops import resolve_slot
    from app.services.publish.queue import NEXT_SLOT

    user, conn = account
    _every_day_dated(db, user, conn)
    db.commit()
    assert queue_time(db, user, _unsaved(), [conn.id]) == (NEXT_SLOT, "slot")
    card = make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [card]})
    status, body = _read(client, user, sid, card["id"], [conn.id])
    slot = resolve_slot(db, conn)
    assert status == 200 and _time(body["at"]) == slot
    assert [(t["connection_id"], _time(t["at"])) for t in body["times"]] == [(str(conn.id), slot)]


def test_accounts_whose_slots_differ_read_each_its_own_and_no_one_time(db, client, fake_adk, account):  # noqa: F811
    from app.mcp.schedule_ops import resolve_slot
    from tests.factories import make_threads_connection

    user, conn = account
    other = make_threads_connection(db, user)
    db.add(ConnectionPublishPrefs(
        connection_id=other.id, user_id=user.id, slots=[s.as_dict() for s in queue.every_day(("13:00",))],
    ))
    db.commit()
    _every_day_dated(db, user, conn)
    db.commit()
    card = make_session_post()
    sid = fake_adk.seed(user.id, state={"posts": [card]})
    status, body = _read(client, user, sid, card["id"], [conn.id, other.id])
    assert status == 200 and body["at"] is None
    times = {t["connection_id"]: _time(t["at"]) for t in body["times"]}
    assert times == {str(conn.id): resolve_slot(db, conn), str(other.id): resolve_slot(db, other)}
    assert len(set(times.values())) == 2
