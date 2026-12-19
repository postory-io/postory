"""The five schedule intervals and the snap rule."""

from app.services.schedule_intervals import INTERVAL_DAYS, snap_interval


def test_the_picker_is_exactly_the_five_everywhere():
    assert INTERVAL_DAYS == (1, 3, 7, 14, 30)


def test_snap_goes_to_the_nearest_ties_down_and_2_to_3():
    expected = {0: 1, 1: 1, 2: 3, 4: 3, 5: 3, 6: 7, 8: 7, 9: 7, 10: 7, 11: 14, 22: 14, 23: 30, 60: 30}
    assert {d: snap_interval(d) for d in expected} == expected
    assert [snap_interval(d) for d in INTERVAL_DAYS] == list(INTERVAL_DAYS)
