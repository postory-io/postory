"""An API key's ``scope_required`` says what to tick on that same key.

A key's permissions are edited in Settings → API keys (``update_key_scopes``),
so the refusal names the rows the call still misses and never asks for a new key
(it did until 12-07, which led to one new key per missing permission). An AI app's
refusal is unchanged.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.mcp.errors import Denied, error_body
from app.mcp.links import ai_apps_url, api_keys_url
from app.mcp.registry import require_scope
from app.mcp.scopes import (
    SCOPE_DATA,
    SCOPE_DRAFTS,
    SCOPE_IMPORT,
    SCOPE_PUBLISH,
    SCOPE_READ,
    label,
)

BASE = {SCOPE_READ, SCOPE_DRAFTS}


def _refusal(held: set[str], wanted: str, *, key: bool) -> dict:
    caller = SimpleNamespace(scopes=frozenset(held), key_kind="personal" if key else None)
    with pytest.raises(Denied) as raised:
        require_scope(caller, wanted)
    return error_body(raised.value)


def _rows(message: str) -> str:
    return message.split("Turn on ", 1)[1].split(" for this key", 1)[0]


def test_a_key_refusal_names_the_missing_row_only_and_no_new_key():
    body = _refusal(BASE | {SCOPE_PUBLISH, SCOPE_DATA}, SCOPE_IMPORT, key=True)

    assert body["code"] == "scope_required"
    assert body["required_scope"] == SCOPE_IMPORT
    assert body["settings_url"] == api_keys_url()
    assert _rows(body["message"]) == f'"{label(SCOPE_IMPORT)}"'
    assert f'does not have the "{label(SCOPE_IMPORT)}" permission' in body["message"]
    assert "new key" not in body["message"] + body["hint"]


def test_a_key_missing_a_prerequisite_names_both_rows():
    """Import needs data first: one visit ticks both."""
    body = _refusal(BASE | {SCOPE_PUBLISH}, SCOPE_IMPORT, key=True)

    assert body["required_scope"] == SCOPE_DATA
    assert _rows(body["message"]) == f'"{label(SCOPE_DATA)}", "{label(SCOPE_IMPORT)}"'


def test_an_ai_app_refusal_is_unchanged():
    body = _refusal(BASE | {SCOPE_DATA}, SCOPE_PUBLISH, key=False)

    assert body["message"] == (
        f'This AI app does not have the "{label(SCOPE_PUBLISH)}" permission. The user turns '
        "it on for this app in Postory under Settings → AI agents, and it applies to "
        "this app's next call — no reconnect."
    )
    assert body["settings_url"] == ai_apps_url()
    assert "API key" not in body["hint"] and "with all of these" not in body["message"]
