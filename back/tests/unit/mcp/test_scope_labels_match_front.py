"""``scopes.SCOPE_LABELS`` says each permission row as the consent page shows it.

Every ``scope_required`` refusal (MCP and ``/api/v1``) and every hint that
names a missing permission reads its words from ``SCOPE_LABELS``; the consent
page and the Connected apps card read them from en.json's ``mcp.scope.*.label``
(``front/src/components/mcp/permissions.ts``). Renamed the rows on
the front alone, and the backend went on sending people to rows that did not
exist. en.json is the one source of truth for the names.
"""

from __future__ import annotations

import json

from app.mcp import scopes
from tests.support.repo import REPO_ROOT

#: Which en.json row each scope is shown as (``permissions.ts``).
ROW_KEY = {
    scopes.SCOPE_READ: "mcp.scope.drafts.label",
    scopes.SCOPE_DRAFTS: "mcp.scope.drafts.label",
    scopes.SCOPE_PUBLISH: "mcp.scope.publish.label",
    scopes.SCOPE_DATA: "mcp.scope.data.label",
    scopes.SCOPE_IMPORT: "mcp.scope.import.label",
}


def _en() -> dict[str, str]:
    return json.loads((REPO_ROOT / "front/src/locales/en.json").read_text(encoding="utf-8"))


def test_every_scope_has_a_row():
    assert set(ROW_KEY) == set(scopes.MCP_SCOPES) == set(scopes.SCOPE_LABELS)


def test_scope_labels_equal_the_consent_rows():
    en = _en()
    assert {s: scopes.SCOPE_LABELS[s] for s in ROW_KEY} == {s: en[k] for s, k in ROW_KEY.items()}


def test_every_row_label_is_modelled():
    en = _en()
    rows = {k for k in en if k.startswith("mcp.scope.") and k.endswith(".label")}
    assert rows == set(ROW_KEY.values())
