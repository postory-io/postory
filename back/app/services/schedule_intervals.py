"""The schedule picker every tool shares: exactly five intervals.

Every day, every 3 days, every week, every 2 weeks, every month. Used by the
X data autoupdate
(``schemas.auto_run.AutoRunIntervalDays`` mirrors it, and the
front's ``AUTO_RUN_INTERVAL_DAYS``). ``snap_interval`` maps any other day count
to an option — the MCP accepts old values that way, and stored ones
follow the same rule.
"""

INTERVAL_DAYS: tuple[int, ...] = (1, 3, 7, 14, 30)


def snap_interval(days: int) -> int:
    """The nearest option, ties down; 2 goes to 3 (
    2 and 4-5 -> 3, 6 and 8-10 -> 7)."""
    days = int(days)
    if days in INTERVAL_DAYS:
        return days
    if days <= 1:
        return 1
    if days == 2:
        return 3
    return min(INTERVAL_DAYS, key=lambda option: (abs(option - days), option))
