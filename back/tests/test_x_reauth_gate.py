"""The legacy OAuth 1.0a -> 2.0 forced-reconnect gate.

`social_connections.auth_version` is `"oauth2"` | `"oauth1"` | NULL. Any legacy
(non-`"oauth2"`) X connection must be blocked from every API-usage action with a
`409` carrying the machine-readable `x_reauth_required` code the frontend maps to
its migration modal.

Two failure directions matter equally:

* `_is_oauth2` must be *fail-safe* — only an exact `"oauth2"` may open the new
  bearer path. A case-different `"OAuth2"` or a truthy-but-wrong value slipping
  through would let a legacy connection post with credentials it no longer has.
* the gate must be *scoped to X* — firing it on Threads/Bluesky/LinkedIn would
  wrongly force reconnects on platforms that never migrated.

Pure predicate tests over connection-shaped objects; the five call sites that
enforce the gate are exercised in `test_x_reauth_gate_integration.py`.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.x_connector import (
    X_REAUTH_CODE,
    _is_oauth2,
    require_x_oauth2,
    x_requires_reauth,
)


def _conn(**kw) -> SimpleNamespace:
    return SimpleNamespace(**kw)


# --------------------------------------------------------------------------- #
# _is_oauth2
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "auth_version, expected",
    [
        ("oauth2", True),
        ("oauth1", False),
        (None, False),
        ("", False),
        ("OAUTH2", False),          # case-different must NOT open the bearer path
        ("atproto_oauth", False),
    ],
)
def test_is_oauth2_matches_only_exact_lowercase_oauth2(auth_version, expected):
    assert _is_oauth2(_conn(auth_version=auth_version)) is expected


def test_is_oauth2_false_when_attribute_absent():
    """A row/object with no `auth_version` at all (getattr default) is legacy,
    never oauth2."""
    assert _is_oauth2(SimpleNamespace()) is False


# --------------------------------------------------------------------------- #
# x_requires_reauth
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("auth_version", [None, "oauth1"])
def test_x_requires_reauth_true_for_legacy_x(auth_version):
    """A legacy X connection (NULL behaves exactly like `"oauth1"`) must be gated."""
    assert x_requires_reauth(_conn(platform="x", auth_version=auth_version)) is True


def test_x_requires_reauth_false_for_oauth2_x():
    assert x_requires_reauth(_conn(platform="x", auth_version="oauth2")) is False


@pytest.mark.parametrize("platform", ["threads", "bluesky", "linkedin"])
@pytest.mark.parametrize("auth_version", [None, "oauth1", "oauth2", "atproto_oauth"])
def test_x_requires_reauth_false_for_non_x_regardless_of_auth_version(platform, auth_version):
    """The gate is X-only; no other platform migrated, so none may ever trip it —
    including a Threads row that happens to carry a NULL/`oauth1` auth_version."""
    assert x_requires_reauth(_conn(platform=platform, auth_version=auth_version)) is False


# --------------------------------------------------------------------------- #
# require_x_oauth2
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("auth_version", [None, "oauth1"])
def test_require_x_oauth2_raises_409_with_reauth_code_for_legacy_x(auth_version):
    """The 409 body's `code` is the machine-readable contract the FE maps to the
    reconnect modal; its `message` is the human copy. Both must be present."""
    with pytest.raises(HTTPException) as exc:
        require_x_oauth2(_conn(platform="x", auth_version=auth_version))

    assert exc.value.status_code == 409
    assert exc.value.detail["code"] == X_REAUTH_CODE == "x_reauth_required"
    assert exc.value.detail["message"]


@pytest.mark.parametrize(
    "connection",
    [
        SimpleNamespace(platform="x", auth_version="oauth2"),
        SimpleNamespace(platform="threads", auth_version=None),
        SimpleNamespace(platform="bluesky", auth_version="atproto_oauth"),
    ],
)
def test_require_x_oauth2_passes_for_oauth2_x_and_every_non_x(connection):
    """An oauth2 X connection and every non-X connection sail through the gate
    untouched (returns None, no raise)."""
    assert require_x_oauth2(connection) is None
