"""`UserResponse` survives a second pass over its own output.

FastAPI validates a response model *again* over whatever the handler returned, so
every route declaring `response_model=UserResponse` — `GET /api/auth/me` among
them — runs this model's wrap validator twice: once over the ORM row, once over
the `UserResponse` the first pass produced.

Only the first pass can compute `access_state`; the billing columns it reads
(`plan_expires_at` above all) live on the ORM row and nowhere else. A guard that
duck-types on `subscription_status` cannot tell the two passes apart, because
that one *is* a field on `UserResponse` — the second pass sailed through it and
died reaching for `plan_expires_at`, which turned `GET /api/auth/me` into a 500
for every account on a hand-granted plan (`plan_source="manual"`, paid tier —
the only shape whose `access_state` reaches that line instead of returning
early).

Pure in-memory: no DB, no HTTP.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.user import User
from app.schemas.auth import UserResponse
from tests.factories.users import ACTIVE_WHATEVER_THE_BALANCE


def _row(**overrides) -> User:
    """A detached ORM row — the shape the first validation pass sees."""
    now = datetime.now(timezone.utc)
    defaults = dict(
        id=uuid.uuid4(),
        email="granted@example.com",
        name="Granted",
        password_hash=None,
        is_email_verified=True,
        is_admin=False,
        status="active",
        plan="pro",
        plan_source="manual",
        plan_expires_at=now + timedelta(days=30),
        subscription_status=None,
        # Column defaults land at INSERT; a detached row has to say it itself.
        subscription_paused=False,
        is_app_reviewer=False,
        payg_access=True,
        created_at=now,
        updated_at=now,
    )
    defaults.update(overrides)
    ACTIVE_WHATEVER_THE_BALANCE.add(defaults["id"])  # no balance to read: no DB here
    return User(**defaults)


@pytest.mark.parametrize(
    "plan_source,plan",
    [
        ("manual", "pro"),  # the shape that 500'd: reaches plan_expires_at
        ("stripe", "pro"),
        ("system", "free"),
    ],
)
def test_revalidating_the_response_does_not_explode(plan_source, plan):
    """The second pass must not reach for a column `UserResponse` has no room for."""
    first = UserResponse.model_validate(_row(plan_source=plan_source, plan=plan))

    second = UserResponse.model_validate(first)

    assert second.access_state == first.access_state


def test_manual_grant_keeps_its_computed_state_across_the_second_pass():
    """The value survives re-validation as a plain field, not by recomputation."""
    row = _row(plan_source="manual", plan="pro")

    first = UserResponse.model_validate(row)
    second = UserResponse.model_validate(first)

    assert first.access_state == "active"
    assert second.access_state == "active"


def test_dict_input_is_not_mistaken_for_a_row():
    """A plain dict carries no billing columns; it must not be probed for them."""
    payload = UserResponse.model_validate(_row()).model_dump()

    assert UserResponse.model_validate(payload).access_state == "active"
