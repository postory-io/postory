"""Reset/cancel write fences and the lineage lock."""
from datetime import datetime, timedelta, timezone

import pytest

from app.models.x_import import XImportRun
from app.services.x_data import runs
from tests.factories import make_user, make_x_connection

NOW = datetime.now(timezone.utc)
OLD = NOW - timedelta(days=2)


@pytest.fixture()
def ctx(db, monkeypatch):
    user = make_user(db)
    connection = make_x_connection(db, user, platform_user_id="123", platform_username="owner")
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)
    return user, connection


def active_run(db, connection):
    value = XImportRun(user_id=connection.user_id, social_connection_id=connection.id,
                       status="running", kind="connect", requested_posts=0, requested_replies=0, result_json={"streams": ["posts"]})
    db.add(value)
    db.commit()
    return value


def batch(tweet_id="fenced"):
    return [{"platform_post_id": tweet_id, "text": "safe test content",
             "provisional": False}]


def test_lineage_fence_serializes_independent_database_transactions(engine, ctx):
    import hashlib
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from app.services.x_data.write_fence import lock_connection

    _, connection = ctx
    value = f"x-data:{connection.user_id}:x:{connection.platform_user_id}"
    key = int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big", signed=True)
    # Dedicated test-DB transactions, only advisory locks; no committed fixtures.
    with Session(engine) as writer, Session(engine) as resetter:
        lock_connection(writer, connection)
        stmt = text("SELECT pg_try_advisory_xact_lock(:key)")
        assert resetter.execute(stmt, {"key": key}).scalar() is False
        writer.commit()
        assert resetter.execute(stmt, {"key": key}).scalar() is True
        resetter.rollback()
