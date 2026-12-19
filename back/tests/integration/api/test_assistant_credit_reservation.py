"""`POST /api/assistant/edit` — the A05 credit reservation and its rate limit.

The credit gate read usage and the meter row was written only after the
LLM round-trip, with nothing in between holding a lock and no `@limiter.limit` on the
route at all. N concurrent requests therefore all passed the gate on the same stale
count, and each could still fire up to three OpenRouter calls at `max_tokens=8192`.

The fix has two halves and this file pins both:

* the route claims a `pending` `assistant_requests` row under a per-user
  `pg_advisory_xact_lock` **before** it spends anything, and
  `count_assistant_this_period` counts that claim — so the serialisation outlives
  the (deliberately short) lock;
* the endpoint carries a per-user `@limiter.limit`, declared BELOW `@router.post`,
  because above it the limit registers against a function the route table never
  sees and is a silent no-op.

Only the OpenRouter client is faked. The route, the gate, the lock, the reservation
row and the limiter are all real.
"""

from __future__ import annotations

import uuid

import pytest

from app.models.agent_request import AgentRequest
from app.models.assistant_request import AssistantRequest
from app.plans import CREDIT_COST_POST_ASSISTANT
from app.services.llm import OpenRouterError
from tests.factories import auth_headers, make_credit_purchase, make_user
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

pytestmark = pytest.mark.integration

URL = "/api/assistant/edit"
MODEL = "claude-haiku-5-5"

# A ledger balance worth plenty of assistant edits: since the 2026-08 sunset no
# plan grants monthly credits, so the wallet is the whole gate.
FUNDED_CREDITS = int(CREDIT_COST_POST_ASSISTANT * 200)

ASSISTANT_TARGETS = ("app.services.post_format.get_llm_client",)



@pytest.fixture()
def user(db):
    """A FUNDED user, overriding the empty-ledger default.

    The Free allowance is 0, so an unfunded account never reaches the assistant
    — every test here would 429 on the gate. The no-credits wall has its own
    tests.
    """
    funded = make_user(db, plan="free")
    make_credit_purchase(db, funded, credits=FUNDED_CREDITS)
    return funded

@pytest.fixture()
def llm(monkeypatch):
    return install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient(), targets=ASSISTANT_TARGETS
    )


def _body(**overrides) -> dict:
    payload = {"post_text": "i has a typo", "instruction": "fix grammar"}
    payload.update(overrides)
    return payload


def _rows(db, user) -> list[AssistantRequest]:
    return db.query(AssistantRequest).filter(AssistantRequest.user_id == user.id).all()


# --------------------------------------------------------------------------- #
# The reservation: claimed before the spend, settled after it
# --------------------------------------------------------------------------- #
def test_credit_reservation_runs_off_the_request_loop(db, user, as_user, client, llm, monkeypatch):
    """A contended advisory lock must leave the event loop free to release it."""
    import asyncio

    from app.services import assistant_credit

    original = assistant_credit.reserve
    execution = []

    def reserve(session, owner):
        assert session is db
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            execution.append("worker")
        else:
            execution.append("event_loop")
        return original(session, owner)

    monkeypatch.setattr(assistant_credit, "reserve", reserve)
    llm.queue({"reply": "Fixed", "new_post_text": "clean"})

    assert client.post(URL, json=_body(), headers=as_user).status_code == 200
    assert execution == ["worker"]
    assert [row.status for row in _rows(db, user)] == ["success"]


# The two-connection race itself — two simultaneous edits on the last half-credit,
# both released into `assistant_credit.reserve` so they contend on the advisory lock — lives
# with the rest of the assistant's money contract, in
# `tests/test_assistant_edit.py::test_concurrent_edits_on_the_last_credit_are_serialised_and_metered`.
# Kept there rather than duplicated here: a race test is `serial` + `slow`, and two
# of them would queue on the same `assistant_credit:<uid>` lock for no extra cover.


# --------------------------------------------------------------------------- #
# The rate limit — and that the decorator actually took effect
# --------------------------------------------------------------------------- #
def test_the_edit_rate_limit_is_registered_and_wraps_the_route(fastapi_app):
    """`@limiter.limit` above `@router.post` registers the limit and decorates a
    function the router never sees — the limit reads as configured while the route
    runs unthrottled. Nine sites in this codebase were dead exactly that way, so
    "declared" is not the assertion; "wrapping the served endpoint" is."""
    route = next(
        r for r in fastapi_app.routes if getattr(r, "path", "") == URL
    )

    assert "app.api.routes.assistant.assistant_edit" in fastapi_app.state.limiter._route_limits
    assert hasattr(route.endpoint, "__wrapped__"), (
        "the limit registered but does not wrap the served endpoint — @limiter.limit "
        "is above @router.post and is a silent no-op"
    )


def test_the_limit_is_keyed_on_the_user_not_the_ip(db, client, monkeypatch, rate_limited):
    """One account's burst must not throttle another user behind the same NAT, and
    an attacker rotating IPs must not get a fresh bucket per address. Both users
    hold a big ledger balance, so nothing here can 429 for lack of credits."""
    install_fake_openrouter(
        monkeypatch,
        FakeOpenRouterClient({"reply": "ok", "new_post_text": "clean"}, repeat_last=True),
        targets=ASSISTANT_TARGETS,
    )
    noisy = make_user(db, plan="free")
    quiet = make_user(db, plan="free")
    make_credit_purchase(db, noisy, credits=FUNDED_CREDITS)
    make_credit_purchase(db, quiet, credits=FUNDED_CREDITS)
    db.flush()

    noisy_headers = {**auth_headers(noisy), **rate_limited}
    statuses = [
        client.post(URL, json=_body(), headers=noisy_headers).status_code for _ in range(21)
    ]

    assert statuses[:20] == [200] * 20, "the limit bit before the declared 20/minute"
    assert statuses[20] == 429

    # Same IP, different account: unaffected.
    quiet_headers = {**auth_headers(quiet), **rate_limited}
    assert client.post(URL, json=_body(), headers=quiet_headers).status_code == 200
