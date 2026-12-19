"""The authentication dependency chain, driven through live routes.

`app/api/deps.py` is the only thing between a forged JWT and every user's data, so
each case here exercises the *whole* chain — `OAuth2PasswordBearer` header extraction →
`decode_token` signature/expiry check → `UUID(sub)` → DB row lookup → the status/verified
gates — against a real route rather than by calling the dependency in isolation.

Route per rung (the ladder in `app/api/deps.py`, verified against EXPECTED_GATES):
  * `GET /api/auth/me`      "user"   — `get_current_user` only (banned/unverified pass)
  * `GET /api/accounts`     "active" — `get_current_active_user` (verified + not banned)

Phase 2's `security/test_auth_sweeps.py` proves *every* route rejects; these pin the
exact per-branch behaviour of the dependency those sweeps rely on — the `ValueError`
branch and the never-raises optional path — which a route sweep cannot express.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import jwt

from app.config import settings
from tests.factories import auth_headers, make_user

ME = "/api/auth/me"           # "user" rung
ACTIVE = "/api/accounts"      # "active" rung


def _future() -> datetime:
    return datetime.now(timezone.utc) + timedelta(hours=1)


def _sign(claims: dict, *, secret: str | None = None) -> str:
    """A JWT signed with the app secret unless `secret` overrides it, so a test can
    forge claims or forge the signature independently."""
    return jwt.encode(
        claims, secret or settings.jwt_secret_key, algorithm=settings.jwt_algorithm
    )


# --------------------------------------------------------------------------- #
# happy path
# --------------------------------------------------------------------------- #
def test_get_current_user_resolves_the_row_for_a_valid_token(client, user, as_user):
    resp = client.get(ME, headers=as_user)

    assert resp.status_code == 200
    assert resp.json()["id"] == str(user.id)


# --------------------------------------------------------------------------- #
# missing Authorization
# --------------------------------------------------------------------------- #
def test_missing_authorization_header_is_401_bearer_challenge(client):
    resp = client.get(ME)

    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"


# --------------------------------------------------------------------------- #
# malformed Authorization header
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("header", ["Basic x", "Bearer", "Bearerabc", "token abc"])
def test_malformed_authorization_header_is_401(client, header):
    resp = client.get(ME, headers={"Authorization": header})

    assert resp.status_code == 401


# --------------------------------------------------------------------------- #
# token signed with a foreign secret  (the forge-any-user hole)
# --------------------------------------------------------------------------- #
def test_token_signed_with_foreign_secret_is_rejected(client, user):
    forged = _sign(
        {"sub": str(user.id), "is_admin": True, "status": "active", "exp": _future()},
        secret="not-the-application-signing-secret",
    )

    resp = client.get(ME, headers={"Authorization": f"Bearer {forged}"})

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Could not validate credentials"


# --------------------------------------------------------------------------- #
# validly signed but `sub` claim missing
# --------------------------------------------------------------------------- #
def test_token_without_sub_claim_is_rejected(client):
    token = _sign({"exp": _future()})

    resp = client.get(ME, headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Could not validate credentials"


# --------------------------------------------------------------------------- #
# `sub` present but not a UUID (the ValueError branch — must be 401, not 500)
# --------------------------------------------------------------------------- #
def test_token_with_non_uuid_sub_is_401_not_500(client):
    token = _sign({"sub": "not-a-uuid", "status": "active", "exp": _future()})

    resp = client.get(ME, headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 401, (
        "A non-UUID sub must be caught by the `except ValueError` branch and answered "
        "401 — an unhandled UUID() crash would be a 500 on a hostile input."
    )
    assert resp.json()["detail"] == "Could not validate credentials"


# --------------------------------------------------------------------------- #
# token for a user that no longer exists
# --------------------------------------------------------------------------- #
def test_token_for_deleted_user_is_rejected(client):
    # A syntactically valid uuid4 that no factory in this transaction ever minted.
    token = _sign(
        {"sub": "3fa85f64-5717-4562-b3fc-2c963f66afa6", "status": "active", "exp": _future()}
    )

    resp = client.get(ME, headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Could not validate credentials"


# --------------------------------------------------------------------------- #
# get_current_active_user rejects an unverified email
# --------------------------------------------------------------------------- #
def test_active_gate_rejects_unverified_email(client, unverified_user):
    resp = client.get(ACTIVE, headers=auth_headers(unverified_user))

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Email not verified"
    assert resp.json()["code"] == "email_not_verified"
    assert resp.headers["WWW-Authenticate"] == "Bearer"


# --------------------------------------------------------------------------- #
# get_current_active_user rejects banned / suspended, structured detail
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "status_value,reason,expected_reason",
    [
        ("banned", None, "Your account has been banned."),
        ("banned", "spam bot", "spam bot"),
        ("suspended", None, "Your account has been suspended."),
        ("suspended", "chargeback", "chargeback"),
    ],
)
def test_active_gate_rejects_banned_and_suspended_with_structured_detail(
    client, db, status_value, reason, expected_reason
):
    """The frontend switches on `detail.type` to render the ban/suspend screen, and
    falls back to the default copy when no `status_reason` was set — pin both."""
    account = make_user(db, status=status_value, status_reason=reason)

    resp = client.get(ACTIVE, headers=auth_headers(account))

    assert resp.status_code == 403
    assert resp.json()["detail"] == {"type": status_value, "reason": expected_reason}


# --------------------------------------------------------------------------- #
# get_current_user stamps request.state.user_id for product analytics attribution
# --------------------------------------------------------------------------- #
# `main.py`'s global 500 handler reads `request.state.user_id` to attribute an
# unhandled exception to the real caller (else every error logs against "server").
# `get_current_user` is the only thing that sets it, so pin that seam directly:
# a real Starlette Request + a real DB row lookup, no route plumbing in between.
def _blank_request():
    from starlette.requests import Request

    return Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [], "query_string": b""}
    )


async def test_get_current_user_stamps_request_state_user_id(db, user):
    from app.api.deps import get_current_user
    from app.utils.security import create_access_token

    request = _blank_request()
    assert not hasattr(request.state, "user_id")  # nothing set going in

    resolved = await get_current_user(
        request=request, token=create_access_token(str(user.id)), db=db
    )

    assert resolved.id == user.id
    assert request.state.user_id == str(user.id)


async def test_get_current_user_sets_the_user_id_contextvar(db, user):
    """T06's half of the same seam, and the reason this dependency must stay `async def`.

    `AnalyticsErrorHandler` reads `user_id_var` as the distinct_id fallback for every
    error a route or service catches and logs itself (the ones that never reach the
    global 500 handler and so never see `request.state.user_id`).

    A contextvar write is the one thing that does NOT survive the threadpool hop:
    FastAPI resolves a *sync* dependency via `run_in_threadpool`, and anyio copies
    the context into the worker, so `.set()` there lands in a throwaway copy and
    every such error silently re-attributes to "server". Converting this dependency
    to a plain `def` to keep its blocking query off the event loop would ship
    green without this assertion.

    Calling the dependency directly runs it on this thread, where the write is
    visible either way — so the `iscoroutinefunction` pin below is what actually
    holds the seam shut, and the threadpool assertion is what proves why. Do not
    "simplify" either away. (`tests/unit/api/test_blocking_io_endpoints_are_sync.py`
    pins the same asymmetry structurally, alongside the R2 and blog routes.)
    """
    import inspect

    from starlette.concurrency import run_in_threadpool

    from app.api.deps import get_current_user
    from app.request_context import user_id_var
    from app.utils.security import create_access_token

    assert inspect.iscoroutinefunction(get_current_user), (
        "get_current_user must stay `async def` — a sync dependency is resolved via "
        "run_in_threadpool, where anyio copies the context and the user_id_var write "
        "is discarded. Offload the DB query (see _load_user), not the dependency."
    )

    user_id_var.set(None)  # so the assertion cannot be satisfied by leakage

    resolved = await get_current_user(
        request=_blank_request(), token=create_access_token(str(user.id)), db=db
    )

    assert resolved.id == user.id
    assert user_id_var.get() == str(user.id)

    # And the counter-proof: the same write, made through the threadpool hop a
    # sync dependency would take, does not survive.
    user_id_var.set(None)
    await run_in_threadpool(
        lambda: user_id_var.set(str(user.id))  # noqa: B023 — deliberate, discarded
    )
    assert user_id_var.get() is None


async def test_get_current_user_leaves_state_unset_when_rejected(db):
    """An unauthenticated (rejected) request must not carry a `user_id` — the 500
    handler falls back to "server" only when the attribute is genuinely absent."""
    from fastapi import HTTPException

    from app.api.deps import get_current_user

    request = _blank_request()

    with pytest.raises(HTTPException) as exc:
        await get_current_user(request=request, token="garbage.not.a.jwt", db=db)

    assert exc.value.status_code == 401
    assert not hasattr(request.state, "user_id")
