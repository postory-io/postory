"""Per-account settings resolvers (`app.services.account_settings`).

`resolve_field` picks a manual override over the auto value ONLY when auto is disabled and the
override is not `None` — so an empty-string override is a deliberate blank that must win, not
fall back. `get_resolved_bio` layers `enriched_bio or bio` under that rule. These are pure
functions over plain objects.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.services.account_settings import get_resolved_bio, resolve_field


# ─── resolve_field ───────────────────────────────────────────────────────────


def test_resolve_field_auto_wins_when_auto_enabled():
    assert resolve_field("auto", "override", auto_enabled=True) == "auto"


def test_resolve_field_auto_used_when_override_is_none():
    assert resolve_field("auto", None, auto_enabled=False) == "auto"


def test_resolve_field_empty_string_override_is_a_deliberate_blank():
    # "" is not None, so with auto off it must win over the auto value.
    assert resolve_field("auto", "", auto_enabled=False) == ""


# ─── get_resolved_bio ────────────────────────────────────────────────────────


def _conn(*, enriched_bio, bio, bio_override, bio_auto_enabled):
    return SimpleNamespace(
        enriched_bio=enriched_bio,
        bio=bio,
        bio_override=bio_override,
        bio_auto_enabled=bio_auto_enabled,
    )


def test_resolved_bio_prefers_enriched_when_auto_on():
    conn = _conn(enriched_bio="enriched", bio="raw", bio_override=None, bio_auto_enabled=True)
    assert get_resolved_bio(conn) == "enriched"


def test_resolved_bio_falls_back_to_raw_bio_when_enriched_absent():
    with_none = _conn(enriched_bio=None, bio="raw", bio_override=None, bio_auto_enabled=True)
    with_empty = _conn(enriched_bio="", bio="raw", bio_override=None, bio_auto_enabled=True)
    assert get_resolved_bio(with_none) == "raw"
    assert get_resolved_bio(with_empty) == "raw"


def test_resolved_bio_uses_override_when_auto_off():
    conn = _conn(enriched_bio="enriched", bio="raw", bio_override="X", bio_auto_enabled=False)
    assert get_resolved_bio(conn) == "X"
