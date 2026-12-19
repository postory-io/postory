"""Property tests for the parent-Post scheduled-status derivation (§93.1 P20).

Target: ``app.services.post_status.derive_scheduled_status`` — the pure helper the
DB-bound ``reconcile_post_scheduled_status`` was refactored onto (behaviour-preserving;
proven by the existing ``tests/integration/services/test_post_status.py`` +
``tests/unit/services/test_scheduling_state_vocabulary.py`` staying green).

The rule, over the multiset of a post's ``ScheduledPost.status`` values (currently
"scheduled"):
  - any active row (pending/publishing/failed/reminded) -> stay scheduled  (None)
  - else any ``published`` row                          -> "archived"
  - else any row at all (cancelled/skipped)             -> stay scheduled  (None)
  - else (zero rows)                                    -> "draft"

P20 (P0): the derived status is a **pure function of the multiset** of statuses
(order- and multiplicity-independent), and the reconciliation it drives is
**idempotent** (the non-``None`` results are terminal, so re-running is a no-op).

Pure/DB-free: only imports the helper + the ``ACTIVE_STATUSES`` constant. No session
is ever opened, so this is safe under the property tier's ``SessionLocal()``-raises policy.
"""

from __future__ import annotations

import random
from collections import Counter
from typing import Iterable, Optional

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.services.post_status import ACTIVE_STATUSES, derive_scheduled_status

pytestmark = pytest.mark.property

# --------------------------------------------------------------------------- #
# The 7-value ScheduledPost.status alphabet (Post statuses like "scheduled" /
# "archived" / "draft" are the *outputs*, never the row inputs).
# --------------------------------------------------------------------------- #
_ACTIVE = ("pending", "publishing", "failed", "reminded")
_TERMINAL_STAY = ("cancelled", "skipped")
_ALPHABET = _ACTIVE + ("published",) + _TERMINAL_STAY

# Everything derive_scheduled_status may return.
_ALLOWED_OUTPUTS = (None, "archived", "draft")


def _status_lists(min_size: int = 0, max_size: int = 12) -> st.SearchStrategy[list]:
    """Multisets over the 7-value ScheduledPost.status alphabet."""
    return st.lists(st.sampled_from(_ALPHABET), min_size=min_size, max_size=max_size)


# --------------------------------------------------------------------------- #
# Independent specification oracle — deliberately a DIFFERENT computation than
# the implementation (per-status priority rank + min(), vs the impl's cascade of
# set-membership checks). A precedence regression in either side diverges, so this
# is a real oracle rather than a copy of the code under test.
# --------------------------------------------------------------------------- #
_RANK = {s: 0 for s in _ACTIVE}  # active dominates: keeps the post scheduled
_RANK["published"] = 1  # then a finished delivery -> archived
_RANK.update({s: 2 for s in _TERMINAL_STAY})  # then cancelled/skipped keep it scheduled

_RESULT_BY_RANK = {0: None, 1: "archived", 2: None}


def _oracle(statuses: Iterable[str]) -> Optional[str]:
    ranks = [_RANK[s] for s in statuses]
    if not ranks:
        return "draft"
    return _RESULT_BY_RANK[min(ranks)]


def _reconcile_step(post_status: str, statuses: Iterable[str]) -> str:
    """Pure model of ``reconcile_post_scheduled_status``'s state transition: the
    rule only fires while the post is "scheduled"; a non-``None`` derivation moves
    it to the terminal status, ``None`` leaves it put."""
    if post_status != "scheduled":
        return post_status
    new = derive_scheduled_status(statuses)
    return post_status if new is None else new


# ======================================================================== #
# P20 — multiset purity
# ======================================================================== #
@given(_status_lists())
def test_output_domain(statuses):
    """The helper only ever emits one of the three legal Post targets — and never
    "scheduled" itself (that is encoded as ``None``). This terminal-output invariant
    is what makes the reconciler idempotent."""
    result = derive_scheduled_status(statuses)
    assert result in _ALLOWED_OUTPUTS
    assert result != "scheduled"


@given(st.data(), _status_lists())
def test_order_independent(data, statuses):
    """Pure function of the *multiset*, not the sequence: shuffling the rows cannot
    change the verdict. Fails if the rule ever became "first/last row wins"."""
    shuffled = list(statuses)
    random.Random(data.draw(st.integers())).shuffle(shuffled)
    assert derive_scheduled_status(shuffled) == derive_scheduled_status(statuses)


@given(_status_lists(), st.integers(min_value=1, max_value=4))
def test_multiplicity_independent(statuses, factor):
    """The verdict depends only on which distinct statuses are *present*, not how
    many times. Duplicating every row (any positive factor) is invariant."""
    assert derive_scheduled_status(statuses * factor) == derive_scheduled_status(statuses)


@given(_status_lists())
def test_depends_only_on_distinct_set(statuses):
    """Corollary: collapsing to the distinct set yields the identical verdict —
    the strongest statement of multiset-purity."""
    distinct = sorted(set(statuses))
    assert derive_scheduled_status(distinct) == derive_scheduled_status(statuses)


# ======================================================================== #
# P20 — matches the independent specification oracle
# ======================================================================== #
@given(_status_lists())
def test_matches_spec_oracle(statuses):
    """Against a min-rank oracle written a different way, over the whole alphabet.
    Catches any precedence swap (e.g. published beating an active row)."""
    assert derive_scheduled_status(statuses) == _oracle(statuses)


# ======================================================================== #
# P20 — the four rule clauses, each independently failable
# ======================================================================== #
@given(_status_lists(min_size=1))
def test_active_always_stays_scheduled(statuses):
    """Any active row present ⇒ stay scheduled (``None``), no matter what else —
    including a ``published`` sibling. A queued/failed post must never be archived
    or dropped out from under the publisher."""
    with_active = statuses + [random.choice(_ACTIVE)]
    assert derive_scheduled_status(with_active) is None


@given(st.lists(st.sampled_from(_TERMINAL_STAY + ("published",)), min_size=1, max_size=8))
def test_published_without_active_archives(statuses):
    """No active row, at least one ``published`` ⇒ archive. Guaranteed here by
    injecting a published row into a pool that has no active statuses."""
    pool = statuses + ["published"]
    assert "published" in pool
    assert not (set(pool) & set(_ACTIVE))
    assert derive_scheduled_status(pool) == "archived"


@given(st.lists(st.sampled_from(_TERMINAL_STAY), min_size=1, max_size=8))
def test_only_terminal_rows_stay_scheduled(statuses):
    """Only cancelled/skipped rows (no active, no published) ⇒ stay scheduled so the
    post keeps its chips in the Scheduled tab. Must NOT drop to draft."""
    assert derive_scheduled_status(statuses) is None


def test_empty_drops_to_draft():
    """Zero rows ⇒ draft — the ``draft ⇒ zero schedule rows``
    invariant that stops the calendar rendering a post twice."""
    assert derive_scheduled_status([]) == "draft"


@given(st.sampled_from(_ALPHABET))
def test_single_status(status):
    """Every singleton multiset resolves per the rule: active/terminal stay, published
    archives."""
    result = derive_scheduled_status([status])
    if status in _ACTIVE or status in _TERMINAL_STAY:
        assert result is None
    else:  # "published"
        assert result == "archived"


# ======================================================================== #
# P20 — idempotency of the reconciliation the helper drives
# ======================================================================== #
@given(
    st.sampled_from(["scheduled", "archived", "draft"]),
    _status_lists(),
)
def test_reconcile_is_idempotent(post_status, statuses):
    """Reconciling twice against the same rows yields the same post status: the first
    pass reaches a fixed point. Holds because the guard only fires while "scheduled"
    and every non-``None`` derivation is terminal — regressing either breaks this."""
    once = _reconcile_step(post_status, statuses)
    twice = _reconcile_step(once, statuses)
    assert once == twice
    # once==twice converges in a single step ONLY because derive's non-``None``
    # outputs are terminal (never "scheduled"): a non-terminal output would leave a
    # scheduled post scheduled and let the rule re-fire indefinitely. Observed through
    # _reconcile_step a "returns scheduled" bug is invisible (it looks like a stay),
    # so assert the load-bearing terminal-output fact directly for every multiset.
    new = derive_scheduled_status(statuses)
    assert new != "scheduled"
    if post_status == "scheduled" and new is not None:
        assert once == new


@given(_status_lists())
def test_reconcile_never_re_enters_scheduled(statuses):
    """A post the rule moved OUT of "scheduled" (archived / draft) is never
    pulled back in on a re-run — the concrete idempotency guarantee callers rely on."""
    new = derive_scheduled_status(statuses)
    moved = _reconcile_step("scheduled", statuses)
    if new is None:
        # rule declined to move the post: it must stay scheduled.
        assert moved == "scheduled"
    else:
        # rule fired: it must leave "scheduled" for a terminal status and stay put
        # on the re-run. A derive that returned "scheduled" (non-terminal) fails here.
        assert moved != "scheduled"
        assert moved == new
        assert _reconcile_step(moved, statuses) == moved


# ======================================================================== #
# Sanity: the constant the helper keys off did not drift.
# ======================================================================== #
def test_active_statuses_constant_pins_alphabet():
    """The helper's active set and this file's alphabet must agree, or the properties
    above silently stop exercising the real rule."""
    assert ACTIVE_STATUSES == _ACTIVE
    assert Counter(_ALPHABET)  # 7 distinct row statuses
    assert set(_ALPHABET) == set(_ACTIVE) | {"published"} | set(_TERMINAL_STAY)
    assert len(set(_ALPHABET)) == 7
