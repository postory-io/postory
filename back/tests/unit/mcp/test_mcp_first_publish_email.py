"""The one-time "an AI app just published for you" notice.

It is the letter that tells a user what connecting an app actually authorised,
so the failure that matters is not sending it twice — the task dedupes that
under an advisory lock — but never sending it at all.

It used to be gated on an exact count of AI-app deliveries (``!= 1 → return``).
Settlement commits a delivery's success BEFORE the notification runs, so two
first deliveries settling together both counted two and both returned, and every
later delivery failed the same test: the notice was gone for good. So the
enqueue is unconditional now and the task decides whether it sends.
"""

from __future__ import annotations

import pytest

from app.models.email_log import EmailLog, log_email_sent
from tests.factories import make_post, make_scheduled_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._publish_support import solo  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db


@pytest.fixture()
def enqueued(monkeypatch) -> list[str]:
    sent: list[str] = []
    monkeypatch.setattr(
        "app.tasks.mcp_emails.send_first_agent_publish_email.delay",
        lambda user_id, **_kwargs: sent.append(user_id),
    )
    return sent


def test_the_notice_survives_two_first_deliveries_settling_together(
    db, fake_redis, solo, enqueued
):
    """The regression: with two AI-app deliveries already on the books, the old
    count returned early and nothing was ever enqueued again."""
    from app.services.publish import notify

    user, connection, grant_id = solo
    for _ in range(2):
        make_scheduled_post(
            db,
            user,
            post=make_post(db, user),
            connection=connection,
            status="published",
            mcp_grant_id=grant_id,
            created_via="mcp",
        )
    db.commit()

    notify._maybe_first_publish_email(
        db, user.id, client_name="Claude", handle="me"
    )

    assert enqueued == [str(user.id)]


def test_the_notice_is_not_enqueued_once_the_ledger_has_it(
    db, fake_redis, solo, enqueued
):
    """The cost filter: a letter already in ``EmailLog`` needs no task. (The
    task's own locked re-read is what makes "once ever" true — this only keeps
    the steady state at one indexed read per delivery.)"""
    from app.services.publish import notify
    from app.tasks.mcp_emails import EMAIL_TYPE

    user, _connection, _grant = solo
    log_email_sent(db, user.id, EMAIL_TYPE)
    db.commit()

    notify._maybe_first_publish_email(db, user.id, client_name=None, handle=None)

    assert enqueued == []
    assert db.query(EmailLog).filter(EmailLog.user_id == user.id).count() == 1
