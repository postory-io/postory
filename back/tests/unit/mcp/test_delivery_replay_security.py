"""A concurrent idempotency winner never authorizes a different delivery."""
import uuid

import pytest
from fastapi import HTTPException

from app.models.publish_task import PublishTask
from app.services.publish import direct
from tests.factories import make_post, make_publish_task, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401
from tests.unit.mcp._caller import connect_client
from tests.unit.mcp._publish_support import solo, dispatched  # noqa: F401

pytestmark = pytest.mark.db


@pytest.mark.parametrize("branch", ["under_lock", "unique_winner"])
@pytest.mark.parametrize("mismatch", ["post", "connection", "grant"])
def test_direct_replay_checks_every_return_branch(
    db, solo, dispatched, monkeypatch, branch, mismatch,
):
    user, conn, grant = solo
    post = make_post(db, user, content="Requested")
    winner_post = make_post(db, user, content="Other") if mismatch == "post" else post
    winner_conn = make_x_connection(db, user, platform_user_id="different") if mismatch == "connection" else conn
    winner_grant = connect_client(db, user)[1] if mismatch == "grant" else grant
    key = uuid.uuid4()
    winner = make_publish_task(db, user, post=winner_post, connection=winner_conn,
                              status="success", created_via="mcp", mcp_grant_id=winner_grant,
                              idempotency_key=key)
    db.commit()
    if branch == "unique_winner":
        original_lookup = direct.task_for_idempotency_key
        calls = []

        def lookup(*args):
            calls.append(True)
            # The first read precedes the concurrent winner. The real unique
            # index rejects the attempted insert; its winner lookup sees it.
            return None if len(calls) == 1 else original_lookup(*args)

        monkeypatch.setattr(direct, "task_for_idempotency_key", lookup)
    charged = []
    with pytest.raises(HTTPException) as raised:
        direct.dispatch_direct_publish(
            db, user, post, conn, created_via="mcp", mcp_grant_id=grant,
            idempotency_key=key, resolved_parts=[("Requested", [])],
            on_created=lambda: charged.append(True),
        )
    assert raised.value.status_code == 409
    assert not charged and not dispatched
    assert db.query(PublishTask).count() == 1
    assert db.query(PublishTask).one().id == winner.id


def test_schedule_replay_under_another_grant_is_that_delivery_not_a_replay(db, solo):
    """(qa): the same user, post, account and time under a
    reconnected client's new grant is the delivery already queued — answered
    as a call with no key answers it, not as this grant's replay. Was:
    a ``conflict``, from when a schedule was bound to an owner
    approval per grant (gone with)."""
    from app.mcp.errors import McpFailure
    from app.mcp.schedule_ops import _same_delivery
    from tests.factories import make_scheduled_post

    user, conn, grant = solo
    other_grant = connect_client(db, user)[1]
    post = make_post(db, user)
    row = make_scheduled_post(db, user, post, conn, created_via="mcp", mcp_grant_id=other_grant)
    assert _same_delivery(row, post, conn, row.scheduled_at, grant_id=grant) is False
    assert _same_delivery(row, post, conn, row.scheduled_at, grant_id=other_grant) is True
    # Anything else under that key is still another delivery, whatever the grant.
    with pytest.raises(McpFailure) as raised:
        _same_delivery(row, make_post(db, user), conn, row.scheduled_at, grant_id=grant)
    assert raised.value.code == "conflict"


