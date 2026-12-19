"""Onboarding checklist — pure/mock unit tier (`app.services.onboarding`).

The mutation helpers (`skip`/`unskip`/`complete`/`skip_all`/`show`/`set_flag`/
`increment_sessions_created`) only ever rewrite `user.onboarding_checklist`, so they are pure
dict-semantics tests on an unpersisted `User` with a `MagicMock` session — that is where the
copy-on-write, sibling-key preservation and completed-user no-op live. The completed-user
short-circuit of `get_onboarding_status` is here too, because its contract is *one* DB query.
The DB-driven half of `get_onboarding_status` (the per-item EXISTS queries, the
per-account item list and the `cost` field) lives in `test_onboarding_status.py`.
"""

from __future__ import annotations

import inspect
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from app.models.user import User
from app.services.onboarding import (
    ONBOARDING_ITEMS,
    _evaluate_items,
    complete_onboarding_step,
    get_onboarding_status,
    increment_sessions_created,
    set_onboarding_flag,
    show_onboarding,
    skip_all_onboarding,
    skip_onboarding_step,
    unskip_onboarding_step,
)
from tests.support.time import NOW, freeze

ALL_KEYS = [item["key"] for item in ONBOARDING_ITEMS]


# ─────────────────────────────────────────────────────────────────────────────
# ONBOARDING_ITEMS — the FE contract
# ─────────────────────────────────────────────────────────────────────────────


class TestOnboardingItemsContract:
    def test_items_have_unique_keys_and_valid_actions(self):
        assert len({item["key"] for item in ONBOARDING_ITEMS}) == len(ONBOARDING_ITEMS)
        for item in ONBOARDING_ITEMS:
            assert item["action_type"] in {"modal", "navigate"}
            # Every navigate action must be a routable path the FE can push.
            if item["action_type"] == "navigate":
                assert item["action_target"].startswith("/")

    def test_the_checklist_is_homes_three_step_path(self):
        # Home's "Get Postory ready" order. The keys are
        # WIRE IDS — every user's stored checklist keys skip/done state under
        # them, so they must not be renamed. `paid_analysis` (a retired
        # step) is gone; a stored value under it is ignored.
        assert ALL_KEYS == [
            "connect_account",
            "first_post",
            "connect_ai",
        ]

    def test_every_item_has_one_short_line_and_a_one_word_cta(self):
        for item in ONBOARDING_ITEMS:
            assert item["cta"] and len(item["cta"].split()) == 1, item["key"]
            # One line each. Users don't read; the tile is not a paragraph.
            assert len(item["label"]) <= 45, item["key"]
            assert len(item["description"]) <= 80, item["key"]

    def test_no_item_hardcodes_a_price_in_its_copy(self):
        # Prices reach the FE through `cost`, so a repricing in app.plans moves
        # the chip and nothing has to be re-proofread.
        for item in ONBOARDING_ITEMS:
            assert not re.search(r"\d+\s*credit", f"{item['label']} {item['description']}")

    def test_every_key_has_a_matching_branch_in_evaluate_items(self):
        # A key added to ONBOARDING_ITEMS with no `key == "..."` branch would silently
        # fall into `else: done = False` and be un-completable forever.
        source = inspect.getsource(_evaluate_items)
        handled = set(re.findall(r'key == "([^"]+)"', source))
        missing = set(ALL_KEYS) - handled
        assert missing == set(), f"keys with no evaluation branch: {missing}"


# ─────────────────────────────────────────────────────────────────────────────
# get_onboarding_status — completed-user short circuit (no DB query for the legacy list)
# ─────────────────────────────────────────────────────────────────────────────


class TestGetOnboardingStatusEarlyReturn:
    def test_completed_user_reports_everything_done_from_one_query(self):
        user = User(onboarding_completed_at=datetime.now(timezone.utc))
        db = MagicMock()

        result = get_onboarding_status(db, user)

        assert result.completed is True
        assert result.completed_count == len(ONBOARDING_ITEMS)
        assert result.skipped_count == 0
        assert result.total == len(ONBOARDING_ITEMS)
        assert [item.key for item in result.items] == ALL_KEYS
        assert all(item.done for item in result.items)
        assert all(not item.skipped for item in result.items)
        # The short circuit is the point: a finished checklist reads nothing.
        assert db.query.call_count == 0


# ─────────────────────────────────────────────────────────────────────────────
# skip_onboarding_step
# ─────────────────────────────────────────────────────────────────────────────


class TestSkipOnboardingStep:
    def test_step_is_marked_skipped(self):
        user = User(onboarding_checklist=None)

        skip_onboarding_step(MagicMock(), user, "first_post")

        assert user.onboarding_checklist == {"first_post": "skipped"}

    def test_other_checklist_entries_survive_a_skip(self):
        user = User(onboarding_checklist={"connect_account": "done"})

        skip_onboarding_step(MagicMock(), user, "first_post")

        assert user.onboarding_checklist == {
            "connect_account": "done",
            "first_post": "skipped",
        }

    def test_step_marked_done_can_be_overwritten_with_skipped(self):
        user = User(onboarding_checklist={"first_post": "done"})

        skip_onboarding_step(MagicMock(), user, "first_post")

        assert user.onboarding_checklist["first_post"] == "skipped"


# ─────────────────────────────────────────────────────────────────────────────
# unskip_onboarding_step
# ─────────────────────────────────────────────────────────────────────────────


class TestUnskipOnboardingStep:
    def test_skipped_step_is_removed_and_persisted(self):
        user = User(onboarding_checklist={"first_post": "skipped", "connect_account": "done"})
        db = MagicMock()

        unskip_onboarding_step(db, user, "first_post")

        assert user.onboarding_checklist == {"connect_account": "done"}
        db.commit.assert_called_once()

    def test_done_step_is_left_untouched_without_a_commit(self):
        user = User(onboarding_checklist={"first_post": "done"})
        db = MagicMock()

        unskip_onboarding_step(db, user, "first_post")

        # Only a "skipped" value is undone; a done step is not.
        assert user.onboarding_checklist == {"first_post": "done"}
        db.commit.assert_not_called()

    def test_absent_step_is_a_no_op(self):
        user = User(onboarding_checklist={"connect_account": "done"})
        db = MagicMock()

        unskip_onboarding_step(db, user, "first_post")

        assert user.onboarding_checklist == {"connect_account": "done"}
        db.commit.assert_not_called()


# ─────────────────────────────────────────────────────────────────────────────
# set_onboarding_flag
# ─────────────────────────────────────────────────────────────────────────────


class TestSetOnboardingFlag:
    def test_flag_is_added_and_item_states_preserved_via_a_new_dict(self):
        original = {"connect_account": "skipped", "first_post": "done"}
        user = User(onboarding_checklist=original)
        db = MagicMock()

        set_onboarding_flag(db, user, "popover_shown", True)

        assert user.onboarding_checklist == {
            "connect_account": "skipped",
            "first_post": "done",
            "popover_shown": True,
        }
        # Copy-on-write: a NEW dict is assigned, the original object is not mutated.
        assert user.onboarding_checklist is not original
        assert "popover_shown" not in original


# ─────────────────────────────────────────────────────────────────────────────
# complete_onboarding_step
# ─────────────────────────────────────────────────────────────────────────────


class TestCompleteOnboardingStep:
    def test_step_is_marked_done(self):
        user = User(onboarding_checklist=None)

        complete_onboarding_step(MagicMock(), user, "first_post")

        assert user.onboarding_checklist == {"first_post": "done"}

    def test_other_checklist_entries_survive_a_completion(self):
        user = User(onboarding_checklist={"connect_account": "skipped"})

        complete_onboarding_step(MagicMock(), user, "first_post")

        assert user.onboarding_checklist == {
            "connect_account": "skipped",
            "first_post": "done",
        }

    def test_step_marked_skipped_can_be_overwritten_with_done(self):
        user = User(onboarding_checklist={"first_post": "skipped"})

        complete_onboarding_step(MagicMock(), user, "first_post")

        assert user.onboarding_checklist["first_post"] == "done"


# ─────────────────────────────────────────────────────────────────────────────
# skip_all_onboarding
# ─────────────────────────────────────────────────────────────────────────────


class TestSkipAllOnboarding:
    def test_completed_at_is_stamped_with_the_current_time(self):
        user = User(onboarding_completed_at=None)

        with freeze():
            skip_all_onboarding(MagicMock(), user)

        assert user.onboarding_completed_at == NOW

    def test_an_existing_completed_at_is_overwritten(self):
        user = User(onboarding_completed_at=NOW - timedelta(days=30))

        with freeze():
            skip_all_onboarding(MagicMock(), user)

        assert user.onboarding_completed_at == NOW

    def test_skipped_all_is_recorded_so_the_launcher_can_come_back(self):
        # The timestamp alone cannot tell "finished" from "dismissed", and the
        # header needs that difference to keep a way back into setup.
        user = User(onboarding_checklist={"first_post": "done"})

        skip_all_onboarding(MagicMock(), user)

        assert user.onboarding_checklist == {"first_post": "done", "skipped_all": True}

    def test_the_checklist_dict_is_copied_on_write(self):
        original = {"first_post": "done"}
        user = User(onboarding_checklist=original)

        skip_all_onboarding(MagicMock(), user)

        assert user.onboarding_checklist is not original
        assert "skipped_all" not in original


# ─────────────────────────────────────────────────────────────────────────────
# show_onboarding — the undo of skip_all
# ─────────────────────────────────────────────────────────────────────────────


class TestShowOnboarding:
    def test_show_clears_the_dismissal_and_the_stamp(self):
        user = User(onboarding_completed_at=NOW, onboarding_checklist={"skipped_all": True})

        show_onboarding(MagicMock(), user)

        assert user.onboarding_completed_at is None
        assert user.onboarding_checklist == {}

    def test_per_item_skips_and_sibling_keys_survive(self):
        user = User(
            onboarding_completed_at=NOW,
            onboarding_checklist={"skipped_all": True, "paid_analysis": "skipped", "intent": "grow"},
        )

        show_onboarding(MagicMock(), user)

        assert user.onboarding_checklist == {"paid_analysis": "skipped", "intent": "grow"}

    def test_the_checklist_dict_is_copied_on_write(self):
        original = {"skipped_all": True}
        user = User(onboarding_completed_at=NOW, onboarding_checklist=original)

        show_onboarding(MagicMock(), user)

        assert user.onboarding_checklist is not original
        assert original == {"skipped_all": True}

    def test_skip_all_then_show_round_trips(self):
        user = User(onboarding_completed_at=None, onboarding_checklist={"first_post": "done"})

        skip_all_onboarding(MagicMock(), user)
        show_onboarding(MagicMock(), user)

        assert user.onboarding_completed_at is None
        assert user.onboarding_checklist == {"first_post": "done"}

    def test_show_undoes_only_the_card_hide_when_the_journey_was_not_dismissed(self):
        user = User(onboarding_completed_at=NOW, onboarding_checklist={
            "start_hidden_setup": NOW.isoformat(), "writing_style": "skipped", "start_hidden_try_plan": True,
        })
        show_onboarding(MagicMock(), user)
        assert user.onboarding_completed_at == NOW
        assert user.onboarding_checklist == {"writing_style": "skipped", "start_hidden_try_plan": True}


# ─────────────────────────────────────────────────────────────────────────────
# increment_sessions_created
# ─────────────────────────────────────────────────────────────────────────────


class TestIncrementSessionsCreated:
    def test_first_session_sets_the_counter_to_one(self):
        user = User(onboarding_checklist=None, onboarding_completed_at=None)

        count = increment_sessions_created(MagicMock(), user)

        assert count == 1
        assert user.onboarding_checklist["sessions_created"] == 1

    def test_existing_counter_is_incremented(self):
        user = User(onboarding_checklist={"sessions_created": 4}, onboarding_completed_at=None)

        count = increment_sessions_created(MagicMock(), user)

        assert count == 5
        assert user.onboarding_checklist["sessions_created"] == 5

    def test_other_checklist_entries_survive_an_increment(self):
        user = User(
            onboarding_checklist={"sessions_created": 1, "paid_analysis": "skipped"},
            onboarding_completed_at=None,
        )

        increment_sessions_created(MagicMock(), user)

        assert user.onboarding_checklist == {"sessions_created": 2, "paid_analysis": "skipped"}

    def test_counter_is_frozen_once_onboarding_is_completed(self):
        user = User(
            onboarding_checklist={"sessions_created": 3},
            onboarding_completed_at=NOW,
        )
        db = MagicMock()

        count = increment_sessions_created(db, user)

        assert count == 3
        assert user.onboarding_checklist["sessions_created"] == 3
        # A completed user is never written to.
        db.commit.assert_not_called()

    def test_a_dismissed_launcher_keeps_counting(self):
        """*Skip all* stamps `completed_at` too. Freezing on that alone lost the
        signal for exactly the users lifecycle targeting is aimed at."""
        user = User(
            onboarding_checklist={"sessions_created": 2, "skipped_all": True},
            onboarding_completed_at=NOW,
        )
        db = MagicMock()

        count = increment_sessions_created(db, user)

        assert count == 3
        assert user.onboarding_checklist["skipped_all"] is True
        db.commit.assert_called_once()

    def test_completed_user_without_a_counter_reads_zero(self):
        user = User(onboarding_checklist=None, onboarding_completed_at=NOW)
        db = MagicMock()

        count = increment_sessions_created(db, user)

        assert count == 0
        assert user.onboarding_checklist is None
        db.commit.assert_not_called()
