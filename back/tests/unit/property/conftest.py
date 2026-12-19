"""Hypothesis configuration for the property-based tier.

Two profiles, selected by the `HYPOTHESIS_PROFILE` env var (default `ci`):

- **ci** — `max_examples=50, derandomize=True, deadline=None`. Deterministic across
  machines (a failing CI run reproduces locally), fast enough for the pre-commit hook,
  and no per-example deadline because the container's cold-start jitter would otherwise
  flake a passing property.
- **nightly** — `max_examples=1000`. The nightly CI job exports `HYPOTHESIS_PROFILE=nightly`
  to actually stress the search space.

The `.hypothesis/` example database is deliberately NOT committed (see `.gitignore`): a
committed database makes CI non-reproducible across machines. `derandomize=True` gives the
reproducibility instead.

Everything under `tests/unit/` is already auto-marked `unit` by `tests/unit/conftest.py`;
property files add `@pytest.mark.property` on top and must stay pure (no DB, no I/O), which
the root conftest's `_db_access_policy` enforces by making `SessionLocal()` raise.
"""

from __future__ import annotations

import os

from hypothesis import HealthCheck, Verbosity, settings

settings.register_profile(
    "ci",
    max_examples=50,
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
    verbosity=Verbosity.normal,
)
settings.register_profile(
    "nightly",
    max_examples=1000,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
    verbosity=Verbosity.normal,
)

settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))
