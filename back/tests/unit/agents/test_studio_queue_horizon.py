"""A Studio queue from a first day near the 30-day limit on the real database.

"Queue it from Dec 14" on Nov 18 while Dec 14-18 held drafts took Dec 19 — past the 30
days scheduling holds — and got the generic "more than 30 days ahead" refusal.
``schedule_queue.queue_time`` now looks only up to that limit, as
``studio_placement.place`` does; a first day past the limit keeps the ``too_far`` path.
No model is called.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_queue import queue_time
from app.models.connection_publish_prefs import ConnectionPublishPrefs
from app.services.publish import MCP_HORIZON, queue
from tests.factories import make_post, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

H = timedelta(hours=1)
D = timedelta(days=1)


@pytest.fixture()
def account(db, fake_redis):  # noqa: F811
    user = make_user(db)
    conn = make_x_connection(db, user, platform_user_id="1", platform_username="me")
    db.add(ConnectionPublishPrefs(
        connection_id=conn.id, user_id=user.id, slots=[s.as_dict() for s in queue.every_day(("10:00",))],
    ))
    db.commit()
    return user, conn


def _today() -> datetime:
    return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)


def test_a_first_day_near_the_limit_with_its_days_full_stays_inside_the_limit(db, account):
    user, conn = account
    first = _today() + 26 * D
    # Every day from the first day to past the limit holds a dated draft; the first
    # free day (first + 6) is past the 30 days.
    for n in range(6):
        make_post(db, user, social_connection_id=conn.id, status="draft", event_date=first + n * D + 12 * H)
    post = make_post(db, user, social_connection_id=conn.id, status="draft")
    db.commit()
    at, how = queue_time(db, user, post, [conn.id], after=first)
    limit = datetime.now(timezone.utc) + MCP_HORIZON
    # Never the free day past the limit (the false "more than 30 days ahead"): the
    # pace's slot from the first day, or none (``no_slot_from``).
    assert how == "slot"
    assert at == first + 10 * H and at <= limit, at


def test_a_first_day_past_the_limit_still_picks_its_slot_for_too_far(db, account):
    user, conn = account
    first = _today() + 40 * D
    post = make_post(db, user, social_connection_id=conn.id, status="draft")
    db.commit()
    at, how = queue_time(db, user, post, [conn.id], after=first)
    assert (at, how) == (first + 10 * H, "spread")
