"""Creation caps on `POST /api/sessions`.

Creating a chat used to be entirely free: no plan check, no quota, no rate limit,
and nothing that ever pruned the row — so one account could grow the ADK
`sessions` table without bound at the ~30 r/s nginx allowance.

Two controls, and they stop different things: the per-user ceiling stops a slow
drip that stays under any rate limit forever, the rate limit stops a burst. Both
are asserted to leave *nothing* written on refusal — a refused creation that still
wrote a session row would defeat the whole point.

The counter itself (`adk_session.count_user_sessions`) reads the ADK `sessions`
table, which this database does not have (see `tests/factories/adk_sessions.py`),
so it is stubbed here; its own to_regclass guard is what makes it return 0 rather
than explode in that case.
"""

from __future__ import annotations

import pytest

from app.api.routes import sessions as routes
from tests.factories.adk_sessions import fake_adk  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration


def _create(client, headers, **body):
    payload = {"message": "hello there"}
    payload.update(body)
    return client.post("/api/sessions", json=payload, headers=headers)


@pytest.fixture()
def owned_sessions(monkeypatch):
    """Stub the session counter and record who it was asked about."""
    calls: list = []
    box = {"count": 0}

    def _count(db, user_id):
        calls.append(user_id)
        return box["count"]

    monkeypatch.setattr(routes, "count_user_sessions", _count)
    box["calls"] = calls
    return box


def test_create_is_refused_at_the_per_user_cap_and_writes_nothing(
    client, fake_adk, user, as_user, owned_sessions
):
    """At the ceiling → 429, and no ADK row. The refusal has to land before the
    session is created, or the cap would raise the ceiling by one on every try."""
    owned_sessions["count"] = routes.MAX_SESSIONS_PER_USER

    resp = _create(client, as_user)

    assert resp.status_code == 429
    assert str(routes.MAX_SESSIONS_PER_USER) in resp.json()["detail"]
    assert fake_adk.session_ids(user.id) == []


def test_create_is_allowed_one_below_the_cap(
    client, fake_adk, user, as_user, owned_sessions
):
    """Off-by-one guard: the cap is a ceiling on what you may *own*, so owning
    cap-1 must still let you start one more."""
    owned_sessions["count"] = routes.MAX_SESSIONS_PER_USER - 1

    resp = _create(client, as_user)

    assert resp.status_code == 201
    assert fake_adk.session_ids(user.id) == [resp.json()["id"]]


def test_the_cap_counts_only_the_callers_own_sessions(
    client, fake_adk, user, as_user, owned_sessions
):
    """Counted per account. A counter keyed on anything else would let one heavy
    user lock every other user out of starting a chat."""
    _create(client, as_user)

    assert owned_sessions["calls"] == [user.id]


def test_create_is_rate_limited_per_user(client, fake_adk, user, as_user, rate_limited):
    """The burst control. Keyed on the user, not the IP: an office NAT must not
    share one bucket while an attacker with a proxy pool gets one per address."""
    headers = {**as_user, **rate_limited}
    allowed = int(routes.SESSION_CREATE_RATE_LIMIT.split("/")[0])

    codes = [_create(client, headers).status_code for _ in range(allowed + 1)]

    assert codes[:allowed] == [201] * allowed
    assert codes[-1] == 429
    # The refused request minted nothing, so the limiter is a real gate rather
    # than a status code stapled onto a completed write.
    assert len(fake_adk.session_ids(user.id)) == allowed


def test_new_chat_has_no_calendar_generator_preset(
    client, fake_adk, user, as_user, owned_sessions
):
    """Retired wizard fields cannot give a new ordinary chat implicit placement.
    MCP sets its defaults server-side; the public chat request has no such fields."""
    from app.schemas.session import CreateSessionRequest

    resp = _create(
        client, as_user, studio_origin="calendar",
        placement_default={"kind": "free_slots", "per_day": 1, "count": 3},
    )

    assert resp.status_code == 201
    state = fake_adk.raw_state(user.id, resp.json()["id"])
    for field in ("studio_origin", "placement_default"):
        assert field not in CreateSessionRequest.model_fields
        assert field not in state
