"""Reusable Hypothesis strategies for the property-based tier.

These are the shared asset the property tests are built on: without them every
file re-invents the model builder. Everything here is **pure** — it constructs
in-memory objects and never opens a DB session, so it is safe to import from
`tests/unit/property/` where `SessionLocal()` is forbidden.

Factories
---------
- ``handles(platform)`` — strings matching the router ``HANDLE_PATTERN`` for the
  platform ("x": ``[A-Za-z0-9_]{1,15}``; "threads": ``[A-Za-z0-9._]{1,30}``).
- ``wallet_states()`` — ``WalletState`` tuples of (credited_cents, ss, pa, sb),
  credited allowed negative to model an adjustment row.
"""

from __future__ import annotations

from typing import NamedTuple

from hypothesis import strategies as st

# --------------------------------------------------------------------------- #
# Handles — router HANDLE_PATTERN per platform.
# --------------------------------------------------------------------------- #
_HANDLE_REGEX = {
    "x": r"\A[A-Za-z0-9_]{1,15}\Z",
    "threads": r"\A[A-Za-z0-9._]{1,30}\Z",
}


def handles(platform: str = "x") -> st.SearchStrategy[str]:
    """Strings matching the platform's router ``HANDLE_PATTERN`` (fullmatch).

    "x" → ``[A-Za-z0-9_]{1,15}``; "threads" → ``[A-Za-z0-9._]{1,30}``.
    """
    try:
        pattern = _HANDLE_REGEX[platform]
    except KeyError:  # pragma: no cover - guarded by callers
        raise ValueError(f"unknown platform {platform!r}") from None
    return st.from_regex(pattern, fullmatch=True)


# --------------------------------------------------------------------------- #
# Wallet states — the (credited, ss, pa, sb) tuple the balance math is a function of.
# --------------------------------------------------------------------------- #
class WalletState(NamedTuple):
    """Inputs to the wallet balance arithmetic (§93.1c P21/P22).

    ``credited_cents`` may be negative to model an adjustment row; the counts are
    of chargeable balance-funded runs.
    """

    credited_cents: int
    profile_audit_count: int


def wallet_states() -> st.SearchStrategy[WalletState]:
    return st.builds(
        WalletState,
        credited_cents=st.integers(min_value=-10_000, max_value=100_000),
        profile_audit_count=st.integers(min_value=0, max_value=50),
    )
