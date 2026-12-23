"""Wave 4-A: Postory tells the user when an AI app is waiting on them.

With ``users.mcp_require_browser_approval`` on, ``preflight_publish`` hands the
agent an ``approval_url`` — and before this, that link was the ONLY way the user
could learn a proposal existed. These tests pin the four properties that make the
notification worth having:

* it exists at all, once per waiting thing, and says what without ever saying the
  post's text;
* a re-run preflight (which agents do while they wait) updates it instead of
  pinging again;
* it stops being unread the moment the proposal can no longer be acted on;
* and none of it can fail a preflight the user is waiting on.
"""

import json

from urllib.parse import parse_qs, urlparse

import pytest

from app.mcp import confirm_store
from app.models.notification import Notification
from app.services import mcp_approvals
from app.services.publish.approval_notify import TYPE_APPROVAL_PENDING
from tests.factories import (
    auth_headers,
    make_credit_purchase,
    make_post,
    make_user,
    make_x_connection,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._publish_support import solo, _soon  # noqa: F401

pytestmark = pytest.mark.db

SECRET = "SYNTHETIC_DRAFT_TEXT_NEVER_IN_A_BELL_ROW"


@pytest.fixture()
def telegram(monkeypatch) -> list[tuple]:
    """Every Telegram fan-out ``notifications.upsert`` would have queued."""
    sent: list[tuple] = []
    monkeypatch.setattr(
        "app.tasks.telegram_send.enqueue_notification",
        lambda *args, **kwargs: sent.append(args),
    )
    return sent


def _rows(db, user) -> list[Notification]:
    db.expire_all()
    return (
        db.query(Notification)
        .filter(
            Notification.user_id == user.id,
            Notification.type == TYPE_APPROVAL_PENDING,
        )
        .order_by(Notification.created_at)
        .all()
    )


def _proposal_id(body: dict) -> str:
    return parse_qs(urlparse(body["approval_url"]).query)["proposal"][0]


async def _preflight(db, user, post) -> dict:
    from app.mcp.tools_publish import preflight_publish

    user.mcp_require_browser_approval = True
    db.commit()
    body = await preflight_publish(post_id=str(post.id))
    assert body["ok"], body
    assert body["approval_required"] is True
    return body


# --------------------------------------------------------------------------- #
# the row itself
# --------------------------------------------------------------------------- #
async def test_one_row_per_waiting_delivery_names_the_app_and_never_the_post(
    db, solo, fake_redis, telegram
):
    user, connection, _grant = solo
    post = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    body = await _preflight(db, user, post)
    proposal_id = _proposal_id(body)

    rows = _rows(db, user)
    assert len(rows) == 1
    row = rows[0]
    # The DCR client's own name (`_caller.connect_client`).
    assert row.title == "Probe client is waiting for your approval"
    assert row.body == (
        "Waiting to publish a post to @me now. "
        "Nothing is published until you approve it in Postory."
    )
    assert row.dedup_key == f"approval:{post.id}:{connection.id}"
    assert row.data["cta"] == f"/ai-apps/approve?proposal={proposal_id}"
    assert row.data["proposal_id"] == proposal_id
    assert row.data["kind"] == "publish" and row.data["count"] == 1
    assert row.read_at is None
    # The bell is not a preview surface: the text lives behind the login.
    assert SECRET not in json.dumps(row.data) + row.title + (row.body or "")
    assert len(telegram) == 1 and telegram[0][1] == TYPE_APPROVAL_PENDING
    # The X account's own platform, for the Telegram account line's link.
    assert row.data["social_connection_platform"] == "x"


async def test_a_schedule_waits_on_nobody_so_nothing_is_announced(
    db, solo, fake_redis, telegram
):
    """Browser approval governs publishing now
    only. A schedule and a schedule batch go through in one call, so no
    "waiting for your approval" row or push is made for them."""
    from app.mcp.tools_bulk import bulk_deliveries
    from app.mcp.tools_publish import schedule_draft

    user, connection, _grant = solo
    user.mcp_require_browser_approval = True
    db.commit()
    post = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    await schedule_draft(post_id=str(post.id), scheduled_at=_soon(60))
    batch = [make_post(db, user, content=f"batch {n}", social_connection_id=connection.id)
             for n in range(2)]
    body = await bulk_deliveries(
        action="schedule",
        items=[{"post_id": str(row.id), "scheduled_at": _soon(90 + index * 30)}
               for index, row in enumerate(batch)],
    )

    assert body["applied"] == 2, body
    assert _rows(db, user) == []
    assert telegram == []


async def test_a_re_run_preflight_updates_the_row_instead_of_pinging_again(
    db, solo, fake_redis, telegram
):
    user, connection, _grant = solo
    post = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    first = await _preflight(db, user, post)
    second = await _preflight(db, user, post)
    assert _proposal_id(first) != _proposal_id(second)

    rows = _rows(db, user)
    assert len(rows) == 1, [row.data for row in rows]
    # The row points at the LIVE proposal, not the one the agent abandoned.
    assert rows[0].data["proposal_id"] == _proposal_id(second)
    assert rows[0].data["cta"].endswith(_proposal_id(second))
    assert len(telegram) == 1


async def test_a_notification_failure_never_fails_the_preflight(
    db, solo, fake_redis, monkeypatch
):
    def boom(*_args, **_kwargs):
        raise RuntimeError("notification store down")

    monkeypatch.setattr("app.services.notifications.upsert", boom)
    user, connection, _grant = solo
    post = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    body = await _preflight(db, user, post)
    assert body["approval_url"] and body["confirmation_token"]
    assert _rows(db, user) == []


# --------------------------------------------------------------------------- #
# it stops being actionable
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("outcome", ["approve", "deny", "expired_open"])
async def test_the_row_is_marked_read_once_nothing_can_be_done_about_it(
    db, solo, fake_redis, telegram, outcome
):
    user, connection, _grant = solo
    post = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    proposal_id = _proposal_id(await _preflight(db, user, post))
    assert _rows(db, user)[0].read_at is None

    if outcome == "expired_open":
        fake_redis.delete(confirm_store.load_proposal(proposal_id)[0])
        assert mcp_approvals.get_approval(db, user, proposal_id)["state"] == "expired"
    else:
        allow = outcome == "approve"
        state = mcp_approvals.decide_approval(db, user, proposal_id, allow=allow)["state"]
        assert state == ("approved" if allow else "denied")

    assert _rows(db, user)[0].read_at is not None


async def test_opening_a_proposal_that_is_still_pending_leaves_it_unread(
    db, solo, fake_redis, telegram
):
    user, connection, _grant = solo
    post = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    proposal_id = _proposal_id(await _preflight(db, user, post))
    assert mcp_approvals.get_approval(db, user, proposal_id)["state"] == "pending"
    assert _rows(db, user)[0].read_at is None


# --------------------------------------------------------------------------- #
# GET /api/mcp/approvals
# --------------------------------------------------------------------------- #
async def test_the_list_returns_only_the_callers_live_proposals_without_text(
    db, client, solo, fake_redis, telegram, monkeypatch
):
    user, connection, _grant = solo
    first = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    second = make_post(db, user, content=f"{SECRET} two", social_connection_id=connection.id)
    live = _proposal_id(await _preflight(db, user, first))
    dead = _proposal_id(await _preflight(db, user, second))
    # One proposal whose record is gone: the index still names it, the re-load
    # through the owner-checking path is what drops it.
    fake_redis.delete(confirm_store.load_proposal(dead)[0])

    # Another user's proposal, forced into this user's index. It can never be
    # listed, because every id is re-loaded and owner-checked.
    other = make_user(db)
    # Publishing is metered, so an unfunded owner's preflight never mints.
    make_credit_purchase(db, other, credits=100)
    other_connection = make_x_connection(
        db, other, platform_user_id="2", platform_username="other"
    )
    as_caller(monkeypatch, db, other)
    other_post = make_post(db, other, content="other user draft",
                           social_connection_id=other_connection.id)
    foreign = _proposal_id(await _preflight(db, other, other_post))
    fake_redis.zadd(confirm_store._index_key(user.id), {foreign: 9_999_999_999})

    response = client.get("/api/mcp/approvals", headers=auth_headers(user))
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["proposal_id"] for item in items] == [live]
    assert items[0] == {
        "proposal_id": live,
        "client_name": "Probe client",
        "client_kind": "ai_app",
        "client_label": "Probe client",
        "kind": "publish",
        "count": 1,
        "account_label": "@me · X",
        "expires_at": items[0]["expires_at"],
    }
    assert items[0]["expires_at"]
    assert SECRET not in response.text and "other user draft" not in response.text


async def test_the_index_forgets_a_decided_proposal_and_prunes_expired_entries(
    db, solo, fake_redis, telegram
):
    user, connection, _grant = solo
    post = make_post(db, user, content=SECRET, social_connection_id=connection.id)
    proposal_id = _proposal_id(await _preflight(db, user, post))
    key = confirm_store._index_key(user.id)
    assert confirm_store.pending_proposal_ids(user.id) == [proposal_id]

    # An entry whose expiry has passed is pruned by the read itself.
    fake_redis.zadd(key, {"long-gone-proposal": 1})
    assert confirm_store.pending_proposal_ids(user.id) == [proposal_id]
    assert fake_redis.zscore(key, "long-gone-proposal") is None

    assert mcp_approvals.decide_approval(db, user, proposal_id, allow=False)["state"] == "denied"
    assert confirm_store.pending_proposal_ids(user.id) == []


def test_the_list_is_owner_only(client, db, solo, fake_redis):
    user, _connection, _grant = solo
    stranger = make_user(db)
    assert client.get("/api/mcp/approvals").status_code == 401
    # A signed-in user with nothing waiting sees an empty list, never anyone
    # else's — the index is keyed by the caller's own id.
    response = client.get("/api/mcp/approvals", headers=auth_headers(stranger))
    assert response.status_code == 200 and response.json() == {"items": []}


@pytest.mark.parametrize("account, label", [
    ({"platform": "linkedin", "handle": "Jane Doe"}, "Jane Doe · LinkedIn"),
    ({"platform": "discord", "handle": None, "display_name": "My Server"}, "My Server · Discord"),
    ({}, None),
])
def test_a_waiting_row_names_an_account_as_its_network_does(account, label):
    from app.services.publish.approval_notify import describe

    assert describe({"kind": "publish", "preview": {"account": account}})["account_label"] == label


@pytest.mark.parametrize("platform", ["bluesky", "threads"])
def test_the_telegram_account_line_takes_the_target_accounts_platform(db, fake_redis, telegram, platform):
    """Each row names its own platform, so a Bluesky approval never links x.com/<bsky handle>."""
    import uuid

    from app.services.publish.approval_notify import notify_approval_pending

    user = make_user(db)
    record = {
        "user_id": str(user.id), "post_id": str(uuid.uuid4()), "connection_id": str(uuid.uuid4()),
        "preview": {"account": {"connection_id": "c", "platform": platform, "handle": "me.bsky.social"}},
    }
    notify_approval_pending(db, proposal_id="p" * 43, record=record)

    (row,) = _rows(db, user)
    assert row.data["social_connection_platform"] == platform
    assert row.data["social_connection_username"] == "me.bsky.social"
