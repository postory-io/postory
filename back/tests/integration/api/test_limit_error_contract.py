"""The wire contract between a plan limit and the upgrade dialog.

`LimitExceeded` and `FeatureLocked` are raised deep in `plan_limits` and never
caught by a route — they reach the client only because `app/main.py` registers a
handler for each. That indirection is the risk this file exists for:

* the handlers are registered at the very bottom of `main.py`, after the router
  includes, so a stray `except Exception` (or a lost import) turns every upgrade
  wall into an opaque 500 and no test on the raising side would notice;
* the frontend renders `LimitReachedDialog` straight from `detail`, so the key
  set is a contract, not diagnostics. A missing `limit` renders "You've used your
  None checks"; a missing `reset_at` removes the only reason a user waits instead
  of churning;
* 403-means-locked vs 429-means-capped is the difference between a dialog that
  sells an upgrade and one that promises a reset the user will never get.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone


from app.services.plan_limits import (
    FeatureLocked,
    LimitExceeded,
)
from tests.factories import (
    auth_headers,
    make_publish_task,
    make_user,
    make_x_connection,
)
from tests.support.assertions import assert_status
from tests.support.session_drafts import seed_session_post
from tests.support.fakes.redis import fake_redis  # noqa: F401 - registers the fixture

# `PublishTaskRequest.post_id` is not an FK — a session-only post has no row yet,
# so a board post of the user's chat session is a legitimate payload and keeps
# this test off the media-preflight path (a free-standing uuid is a 404 now).
LIMIT_DETAIL_KEYS = {
    "code",
    "metric",
    "current",
    "limit",
    "plan",
    "reset_at",
    "upgrade_message",
    # `reason` / `trial` / `full_limit` went out with the 3-day trial: there is no
    # second clamp behind a plan cap any more, so there is nothing for them to
    # distinguish. The dialog branches on `metric` instead — "credits" is what
    # makes it offer a pack rather than an upgrade.
}
LOCKED_DETAIL_KEYS = {"code", "metric", "plan", "upgrade_message"}


def _publish_payload(db, connection):
    post_id = uuid.uuid4()
    seed_session_post(db, connection.user_id, post_id)
    return {
        "post_id": str(post_id),
        "connection_id": str(connection.id),
        "text": "hello world",
        "platform": connection.platform,
    }


# --------------------------------------------------------------------------- #
# LimitExceeded → 429
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# FeatureLocked → 403
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# the handlers exist at all
# --------------------------------------------------------------------------- #
def test_both_limit_exceptions_have_handlers_on_the_real_app(fastapi_app):
    """Nothing else maps these exceptions to HTTP.

    They are registered at the bottom of `app/main.py`, below every
    `include_router`; if that block were dropped in a merge, both would fall
    through to the catch-all `Exception` handler and every upgrade wall in the
    product would become a 500 — with the route tests still green on the raise.
    """
    assert LimitExceeded in fastapi_app.exception_handlers
    assert FeatureLocked in fastapi_app.exception_handlers


