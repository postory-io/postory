"""Names of the per-run test databases, and which of them this process may reap.

Stdlib and sqlalchemy only, no `app` import: `tests/conftest.py` imports it above its
`# --- app imports ---` line.

A run's database is `<prefix>_<worker>_h<host tag>_<pid>`. The PID keeps two runs on
one host apart; the host tag keeps runs in different pid namespaces apart. The dev
`back` container, a worktree's `wt-back` and a host-run pytest all share one
postgres, and a PID means nothing outside its own namespace: before the tag, a run in
one container saw another container's live PID as dead and dropped that run's
database the moment it had no backend.

A template is `<prefix>_tpl_<fingerprint[:12]>`: one per migration set, so the main
checkout and a worktree with other migrations each keep their own and never drop the
other's (before, both rebuilt one `<prefix>_tpl` in turn, 367 migrations each time,
everyone else waiting on the lock ). Each clone stamps its template's
`last_used` in the database comment; `reap_stale_templates` drops one unused for
`TEMPLATE_KEEP_DAYS`.

A run's own host tag cannot reap every dead run: each `docker compose run --rm back-test`
gets a new hostname, so a run killed before its atexit hook leaves a database no later
run shares a tag with. So each run database is stamped `created` in its comment
too, and `drop_abandoned_test_databases` also drops any idle `<prefix>_*` database —
another host's run, another prefix's leftover — whose stamp is older than
`RUN_DB_GRACE_DAYS`; one with no stamp is stamped on first sight and gets the full grace.
"""

from __future__ import annotations

import os
import re
import socket
import time

PG_NAME_MAX = 63  # NAMEDATALEN - 1: postgres truncates a longer identifier
_HOST_TAG_MAX = 24
# A template no run cloned for this long is dropped (with no backends, under the build
# lock). Days, not a count of the newest: main adds migration sets several times a day,
# so "keep the newest N" would evict a quiet worktree's template still in use; a set
# unused for 3 days costs one rebuild if it comes back.
TEMPLATE_KEEP_DAYS = 3
_TEMPLATE_STAMP = "postory-test-template last_used="
# Any idle `<prefix>_*` database (not a template of this prefix) whose stamp is older than
# this is dropped, whatever host made it. A live run's database is minutes old.
RUN_DB_GRACE_DAYS = 2
_RUN_STAMP = "postory-test-run created="


def host_tag(hostname: str | None = None) -> str:
    """The pid namespace's tag: the hostname, `[a-z0-9]` only.

    In a container the hostname is its id (unique per container); on the Mac host it
    is e.g. `Janets-MacBook-Pro.local` → `janetsmacbookprolocal`.
    """
    raw = socket.gethostname() if hostname is None else hostname
    return re.sub(r"[^a-z0-9]", "", raw.lower()) or "unknown"


def run_db_name(prefix: str, worker: str, tag: str, pid: int) -> str:
    """`<prefix>_<worker>_h<tag>_<pid>`, the tag cut so the whole fits 63 bytes."""
    fixed = len(f"{prefix}_{worker}_h_{pid}".encode())
    tag = tag[: max(1, min(_HOST_TAG_MAX, PG_NAME_MAX - fixed))]
    name = f"{prefix}_{worker}_h{tag}_{pid}"
    if len(name.encode()) > PG_NAME_MAX:
        raise ValueError(f"test database name over {PG_NAME_MAX} bytes: {name}")
    return name


def template_db_name(prefix: str, fingerprint: str) -> str:
    """`<prefix>_tpl_<12 hex>`: the template of one migration set."""
    return f"{prefix}_tpl_{fingerprint[:12]}"


def is_template_name(name: str, prefix: str) -> bool:
    """A fingerprinted template of `prefix`, or its old fixed-name `<prefix>_tpl`."""
    return name == f"{prefix}_tpl" or re.fullmatch(
        re.escape(prefix) + r"_tpl_[0-9a-f]{12}", name) is not None


def _stamp_epoch(comment: str | None, stamp: str) -> float | None:
    if not comment or not comment.startswith(stamp):
        return None
    try:
        return float(comment[len(stamp):])
    except ValueError:
        return None


def template_last_used(comment: str | None) -> float | None:
    """The epoch a template was last cloned from, read off its comment; None if unstamped."""
    return _stamp_epoch(comment, _TEMPLATE_STAMP)


def stamp_age(comment: str | None) -> float | None:
    """The epoch a database was created (run) or last used (template); None if unstamped."""
    created = _stamp_epoch(comment, _RUN_STAMP)
    return created if created is not None else template_last_used(comment)


def _comment(conn, name: str, stamp: str, now: float | None) -> None:
    from sqlalchemy import text

    stamp = f"{stamp}{int(time.time() if now is None else now)}"
    conn.execute(text(f"COMMENT ON DATABASE \"{name}\" IS '{stamp}'"))


def stamp_template_used(conn, name: str, now: float | None = None) -> None:
    """Record that a run just cloned (or first saw) template `name`."""
    _comment(conn, name, _TEMPLATE_STAMP, now)


def stamp_run_created(conn, name: str, now: float | None = None) -> None:
    """Record when run database `name` was created (or first seen unstamped)."""
    _comment(conn, name, _RUN_STAMP, now)


def stale_templates(
    rows, *, prefix: str, current: str, now: float, keep_days: float = TEMPLATE_KEEP_DAYS
) -> tuple[list[str], list[str]]:
    """(to drop, to stamp) from `(name, comment, backends)` rows of pg_database.

    Never the current template, never one with a backend. An unstamped one (the old
    fixed name, or a build that died before its first clone) is stamped now and gets
    the full grace from then: its age is unknown, and an old-code worktree may still use
    `<prefix>_tpl`.
    """
    drop, stamp = [], []
    for name, comment, backends in rows:
        if name == current or backends or not is_template_name(name, prefix):
            continue
        used = template_last_used(comment)
        if used is None:
            stamp.append(name)
        elif now - used > keep_days * 86400:
            drop.append(name)
    return drop, stamp


def reap_stale_templates(conn, *, prefix: str, current: str, now: float | None = None) -> list[str]:
    """Drop `prefix`'s templates unused for TEMPLATE_KEEP_DAYS; returns the dropped names.

    Called under the template build lock, which every run (old code too) holds while it
    builds or clones, so no clone can start from a template being dropped here.
    """
    from sqlalchemy import text

    now = time.time() if now is None else now
    rows = conn.execute(
        text(
            "SELECT d.datname, shobj_description(d.oid, 'pg_database'), "
            "(SELECT count(*) FROM pg_stat_activity a WHERE a.datname = d.datname) "
            "FROM pg_database d WHERE d.datname LIKE :pat"
        ),
        {"pat": f"{prefix}\\_tpl%"},
    ).all()
    drop, stamp = stale_templates(rows, prefix=prefix, current=current, now=now)
    for name in stamp:
        stamp_template_used(conn, name, now)
    dropped = []
    for name in drop:
        try:  # no FORCE: a backend that connected since the SELECT keeps its template
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
            dropped.append(name)
        except Exception:  # pragma: no cover - in use, or another run raced us to it
            pass
    return dropped


def reapable_pid(name: str, own_name: str) -> int | None:
    """The PID to check if `name` is a database this process may reap, else None.

    Only a name carrying this process's own host tag (read off `own_name`, so it is the
    same truncation) is ours to judge: its PID lives in our namespace. Another host's
    name, and an old-format name with no tag at all, is left to the runs that can see
    its PID.
    """
    own_tag = own_name.rsplit("_", 2)[-2]
    parts = name.rsplit("_", 2)
    if len(parts) != 3 or parts[1] != own_tag or not parts[2].isdigit():
        return None
    return int(parts[2])


def pid_is_alive(pid: int) -> bool:
    """Whether `pid` (in this pid namespace) could still be running tests.

    A zombie is not: `os.kill(pid, 0)` succeeds against one (the entry survives until
    its parent reaps it), but it will never open another connection. `docker compose
    exec` leaves zombies behind whenever the client is killed while pytest is running,
    and each one used to strand its `postory_test_main_<pid>` database forever.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # exists, owned by someone else
        return True
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            # `comm` is parenthesised and may contain spaces, so split on the LAST ')'.
            state = fh.read().rsplit(b")", 1)[1].split()[0]
    except OSError:  # not Linux, or the process went away between the two checks
        return True
    return state != b"Z"


def aged_databases(
    rows, *, prefix: str, template: str, own: str, now: float,
    grace_days: float = RUN_DB_GRACE_DAYS,
) -> tuple[list[str], list[str]]:
    """(to drop, to stamp) from `(name, comment, backends)` rows of `<prefix>_*` databases.

    Any host's, any longer prefix's: never the current template or our own database,
    never one of this prefix's templates (reap_stale_templates' alone), never one with a
    backend. An unstamped one is stamped now and gets the full grace from then.
    """
    drop, stamp = [], []
    for name, comment, backends in rows:
        if name in (template, own) or backends or is_template_name(name, prefix):
            continue
        age = stamp_age(comment)
        if age is None:
            stamp.append(name)
        elif now - age > grace_days * 86400:
            drop.append(name)
    return drop, stamp


def drop_abandoned_test_databases(
    conn, *, prefix: str, template: str, own: str, alive=pid_is_alive,
    now: float | None = None,
) -> None:
    """Reap `<prefix>_*` databases left by runs that died before their atexit hook.

    Two ways. (1) Own host, dead PID, at once: its name carries this host's tag (see the
    module docstring), it has no active backends, and the PID in its name is no longer
    running. "No backends" alone is not enough — under `-n auto` every xdist worker
    provisions its database before connecting to it, so an idle-but-live sibling
    worker's database looks abandoned for a few hundred milliseconds, and reaping it
    kills that worker's whole session. (2) Any host, by age: `aged_databases`, dropped
    without FORCE so a backend that connected since the SELECT keeps it.
    """
    from sqlalchemy import text

    now = time.time() if now is None else now
    rows = conn.execute(
        text(
            "SELECT d.datname, shobj_description(d.oid, 'pg_database'), "
            "(SELECT count(*) FROM pg_stat_activity a WHERE a.datname = d.datname) "
            "FROM pg_database d "
            "WHERE d.datname LIKE :pat AND d.datname <> :tpl AND d.datname <> :own"
        ),
        {"pat": f"{prefix}\\_%", "tpl": template, "own": own},
    ).all()
    dropped = set()
    for name, _comment_, backends in rows:
        if backends or is_template_name(name, prefix):  # templates: reap_stale_templates'
            continue
        pid = reapable_pid(name, own)
        if pid is None or alive(pid):
            continue
        try:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            dropped.add(name)
        except Exception:  # pragma: no cover - another run may have raced us to it
            pass
    drop, stamp = aged_databases(
        [r for r in rows if r[0] not in dropped], prefix=prefix, template=template, own=own,
        now=now)
    for name in stamp:
        stamp_run_created(conn, name, now)
    for name in drop:
        try:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}"'))
        except Exception:  # pragma: no cover - in use now, or another run raced us to it
            pass
