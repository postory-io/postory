"""Golden snapshot of the Celery beat schedule.

Beat entries are the *only* thing that make the periodic jobs fire — an interval
silently changing (30s → 3000s), a task getting renamed, or an entry being
dropped produces NO error anywhere: the timer just stops meaning what it used to.
This golden pins the whole schedule to a frozen fixture so any such drift turns
into a loud diff.

The fixture is generated ONCE from the live ``celery_app.conf.beat_schedule`` and
committed. It is a baseline of *current* behaviour, not a spec of desired
behaviour — if an entry legitimately changes, regenerate the fixture with
``REGEN_BEAT_GOLDEN=1`` (see ``_regen`` below), review the diff, and commit it.
NEVER hand-edit the fixture just to make this test pass.

The golden granularity is ``{beat-name: (task, schedule_repr)}`` — coarse enough
that unrelated conf edits don't touch it, fine enough that any change to a task
path or an interval/crontab moves the golden.
"""

import json
import os
import re
from numbers import Number
from pathlib import Path

from celery.schedules import crontab

from app import edition_parts
from app.celery_app import celery_app
from app.edition import source_files

FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "beat_schedule_golden.json"
)


def _schedule_repr(schedule) -> str:
    """Stable, human-readable string for a beat ``schedule`` value.

    Covers both float-seconds intervals and ``crontab`` entries so a golden
    string comparison catches an interval flipping from 30s to 3000s or a
    crontab field drifting, without depending on celery's ``repr`` internals.
    """
    if isinstance(schedule, crontab):
        # Standard cron field order: minute hour day-of-month month day-of-week.
        return "crontab: {} {} {} {} {}".format(
            schedule._orig_minute,
            schedule._orig_hour,
            schedule._orig_day_of_month,
            schedule._orig_month_of_year,
            schedule._orig_day_of_week,
        )
    if isinstance(schedule, bool):  # bool is an int subclass — never a schedule
        return "other: " + repr(schedule)
    if isinstance(schedule, Number):
        return "interval: {:.3f}s".format(float(schedule))
    return "other: " + repr(schedule)


def _current_snapshot() -> dict:
    """Build ``{name: [task, schedule_repr]}`` from the live beat schedule."""
    return {
        name: [entry["task"], _schedule_repr(entry["schedule"])]
        for name, entry in celery_app.conf.beat_schedule.items()
    }


def _regen() -> None:
    """Regenerate the frozen fixture from current output. Opt-in only."""
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(
        json.dumps(_current_snapshot(), indent=2, sort_keys=True) + "\n"
    )


if os.environ.get("REGEN_BEAT_GOLDEN"):
    _regen()


def test_beat_schedule_matches_golden():
    """The live beat schedule must byte-match the committed golden fixture.

    A silent interval change, a task rename, or a dropped/added entry all show
    up here as a mismatch between the snapshot and the frozen fixture.
    """
    assert FIXTURE.exists(), (
        f"missing golden fixture {FIXTURE}; regenerate with REGEN_BEAT_GOLDEN=1"
    )
    golden = json.loads(FIXTURE.read_text())
    current = _current_snapshot()

    # Names first — clearest failure when an entry is added or dropped.
    assert sorted(current) == sorted(golden), (
        "beat entry names drifted from the golden set "
        f"(added={sorted(set(current) - set(golden))}, "
        f"removed={sorted(set(golden) - set(current))})."
    )
    # Per-entry (task, schedule_repr) — catches an interval or crontab change.
    for name in sorted(golden):
        assert current[name] == golden[name], (
            f"beat entry {name!r} drifted: {golden[name]} -> {current[name]}"
        )


def test_every_scheduled_task_is_actually_registered():
    """A beat entry naming a task the worker never imported is a silent no-op.

    The golden above compares the schedule to itself, so it happily passes while
    beat dispatches a task nothing can execute — the only symptom is a nightly
    ``Received unregistered task`` in the worker log, which is easy to miss and
    means the job has never once run. This caught exactly that: the retention
    sweep was scheduled at 03:30 while ``app.tasks.retention`` was missing from
    the explicit import block at the bottom of ``celery_app.py``.

    Registration happens through those imports, so a new task needs BOTH the
    beat entry and the import.
    """
    scheduled = {
        entry["task"] for entry in celery_app.conf.beat_schedule.values()
    }
    missing = sorted(scheduled - set(celery_app.tasks))
    assert not missing, (
        "beat schedules tasks the worker has not registered: "
        f"{missing}. Add `import <module>  # noqa: F401, E402` to the task "
        "import block at the bottom of app/celery_app.py."
    )


def test_every_task_module_is_imported_for_registration():
    """Every module in ``app/tasks`` that defines a task must be imported.

    Broader than the beat check above, because a task dispatched with
    ``.delay()`` from request code is just as dead as a scheduled one if the
    worker never imported its module — and far quieter, since there is no timer
    to notice. That is how ``app.tasks.user_purge`` shipped unregistered: the
    account-erasure retries (media objects R2 refused to delete, ADK rows left
    behind) were enqueued by name and would have been discarded by the worker,
    silently defeating the erasure guarantee they exist to provide.

    Deliberately a STATIC check on the source, not an import sweep: importing
    every task module here would drag crawl4ai and litellm into the test
    process and undo the lazy-facade work that keeps the suite fast.
    """
    celery_src = (Path(__file__).resolve().parents[2] / "app" / "celery_app.py").read_text()

    imported = set(re.findall(r"^import app\.tasks\.(\w+)", celery_src, re.M))
    imported |= {name.rsplit(".", 1)[1] for name in (*edition_parts.TASK_MODULES, *edition_parts.NOT_RUN)}

    defines_a_task = re.compile(r"^@(?:shared_task|celery_app\.task|app\.task)\b", re.M)
    missing = sorted(
        path.stem
        for path in source_files("tasks")
        if path.stem != "__init__"
        and path.parent.name == "tasks"
        and defines_a_task.search(path.read_text())
        and path.stem not in imported
    )

    assert not missing, (
        "these app/tasks modules define Celery tasks but are never imported in "
        f"celery_app.py, so the worker cannot run them: {missing}"
    )


def test_no_beat_entry_uses_an_interval_of_a_day_or_more():
    """A daily-or-longer float interval can only ever fire by accident.

    Celery counts a float interval from the moment beat built the entry, and the
    only thing that carries ``last_run_at`` across a restart is the persisted
    schedule DB. A deploy recreates celery-beat, so on a server deployed several
    times a day an entry with a period longer than the gap between deploys resets
    before it ever comes due. Anything
    that infrequent must be a ``crontab``, which re-anchors to the wall clock.
    """
    too_slow = sorted(
        name
        for name, entry in celery_app.conf.beat_schedule.items()
        if isinstance(entry["schedule"], Number)
        and not isinstance(entry["schedule"], bool)
        and float(entry["schedule"]) >= 86400
    )
    assert not too_slow, (
        f"these beat entries use an interval of >= 24h: {too_slow}. Use a crontab "
        "so the cadence survives a deploy instead of restarting from boot."
    )


def test_schedule_repr_distinguishes_intervals():
    """Guard the golden's discriminator: 30s and 3000s must not collapse to the
    same repr, or the golden could not catch the interval-drift it exists for."""
    assert _schedule_repr(30.0) != _schedule_repr(3000.0)
    assert _schedule_repr(30.0) == "interval: 30.000s"
    assert (
        _schedule_repr(crontab(hour=4, minute=0)) == "crontab: 0 4 * * *"
    )
    # An interval and a crontab that both fire "on the hour" stay distinct.
    assert _schedule_repr(3600.0) != _schedule_repr(crontab(minute=0))
