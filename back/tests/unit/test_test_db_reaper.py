"""The abandoned-test-database reaper judges PIDs only from its own pid namespace,
and any host's idle database only by its age stamp.

postory-postgres is shared by the dev `back`, worktree `wt-back` containers and host-run
pytest. A PID from another namespace says nothing here, so a run must never drop another
host's database however dead its PID looks from this side.
"""

from __future__ import annotations

from tests.support.db_names import (
    PG_NAME_MAX,
    aged_databases,
    drop_abandoned_test_databases,
    host_tag,
    is_template_name,
    reapable_pid,
    run_db_name,
    stale_templates,
    stamp_age,
    template_db_name,
    template_last_used,
)

OWN = run_db_name("postory_test", "gw0", "abc123def456", 4242)
OWN_DEAD = run_db_name("postory_test", "gw1", "abc123def456", 77)
OTHER_HOST_DEAD = run_db_name("postory_test", "main", "fff999eee888", 77)
OLD_FORMAT_DEAD = "postory_test_main_77"


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _FakeConn:
    """Answers the SELECT with `idle` (names, or `(name, comment, backends)` rows) and
    records every DROP and COMMENT."""

    def __init__(self, idle):
        self.rows = [r if isinstance(r, tuple) else (r, None, 0) for r in idle]
        self.dropped: list[str] = []
        self.forced: list[str] = []
        self.stamped: list[str] = []

    def execute(self, clause, params=None):
        sql = str(clause)
        if sql.startswith("DROP DATABASE"):
            self.dropped.append(sql.split('"')[1])
            if "FORCE" in sql:
                self.forced.append(sql.split('"')[1])
            return None
        if sql.startswith("COMMENT ON DATABASE"):
            self.stamped.append(sql.split('"')[1])
            return None
        return _Rows(self.rows)


def test_reaper_skips_other_host_and_old_format_but_drops_own_dead_pid():
    conn = _FakeConn([OWN_DEAD, OTHER_HOST_DEAD, OLD_FORMAT_DEAD])

    drop_abandoned_test_databases(
        conn, prefix="postory_test", template="postory_test_tpl", own=OWN,
        alive=lambda pid: False,  # every PID is dead in this namespace
    )

    assert conn.dropped == [OWN_DEAD]


def test_reaper_keeps_own_host_database_whose_pid_is_alive():
    conn = _FakeConn([OWN_DEAD])

    drop_abandoned_test_databases(
        conn, prefix="postory_test", template="postory_test_tpl", own=OWN,
        alive=lambda pid: True,
    )

    assert conn.dropped == []


def test_reapable_pid_reads_only_own_tag():
    assert reapable_pid(OWN_DEAD, OWN) == 77
    assert reapable_pid(OTHER_HOST_DEAD, OWN) is None
    assert reapable_pid(OLD_FORMAT_DEAD, OWN) is None


def test_host_tag_is_lowercase_alphanumeric():
    assert host_tag("Janets-MacBook-Pro.local") == "janetsmacbookprolocal"
    assert host_tag("3f2a9c1b7d0e") == "3f2a9c1b7d0e"
    assert host_tag("--") == "unknown"


def test_long_tag_is_cut_to_fit_postgres_identifier_limit():
    name = run_db_name("postory_test", "gw15", "x" * 200, 4194304)
    assert len(name.encode()) <= PG_NAME_MAX
    assert reapable_pid(name, name) == 4194304
    long_prefix = run_db_name("p" * 40, "gw15", "x" * 200, 4194304)
    assert len(long_prefix.encode()) <= PG_NAME_MAX


# --- templates: one per migration set, reaped by last use ------------------ #
FP_MAIN = "0123456789abcdef" * 2
FP_WT = "fedcba9876543210" * 2
DAY = 86400.0
NOW = 1_800_000_000.0


def _stamp(epoch: float) -> str:
    return f"postory-test-template last_used={int(epoch)}"


def test_template_name_is_per_fingerprint_and_fits():
    main, wt = template_db_name("postory_test", FP_MAIN), template_db_name("postory_test", FP_WT)
    assert main == "postory_test_tpl_0123456789ab"
    assert main != wt
    assert is_template_name(main, "postory_test") and is_template_name(wt, "postory_test")
    assert is_template_name("postory_test_tpl", "postory_test")  # the old fixed name
    assert not is_template_name("postory_test_a4_tpl", "postory_test")  # another prefix's
    assert not is_template_name(OWN_DEAD, "postory_test")
    assert len(main.encode()) <= PG_NAME_MAX


def test_stale_templates_keeps_current_busy_and_recent_drops_old_stamps_unknown():
    current = template_db_name("postory_test", FP_MAIN)
    old = template_db_name("postory_test", "aaaaaaaaaaaa" + "0" * 20)
    busy_old = template_db_name("postory_test", "bbbbbbbbbbbb" + "0" * 20)
    recent = template_db_name("postory_test", FP_WT)
    rows = [
        (current, _stamp(NOW - 30 * DAY), 0),      # current: never, however old
        (old, _stamp(NOW - 4 * DAY), 0),           # unused 4 days: dropped
        (busy_old, _stamp(NOW - 9 * DAY), 1),      # a backend on it: kept
        (recent, _stamp(NOW - 1 * DAY), 0),        # another checkout's, in use: kept
        ("postory_test_tpl", None, 0),             # old name, age unknown: stamped
        ("postory_test_a4_tpl", None, 0),          # another prefix: not ours
    ]

    drop, stamp = stale_templates(rows, prefix="postory_test", current=current, now=NOW)

    assert drop == [old]
    assert stamp == ["postory_test_tpl"]


def test_old_fixed_name_is_dropped_once_its_stamp_ages():
    rows = [("postory_test_tpl", _stamp(NOW - 4 * DAY), 0)]
    drop, _ = stale_templates(rows, prefix="postory_test", current="x", now=NOW)
    assert drop == ["postory_test_tpl"]


def test_template_last_used_reads_only_our_stamp():
    assert template_last_used(_stamp(NOW)) == NOW
    assert template_last_used(None) is None
    assert template_last_used("someone else's comment") is None
    assert template_last_used("postory-test-template last_used=soon") is None


def test_abandoned_reaper_never_touches_a_template():
    fp_digits = "123456789012" + "0" * 20  # a fingerprint that is all digits
    conn = _FakeConn([template_db_name("postory_test", fp_digits), "postory_test_tpl", OWN_DEAD])

    drop_abandoned_test_databases(
        conn, prefix="postory_test", template="postory_test_tpl_000000000000", own=OWN,
        alive=lambda pid: False,
    )

    assert conn.dropped == [OWN_DEAD]


# --- any host's run database, reaped by age --------------------------------- #
def _run_stamp(epoch: float) -> str:
    return f"postory-test-run created={int(epoch)}"


def test_aged_databases_drops_old_idle_of_any_host_or_prefix_and_stamps_unknown():
    current = template_db_name("postory_test", FP_MAIN)
    other_tpl = template_db_name("postory_test", FP_WT)
    rows = [
        (OTHER_HOST_DEAD, _run_stamp(NOW - 3 * DAY), 0),        # another host's, old: dropped
        ("postory_test_a4_tpl", _stamp(NOW - 5 * DAY), 0),      # another prefix's tpl, old
        ("postory_test_a4_main_hx_9", _run_stamp(NOW - 3 * DAY), 0),  # another prefix's run
        (run_db_name("postory_test", "main", "fff", 8), _run_stamp(NOW - 1 * DAY), 0),  # recent
        (run_db_name("postory_test", "main", "ee", 9), _run_stamp(NOW - 9 * DAY), 1),  # busy
        (current, _stamp(NOW - 30 * DAY), 0),                   # current template: never
        (other_tpl, _stamp(NOW - 30 * DAY), 0),                 # our template: stale_templates'
        ("postory_test_tpl", None, 0),                          # our old template name too
        (OWN, _run_stamp(NOW - 30 * DAY), 0),                   # our own: never
        (OLD_FORMAT_DEAD, None, 0),                             # legacy, unstamped: stamped
        ("postory_test_b1_tpl", "someone's note", 0),           # foreign comment: stamped
    ]

    drop, stamp = aged_databases(rows, prefix="postory_test", template=current, own=OWN, now=NOW)

    assert drop == [OTHER_HOST_DEAD, "postory_test_a4_tpl", "postory_test_a4_main_hx_9"]
    assert stamp == [OLD_FORMAT_DEAD, "postory_test_b1_tpl"]


def test_unstamped_gets_full_grace_from_first_sight():
    first = _FakeConn([OLD_FORMAT_DEAD])
    drop_abandoned_test_databases(first, prefix="postory_test", template="t", own=OWN,
                                  alive=lambda pid: False, now=NOW)
    assert first.dropped == [] and first.stamped == [OLD_FORMAT_DEAD]

    later = [(OLD_FORMAT_DEAD, _run_stamp(NOW), 0)]
    assert aged_databases(later, prefix="postory_test", template="t", own=OWN,
                          now=NOW + 1.9 * DAY)[0] == []
    assert aged_databases(later, prefix="postory_test", template="t", own=OWN,
                          now=NOW + 2.1 * DAY)[0] == [OLD_FORMAT_DEAD]


def test_reaper_drops_other_host_by_age_without_force_and_own_dead_pid_with_force():
    conn = _FakeConn([
        (OWN_DEAD, _run_stamp(NOW), 0),                   # own host, dead pid, fresh
        (OTHER_HOST_DEAD, _run_stamp(NOW - 3 * DAY), 0),  # other host, old
        (run_db_name("postory_test", "main", "fff", 8), _run_stamp(NOW - 3 * DAY), 2),
    ])

    drop_abandoned_test_databases(conn, prefix="postory_test", template="t", own=OWN,
                                  alive=lambda pid: False, now=NOW)

    assert conn.dropped == [OWN_DEAD, OTHER_HOST_DEAD]
    assert conn.forced == [OWN_DEAD]
    assert conn.stamped == []


def test_stamp_age_reads_run_and_template_stamps():
    assert stamp_age(_run_stamp(NOW)) == NOW
    assert stamp_age(_stamp(NOW - DAY)) == NOW - DAY
    assert stamp_age(None) is None
    assert stamp_age("postory-test-run created=x") is None
