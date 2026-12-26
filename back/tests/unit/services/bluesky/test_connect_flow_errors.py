"""Bluesky connect start (``connect_flow.get_bluesky_auth_url``): what a typed
handle that does not resolve tells the user.

The dialog's handle field is optional; a user who mistypes it must learn the
handle was not found and that leaving it blank signs in on Bluesky (a
user typed a non-existent handle twice, saw only "Could not resolve…", quit).
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.config import settings
from app.services.bluesky import connect_flow


@pytest.fixture
def _configured(monkeypatch):
    monkeypatch.setattr(settings, "bluesky_client_secret_jwk", "set")


def _raise(*_a, **_kw):
    raise ValueError("handle did not resolve")


async def test_unresolvable_handle_says_check_spelling_or_leave_blank(_configured, monkeypatch):
    monkeypatch.setattr(connect_flow.identity, "resolve_identity", _raise)

    with pytest.raises(HTTPException) as exc:
        await connect_flow.get_bluesky_auth_url("nobody-here.bsky.social", "u1")

    assert exc.value.status_code == 400
    assert exc.value.detail == (
        "We couldn't find the Bluesky handle nobody-here.bsky.social. Check the "
        "spelling, or leave the field blank and sign in on Bluesky."
    )


@pytest.mark.parametrize("typed", ["Alice.bsky.social", "@ALICE", " alice.bsky.social "])
async def test_a_handle_is_looked_up_in_lower_case(_configured, monkeypatch, typed):
    asked = []

    def _resolve(handle):
        asked.append(handle)
        raise ValueError("stop here")

    monkeypatch.setattr(connect_flow.identity, "resolve_identity", _resolve)
    with pytest.raises(HTTPException):
        await connect_flow.get_bluesky_auth_url(typed, "u1")

    assert asked == ["alice.bsky.social"]


async def test_no_handle_keeps_the_unreachable_message(_configured, monkeypatch):
    monkeypatch.setattr(connect_flow.oauth, "fetch_authserver_meta", _raise)

    with pytest.raises(HTTPException) as exc:
        await connect_flow.get_bluesky_auth_url(None, "u1")

    assert exc.value.status_code == 400
    assert exc.value.detail == "Could not reach Bluesky authorization server. Try again."


async def test_invalid_handle_format_keeps_its_message(_configured, monkeypatch):
    monkeypatch.setattr(connect_flow.identity, "resolve_identity", _raise)

    with pytest.raises(HTTPException) as exc:
        await connect_flow.get_bluesky_auth_url("bad_handle!.com", "u1")

    assert exc.value.status_code == 400
    assert exc.value.detail == "Enter a valid Bluesky handle (e.g. name.bsky.social)."
