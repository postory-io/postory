"""The scope vocabulary itself — pure functions, no database.

``test_mcp_oauth.py`` covers what an authorize request is offered and
``test_mcp_grants.py`` what a consent or a PATCH stores. What neither states in
one place is the vocabulary's own rules, and both of those tests read as
accidents of the flow when the rule is only implied:

- ``OFFER_WITH``: a request that ends up carrying ``postory:data`` is OFFERED
  ``postory:import``, and one that ends up carrying ``postory:drafts`` is
  OFFERED ``postory:publish``, so an app whose registration is narrower than
  the product's vocabulary can still be widened from Settings instead of
  needing a fresh DCR registration (``services/mcp_grants.grantable_scopes``
  derives its ceiling from ``connection_request(registered scope)``). The
  publish arm is the 2026-09-20 incident: claude.ai started registering
  ``postory:read`` alone, the publish row never rendered at consent or in
  Settings, and no reconnect could recover it;
- ``drop_unmet``: a scope whose prerequisite is absent is removed, because a
  grant holding it is one where every tool behind it answers ``scope_required``;
- ``ToolClass.IMPORT`` has a rate bucket of the same name. ``registry.mcp_tool``
  defaults ``rate_class`` to ``RateClass(tool_class.value)``, so a missing
  bucket would raise at import time on the first IMPORT tool — before any test
  of that tool runs.
"""

from __future__ import annotations

from app.config import settings
from app.mcp.ratelimit import _WINDOWS, RateClass
from app.mcp.registry import DEFAULT_TIMEOUTS, MUTATING_CLASSES, ToolClass
from app.mcp.scopes import (
    MCP_SCOPES,
    OPTIONAL_SCOPES,
    SCOPE_DATA,
    SCOPE_DRAFTS,
    SCOPE_IMPORT,
    SCOPE_PUBLISH,
    SCOPE_READ,
    canonical,
    connection_request,
    drop_unmet,
    required_for,
)


def test_import_is_an_optional_row_at_the_end_of_the_canonical_order():
    assert MCP_SCOPES == [
        SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_DATA, SCOPE_IMPORT
    ]
    assert SCOPE_IMPORT in OPTIONAL_SCOPES
    assert required_for(SCOPE_IMPORT) == (SCOPE_DATA, SCOPE_IMPORT)


def test_a_request_carrying_account_data_is_offered_import():
    assert SCOPE_IMPORT in connection_request([SCOPE_DATA])
    assert SCOPE_IMPORT in connection_request(
        [SCOPE_READ, SCOPE_DRAFTS, SCOPE_DATA]
    )


def test_a_request_carrying_drafts_is_offered_publish():
    """An app that may draft is an app the consent page shows the publish row
    to. ``REQUIRED_SCOPES`` puts drafts on every request carrying
    ``postory:read``, so this reaches every real registration."""
    assert SCOPE_PUBLISH in connection_request([SCOPE_DRAFTS])
    assert SCOPE_PUBLISH in connection_request([SCOPE_READ])


def test_a_read_only_registration_is_offered_the_whole_vocabulary():
    """THE 2026-09-20 INCIDENT. claude.ai registered ``postory:read`` and
    nothing else; publishing became unreachable because the row was never
    offered, so it never rendered at consent and never appeared as a checkbox
    in Settings (``mcp_grants.grantable_scopes`` reads this same function).

    Read's old meaning gives it the archive, the archive brings the import row,
    the always-on drafts row brings the publish row. Offered, never granted —
    ``routes/mcp_oauth`` stores only what the user left ticked.
    """
    assert connection_request([SCOPE_READ]) == [
        SCOPE_READ, SCOPE_DRAFTS, SCOPE_PUBLISH, SCOPE_DATA, SCOPE_IMPORT
    ]


def test_a_request_without_account_data_is_not_offered_import():
    assert connection_request([SCOPE_DRAFTS, SCOPE_PUBLISH]) == [
        SCOPE_DRAFTS, SCOPE_PUBLISH
    ]


def test_a_request_without_read_is_left_without_the_base_scope():
    """``oauth_provider.authorize`` refuses a request whose offered set has no
    ``BASE_SCOPE``; ``OFFER_WITH`` must not accidentally put one there."""
    assert SCOPE_READ not in connection_request([SCOPE_DRAFTS])
    assert SCOPE_READ not in connection_request([SCOPE_DATA])


def test_drop_unmet_removes_a_scope_whose_prerequisite_is_absent():
    assert drop_unmet([SCOPE_READ, SCOPE_DRAFTS, SCOPE_IMPORT]) == [
        SCOPE_READ, SCOPE_DRAFTS
    ]
    assert drop_unmet([SCOPE_READ, SCOPE_PUBLISH]) == [SCOPE_READ]


def test_drop_unmet_keeps_a_met_scope_and_the_canonical_order():
    assert drop_unmet([SCOPE_IMPORT, SCOPE_DATA, SCOPE_DRAFTS, SCOPE_READ]) == [
        SCOPE_READ, SCOPE_DRAFTS, SCOPE_DATA, SCOPE_IMPORT
    ]
    assert drop_unmet(MCP_SCOPES) == canonical(MCP_SCOPES)


def test_drop_unmet_is_a_fixed_point():
    """Dropping one scope can leave another's prerequisite unmet. Today's chains
    are one level deep, so the assertion is that nothing survives on a scope
    that was itself dropped."""
    kept = drop_unmet([SCOPE_READ, SCOPE_PUBLISH, SCOPE_IMPORT])
    assert kept == [SCOPE_READ]
    assert drop_unmet(kept) == kept


def test_the_import_tool_class_has_a_bucket_a_timeout_and_the_write_gate():
    assert RateClass(ToolClass.IMPORT.value) is RateClass.IMPORT
    assert ToolClass.IMPORT in MUTATING_CLASSES
    assert DEFAULT_TIMEOUTS[ToolClass.IMPORT] == 20
    # Per-minute and daily, both fail closed (only READ fails open), and both
    # caps are real settings.
    labels = [label for label, _seconds, _attr in _WINDOWS[RateClass.IMPORT]]
    assert labels == ["m", "d"]
    for _label, _seconds, attr in _WINDOWS[RateClass.IMPORT]:
        assert int(getattr(settings, attr)) > 0
