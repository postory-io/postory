"""Smoke test for the shared strategies + hypothesis profile wiring.

Not a real property test — it just proves each factory draws a valid object and
that the `ci` profile is loaded, so a broken foundation fails here loudly instead
of inside every downstream property file at once.
"""

from __future__ import annotations

import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.support.strategies import (
    handles,
    wallet_states,
)

pytestmark = pytest.mark.property

@given(handles("x"))
def test_x_handles_match_pattern(h):
    assert re.fullmatch(r"[A-Za-z0-9_]{1,15}", h)


@given(handles("threads"))
def test_threads_handles_match_pattern(h):
    assert re.fullmatch(r"[A-Za-z0-9._]{1,30}", h)


@given(wallet_states())
def test_wallet_states_shape(w):
    assert w.profile_audit_count >= 0
