"""live-request auth sweeps across user-facing routes.

`test_route_gates.py` proves the *dependency graph* is what we declared. These prove
the graph actually rejects: each test issues a real HTTP request per route through
`raw_client` (no `dependency_overrides`, no lifespan) and asserts the gate's own response.

    S6  every gated route           401 "Not authenticated" with no Authorization header
    S7  every gated route           401 for a JWT signed with a foreign secret
    S8  every "active" route        403 {"type": "banned"} / {"type": "suspended"}
    S8b the 10 "user" routes        still served to a banned account — deliberate, §94.13
    S9  every "active" route        401 "Email not verified"

The enumeration is `EXPECTED_GATES`, not a hand-written list: S1 pins that dict to the live
route table, so a new route joins these sweeps automatically and a route that quietly loses
its gate fails here as well as there.

Each test sweeps its routes in a loop and reports **every** offender at once rather than
parametrising the ~1050 (route, caller) pairs into separate cases. Two reasons, both
mechanical: a parametrised case pays for its own transaction, TestClient, respx patch and
user row, which measured ~20x the wall clock of the same requests in a loop and put the
module out of reach as a thing anyone runs before pushing; and one broken gate should tell
you about every route it broke, not just the alphabetically first one. The route is named in
the failure message, which is what the parametrised id would have given you.

Nothing mutates. Every rejection in S6-S7 and S9 happens inside a *dependency*, so the
handler body never runs — the asserted `detail` string is itself the proof, since a handler
that ran could not have produced it. S6-S7 additionally pin the `users` row count.
"""

from __future__ import annotations

import re

from tests.factories import make_user
from tests.integration.api.security.expected_gates import EXPECTED_GATES

# A syntactically valid UUID that no factory ever mints, so a path param that does reach a
# handler finds nothing. Fixed rather than random: a red sweep must reproduce from its own
# failure message.
ABSENT_ID = "3fa85f64-5717-4562-b3fc-2c963f66afa6"

def _fill(path: str) -> str:
    """Substitute every `{param}` so the request reaches the route it targets."""
    return re.sub(
        r"\{(\w+)\}",
        lambda m: ABSENT_ID if m.group(1).endswith("_id") else "x",
        path,
    )


# Admin-only routes are outside this suite by policy.
GATED_ROUTES = sorted(
    (method, path)
    for (method, path), gate in EXPECTED_GATES.items()
    if gate in ("active", "user") and not path.startswith("/api/admin/")
)

ACTIVE_ROUTES = sorted(
    (method, path) for (method, path), gate in EXPECTED_GATES.items() if gate == "active"
)

# The `"user"` rung: `get_current_user` alone — no `is_email_verified`, no status check. A
# banned account still reaches these handlers and that is intentional: a banned user
# has to be able to read `/me` and delete their own account. Listed literally, with real
# param values, so the handler actually runs; `{step}`/`{flag}` reject unknown values with
# 400, which would make a filled-in "x" indistinguishable from a gate that started rejecting.
#
# `expected=None` marks the one route whose handler cannot complete under test.
# `delete_user_account` wipes the ADK `sessions`/`events` tables, which are ADK-managed and
# absent from the Alembic-built test database, so the request 500s *after* the gate passed
# it. Asserting 2xx there would assert the ADK schema; asserting "the gate did not reject it"
# asserts the gate, which is the subject.
USER_GATE_ROUTES = [
    # (method, path, expected_status)
    ("GET", "/api/auth/me", 200),
    ("GET", "/api/auth/onboarding-status", 200),
    ("POST", "/api/auth/onboarding/skip-all", 200),
    ("POST", "/api/auth/onboarding/show", 200),
    ("PATCH", "/api/auth/onboarding/flag/popover_shown", 200),
    ("PATCH", "/api/auth/onboarding/connect_account", 200),
    ("PATCH", "/api/auth/onboarding/connect_ai/skip", 200),
    ("PATCH", "/api/auth/onboarding/connect_ai/unskip", 200),
    ("DELETE", "/api/auth/account", None),
]
# The request body a `"user"` route needs to reach its 2xx (a bare request 422s
# after the gate, which would read as "the handler did not complete").
USER_GATE_BODIES: dict[tuple[str, str], dict] = {}


def _user_count(db) -> int:
    from app.models.user import User

    return db.query(User).count()


def _detail(response):
    try:
        return response.json().get("detail")
    except (ValueError, AttributeError):  # a gate never answers with a non-object body
        return response.text[:120]


def _sweep(client, routes, headers=None):
    """Yield `(method, path, status_code, detail)` for one request per route."""
    for method, path in routes:
        response = client.request(method, _fill(path), headers=headers or {})
        yield method, path, response.status_code, _detail(response)


def _report(offenders: list[str]) -> str:
    return "\n  " + "\n  ".join(offenders)


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
def test_all_gated_routes_401_without_a_token(raw_client, db):
    users_before = _user_count(db)

    offenders = [
        f"{method} {path} -> {code} {detail!r}"
        for method, path, code, detail in _sweep(raw_client, GATED_ROUTES)
        if code != 401 or detail != "Not authenticated"
    ]

    assert offenders == [], (
        f"{len(offenders)} of {len(GATED_ROUTES)} gated routes answered an anonymous caller "
        "with something other than 401 'Not authenticated':" + _report(offenders) + "\n"
        "  2xx = the route is unauthenticated. If that is intended it belongs in "
        "PUBLIC_ALLOWLIST, and that is a security review, not a fixup.\n"
        "  404 = the handler ran and looked something up before authenticating, which tells "
        "anyone on the internet whether an id exists.\n"
        "  422 = validation ran first, so the auth check is not a dependency and cannot be "
        "relied on."
    )
    assert _user_count(db) == users_before, (
        "An unauthenticated request created or deleted a user row."
    )


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
def test_gated_routes_reject_a_forged_token(raw_client, db, user):
    import jwt

    forged = jwt.encode(
        {"sub": str(user.id), "is_admin": True, "status": "active"},
        "not-the-application-signing-secret",
        algorithm="HS256",
    )
    users_before = _user_count(db)

    offenders = [
        f"{method} {path} -> {code} {detail!r}"
        for method, path, code, detail in _sweep(
            raw_client, GATED_ROUTES, {"Authorization": f"Bearer {forged}"}
        )
        if code != 401 or detail != "Could not validate credentials"
    ]

    assert offenders == [], (
        f"{len(offenders)} of {len(GATED_ROUTES)} gated routes accepted a JWT signed with a "
        "foreign secret:" + _report(offenders) + "\n"
        "The payload names a real user id and claims is_admin=True, so anything other than "
        "401 means the signature was never verified and every gate in the app is decorative."
    )
    assert _user_count(db) == users_before, (
        "A request bearing a forged token created or deleted a user row."
    )


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
def test_active_gate_routes_reject_banned_and_suspended(
    raw_client, db, banned_user, suspended_user
):
    from app.utils.security import create_access_token

    blocked = {
        "banned": create_access_token(str(banned_user.id)),
        "suspended": create_access_token(str(suspended_user.id)),
    }

    offenders = []
    for account_status, token in blocked.items():
        for method, path, code, detail in _sweep(
            raw_client, ACTIVE_ROUTES, {"Authorization": f"Bearer {token}"}
        ):
            if code != 403 or not isinstance(detail, dict) or detail.get("type") != account_status:
                offenders.append(f"[{account_status}] {method} {path} -> {code} {detail!r}")

    assert offenders == [], (
        f"{len(offenders)} of {2 * len(ACTIVE_ROUTES)} (route, status) pairs failed to shut "
        "out a banned or suspended account:" + _report(offenders) + "\n"
        "get_current_active_user answers 403 with a structured detail the frontend switches "
        "on, so a bare string here breaks the ban screen even when the status code is right, "
        "and a 2xx means an account we took away still has the product."
    )


def test_user_gate_routes_still_serve_a_banned_account(raw_client, db):
    """The `"user"` rung sits deliberately below the ban check — pin it or it drifts.

    The other half of S8. These routes are reachable by a banned account on purpose; the
    failure this catches is the silent one, where someone swaps `CurrentUser` for `ActiveUser`
    in `auth.py` and a banned user can no longer read `/me` or delete their own account.
    """
    from app.utils.security import create_access_token

    refused = []
    for method, path, expected in USER_GATE_ROUTES:
        blocked = make_user(db, status="banned")
        token = create_access_token(str(blocked.id))

        response = raw_client.request(
            method,
            path,
            headers={"Authorization": f"Bearer {token}"},
            json=USER_GATE_BODIES.get((method, path)),
        )

        rejected_by_a_gate = response.status_code in (401, 403)
        if rejected_by_a_gate or (expected is not None and response.status_code != expected):
            refused.append(f"{method} {path} -> {response.status_code} {_detail(response)!r}")

    assert refused == [], (
        "These routes are gated by `get_current_user`, which by design checks neither "
        "is_email_verified nor status, and a banned account must still reach them:"
        + _report(refused)
        + "\nIf the change was intentional, update EXPECTED_GATES and §94.13 first — moving a "
        "route from `user` to `active` locks banned users out of deleting their own account."
    )


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
def test_active_gate_routes_reject_unverified(raw_client, db, unverified_user):
    from app.utils.security import create_access_token

    token = create_access_token(str(unverified_user.id))

    offenders = [
        f"{method} {path} -> {code} {detail!r}"
        for method, path, code, detail in _sweep(
            raw_client, ACTIVE_ROUTES, {"Authorization": f"Bearer {token}"}
        )
        if code != 401 or detail != "Email not verified"
    ]

    assert offenders == [], (
        f"{len(offenders)} of {len(ACTIVE_ROUTES)} active-gate routes served an account whose "
        "email address was never verified:" + _report(offenders) + "\n"
        "Anyone can register with an address they do not own, so an unverified session is an "
        "unauthenticated session wearing a token."
    )
