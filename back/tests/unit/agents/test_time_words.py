"""``time_words_this_turn`` — the planner's time quote against the
user's words, a word in any inflected form, a number exactly."""

import pytest

from app.agents.shared.turn_quotes import time_words_this_turn, words_in_order_this_turn


@pytest.mark.parametrize(("message", "quote"), [
    ("понеділок, вівторок і середа о 9:00", "понеділок, вівторок і середу о 9:00"),
    ("заплануй на четвер о 18:00", "у четверга о 18:00"),
    ("в п'ятницю о 10:00", "п'ятниця о 10:00"),
    ("понеділок і середа о 10:00", "у понеділка о 10:00"),
    ("Schedule them Mondays and Fridays at 9:30", "Monday at 9:30"),
    ("Monday, Wednesday and Friday at 10:00", "Wednesday at 10:00"),
])
def test_an_inflected_form_of_the_users_words_passes(message, quote):
    assert time_words_this_turn({"_turn_message": message}, quote)


@pytest.mark.parametrize(("message", "quote"), [
    ("понеділок, вівторок і середа о 9:00", "понеділок, вівторок і суботу о 9:00"),
    ("понеділок, вівторок і середа о 9:00", "середу о 10:00"),
    ("понеділок, вівторок і середа о 9:00", "середу о 9:30"),
    ("Tuesday at 10:00", "Thursday at 10:00"),
    ("Monday at 10:00", "Monday at 11:00"),
    ("Monday at 10", "Monday at 10:00"),
    ("Monday at 9 am", "Monday at 9 pm"),
    ("середа о 9:00", "о 9:00 середа"),  # order still holds
    ("середа о 9:00", ""),
])
def test_another_day_hour_or_order_fails(message, quote):
    assert not time_words_this_turn({"_turn_message": message}, quote)


def test_the_words_check_itself_stays_exact():
    """Counts and limits keep their exact-word check; only times take the tolerance."""
    assert not words_in_order_this_turn({"_turn_message": "середа о 9:00"}, "середу о 9:00")
