"""Data builders for the test suite.

Contract for every factory:

* ``make_x(db: Session, *, ...) -> X`` — session first, everything else keyword-only;
* a sensible default for **every** field, so ``make_user(db)`` alone is valid;
* uniqueness from ``uuid4().hex[:8]`` — **never** a module-level counter (breaks under xdist);
* ``created_at`` the caller does not pass is ``created_stamp()`` (``clock.py``) — set even
  where the column has a server default, since Postgres ``now()`` is one instant per
  transaction: two rows made in order sort in that order. Its last stamp is per process,
  which is xdist-safe (unlike a counter for uniqueness) because a tie only matters inside
  one test's transaction;
* ``db.add(obj); db.flush()`` — flush, never commit; ``flush()`` assigns PKs and fires constraints;
* returns the ORM object, never a dict.

Import from the package, not the module: ``from tests.factories import make_user``.

Exempt from the contract: ``letter()`` (``broadcast.py``) builds a plain request
payload, not a row — no session argument, returns a dict.
"""

from __future__ import annotations

from importlib import import_module

from tests.factories.broadcast import letter
from tests.factories.connections import (
    make_bluesky_connection,
    make_connection,
    make_linkedin_connection,
    make_threads_connection,
    make_x_connection,
)
from tests.factories.credits import grant_channels, make_credit_purchase
from tests.factories.posts import (
    make_post,
    make_post_media,
    make_post_segment,
    make_thread_post,
)
from tests.factories.scheduling import make_publish_task, make_scheduled_post
from tests.factories.users import auth_headers, make_paid_user, make_user

# Rows of the cloud edition's own tables: loaded when a test asks, so the open edition's suite, which has
# neither these tables nor the files, runs without them.
_CLOUD = {
    "make_audit_run": "audits",
    "make_stripe_event": "billing",
    "make_wallet_topup": "billing",
    "signed_stripe_webhook": "billing",
    "stripe_subscription": "billing",
    "credit_rows": "credit_ledger",
    "make_credit_exempt": "credit_ledger",
    "make_credit_spend": "credit_ledger",
    "spend_total": "credit_ledger",
}


def __getattr__(name: str):
    if name not in _CLOUD:
        raise AttributeError(name)
    return getattr(import_module(f"tests.factories.{_CLOUD[name]}"), name)


__all__ = [
    "auth_headers",
    "grant_channels",
    "letter",
    "make_bluesky_connection",
    "make_connection",
    "make_credit_purchase",
    "make_linkedin_connection",
    "make_paid_user",
    "make_post",
    "make_post_media",
    "make_post_segment",
    "make_publish_task",
    "make_scheduled_post",
    "make_threads_connection",
    "make_thread_post",
    "make_user",
    "make_x_connection",
    *_CLOUD,
]
