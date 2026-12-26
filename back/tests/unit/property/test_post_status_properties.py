"""The parent post's status derived from its delivery rows: ``post_status.derive_scheduled_status``.

The rule, over the ``ScheduledPost.status`` values of one post (currently "scheduled"):
  - any active row (pending/publishing/failed/reminded) -> stay scheduled  (None)
  - else any ``published`` row                          -> "archived"
  - else any row at all (cancelled/skipped)             -> stay scheduled  (None)
  - else (zero rows)                                    -> "draft"

It depends only on which statuses are present, so every set of the seven is checked, whatever the order and
however many rows repeat one. The reconciler it drives: ``tests/integration/services/test_post_status.py``.
"""

from __future__ import annotations

from itertools import combinations

import pytest

from app.services.post_status import derive_scheduled_status

pytestmark = pytest.mark.property

_ACTIVE = ("pending", "publishing", "failed", "reminded")
_TERMINAL_STAY = ("cancelled", "skipped")
_ALPHABET = _ACTIVE + ("published",) + _TERMINAL_STAY

# A different computation than the implementation's cascade of membership checks: a rank per status, the lowest wins.
_RANK = {**dict.fromkeys(_ACTIVE, 0), "published": 1, **dict.fromkeys(_TERMINAL_STAY, 2)}
_RESULT_BY_RANK = {0: None, 1: "archived", 2: None}


def test_every_set_of_rows_follows_the_rule_in_any_order_and_number():
    for size in range(1, len(_ALPHABET) + 1):
        for rows in combinations(_ALPHABET, size):
            expected = _RESULT_BY_RANK[min(_RANK[s] for s in rows)]
            assert derive_scheduled_status(rows) == expected, rows
            assert derive_scheduled_status([*reversed(rows), *rows]) == expected, rows


def test_empty_drops_to_draft():
    """Zero rows ⇒ draft — the ``draft ⇒ zero schedule rows``
    invariant that stops the calendar rendering a post twice."""
    assert derive_scheduled_status([]) == "draft"
