"""Registry of the server-rendered English strings — the translate-the-app surface.

Everything the SERVER emits as English prose is invisible to react-intl and would
silently ship untranslated the day someone types a message straight into a handler:

  * ``HTTPException(detail=...)`` prose (kwarg *and* positional), incl. the
    ``{"type": ..., "reason": ...}`` banned/suspended dict in ``api/deps.py``;
  * ``LimitExceeded`` / ``FeatureLocked`` ``upgrade_message`` copy (plan_limits);
  * in-app + Telegram notification ``title`` / ``body`` (the ``upsert`` write path);
  * email ``subject`` lines (kwargs and the ``_TEMPLATES`` ``"subject"`` dict entries).

This test AST-scans that surface, freezes every literal into ``server_strings.json``
next to it, and fails when a new un-registered literal appears (or a frozen one
vanishes) — so "new English copy in a handler" becomes a reviewed diff, not a
translation gap discovered in production.

N2 — no server string may embed a locale-formatted number (``f"{x:,}"``): the scan
collects any grouping format-spec on the surface and pins the current offenders.
N3 — locale-specific *date* formats (``strftime("%B")`` → localized month names) are
pinned as a frozen list of sites so a NEW one is a red diff; the existing ones are
CURRENT behaviour, flagged as a concern, not fixed here.

Both site lists are keyed ``<rel>:<qualname>:<fmt>`` — the enclosing def/class
qualname (``<module>`` at module level), never a line number, so an edit above a
pinned site does not move it. A second identical site in the same scope gets a
``#2`` suffix (``#3`` …), so a NEW duplicate there is still a red diff.

DB-free: pure ``ast`` over the source tree — no app import, no network, no clock.

Regenerate after an intended copy change, then review the JSON diff:
    REGEN_SERVER_STRINGS=1 pytest \\
        tests/unit/contract/test_server_strings.py -q
REGEN scans the shared working tree: first prove ``git status --porcelain back/app``
is empty (or stage only your own hunks of the JSON), else another session's
uncommitted edits leak into the fixture.

NOTE: the fixture lives beside this test, not in ``back/contracts/``, because that
directory carries an orphan-file guard (``test_contracts_dir_holds_no_orphan_files``)
that only tolerates files its own extractors emit.
"""

from __future__ import annotations

import ast
import json
import os
import re
from pathlib import Path

import pytest

from app.edition import source_files, source_path

_HERE = Path(__file__).resolve().parent
FIXTURE = _HERE / "server_strings.json"

# --- surface definitions ---------------------------------------------------
LIMIT_CTORS = {"LimitExceeded", "FeatureLocked"}
LIMIT_MSG_KW = ("upgrade_message", "message")
LIMIT_MSG_ATTR = {"upgrade_message", "message"}
# Notification prose is assigned to these locals before the upsert() call.
NOTIF_VARS = {"title", "body", "banner_title", "banner_subtitle", "subtitle"}
# Only these keys of an HTTPException ``detail`` dict carry user-facing prose;
# "type"/"code"/"metric" are machine contracts the FE matches on, not copy.
PROSE_DICT_KEYS = {"reason", "message", "detail", "error", "title", "body"}
# strftime codes that render *localized* names (month/day/AM-PM) — locale-unsafe.
LOCALE_DATE_CODE = re.compile(r"%-?[ABabp]")
# A thousands/underscore grouping option in a format spec (``:,`` / ``:_``).
GROUPING_SPEC = re.compile(r"[,_]")

CATEGORIES = (
    "http_exception_details",
    "limit_messages",
    "notification_strings",
    "email_subjects",
    "locale_date_sites",
    "locale_number_sites",
)

# Keep every test in this module on ONE xdist worker.
#
# The `scanned` fixture is `scope="module"`, but module scope is per worker PROCESS.
# Under `--dist loadgroup` the parametrized cases were handed out per-test, so each
# one landed on a different worker and re-ran `_scan()` (a full ast walk of `app/`)
# from cold — measured at ~19 s of setup EACH. Pinned here, it runs once.
pytestmark = pytest.mark.xdist_group("server_strings_scan")


# --- ast helpers -----------------------------------------------------------
def _func_name(call: ast.Call):
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return None


def _fstring_template(node: ast.JoinedStr) -> str:
    """Normalize an f-string to a stable template: interpolations become ``{}``."""
    parts = []
    for v in node.values:
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            parts.append(v.value)
        else:
            parts.append("{}")
    return "".join(parts)


def _str_literals(node) -> list[str]:
    """Static English strings reachable from ``node`` without running it.

    Descends the shapes copy actually takes: bare constants, f-strings,
    ``a or "fallback"`` (BoolOp) and ``x if c else y`` (IfExp). Dynamic values
    (Name/Attribute/Call) contribute nothing.
    """
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.JoinedStr):
        return [_fstring_template(node)]
    if isinstance(node, ast.BoolOp):
        out: list[str] = []
        for v in node.values:
            out.extend(_str_literals(v))
        return out
    if isinstance(node, ast.IfExp):
        return _str_literals(node.body) + _str_literals(node.orelse)
    return []


def _dict_prose(node: ast.Dict) -> list[str]:
    out: list[str] = []
    for k, v in zip(node.keys, node.values):
        if isinstance(k, ast.Constant) and k.value in PROSE_DICT_KEYS:
            out.extend(_str_literals(v))
    return out


def _all_str_constants(node) -> list[str]:
    return [
        n.value
        for n in ast.walk(node)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]


def _is_prose(s: str) -> bool:
    """A translatable message: has a letter and reads like copy, not a token."""
    s = s.strip()
    if not re.search(r"[A-Za-z]", s):
        return False
    return " " in s or len(s) >= 12


def _qualnames(tree: ast.Module) -> dict[int, str]:
    """``id(node)`` → qualname of its enclosing def/class (``<module>`` at top level).

    Site keys use this instead of a line number, so an unrelated edit above a
    pinned site leaves its key unchanged.
    """
    out: dict[int, str] = {}
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)

    def visit(node, qual: str) -> None:
        out[id(node)] = qual
        if isinstance(node, scopes):
            qual = node.name if qual == "<module>" else f"{qual}.{node.name}"
        for child in ast.iter_child_nodes(node):
            visit(child, qual)

    visit(tree, "<module>")
    return out


def _site_keys(sites: dict[int, tuple[ast.AST, str]], rel: str, quals: dict[int, str]) -> set[str]:
    """``<rel>:<qualname>:<fmt>`` per site; the 2nd+ identical one in a scope gets ``#n``."""
    keys: set[str] = set()
    seen: dict[str, int] = {}
    ordered = sorted(
        sites.values(),
        key=lambda s: (getattr(s[0], "lineno", 0), getattr(s[0], "col_offset", 0)),
    )
    for node, fmt in ordered:
        base = f"{rel}:{quals.get(id(node), '<module>')}:{fmt}"
        seen[base] = seen.get(base, 0) + 1
        keys.add(base if seen[base] == 1 else f"{base}#{seen[base]}")
    return keys


def _grouping_sites(node) -> dict[int, tuple[ast.AST, str]]:
    """Locale-number offenders: format specs with a thousands grouping option."""
    sites: dict[int, tuple[ast.AST, str]] = {}
    for js in ast.walk(node):
        if not isinstance(js, ast.FormattedValue) or js.format_spec is None:
            continue
        spec = "".join(
            c.value
            for c in ast.walk(js.format_spec)
            if isinstance(c, ast.Constant) and isinstance(c.value, str)
        )
        if GROUPING_SPEC.search(spec):
            sites[id(js)] = (js, f"{{:{spec}}}")
    return sites


# --- the scan --------------------------------------------------------------
def _scan() -> dict[str, list[str]]:
    http: set[str] = set()
    limit: set[str] = set()
    notif: set[str] = set()
    subject: set[str] = set()
    locale_date: set[str] = set()
    locale_num: set[str] = set()

    # Per file: site node id → (node, fmt); deduped by node, keyed after the walk.
    date_sites: dict[int, tuple[ast.AST, str]] = {}
    num_sites: dict[int, tuple[ast.AST, str]] = {}

    def take(node, bucket: set[str], rel: str) -> None:
        strings = _dict_prose(node) if isinstance(node, ast.Dict) else _str_literals(node)
        for s in strings:
            if _is_prose(s):
                bucket.add(s)
        num_sites.update(_grouping_sites(node))

    for path in source_files():
        rel = source_path(path).as_posix()
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src)
        except SyntaxError:  # pragma: no cover - source must parse in practice
            continue
        # Notification prose lives at the upsert() write path (or the billing
        # copy table one indirection away) — restrict local-var harvest to those
        # modules so unrelated ``title =`` assignments elsewhere aren't swept in.
        notif_mod = "upsert(" in src or "_NOTIFICATION_COPY" in src
        date_sites.clear()
        num_sites.clear()

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = _func_name(node)
                kw = {k.arg: k.value for k in node.keywords if k.arg}
                if name in ("HTTPException", "CodedHTTPException"):
                    detail = kw.get("detail")
                    if detail is None and len(node.args) >= 2:
                        detail = node.args[1]  # HTTPException(status, detail)
                    if detail is not None:
                        take(detail, http, rel)
                elif name == "AccountNotClosable" and node.args:
                    take(node.args[0], http, rel)  # services/auth.py answers with its text
                elif name in LIMIT_CTORS:
                    for a in LIMIT_MSG_KW:
                        if a in kw:
                            take(kw[a], limit, rel)
                elif name == "upsert":
                    for a in ("title", "body"):
                        if a in kw:
                            take(kw[a], notif, rel)
                if "subject" in kw:
                    take(kw["subject"], subject, rel)
                if name == "strftime" and node.args:
                    fmt = node.args[0]
                    if (
                        isinstance(fmt, ast.Constant)
                        and isinstance(fmt.value, str)
                        and LOCALE_DATE_CODE.search(fmt.value)
                    ):
                        date_sites[id(node)] = (node, fmt.value)
            elif isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if isinstance(k, ast.Constant) and k.value == "subject":
                        take(v, subject, rel)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                if node.value is None:  # bare `x: T` annotation, no value
                    continue
                targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                for t in targets:
                    if isinstance(t, ast.Attribute) and t.attr in LIMIT_MSG_ATTR:
                        take(node.value, limit, rel)  # self.upgrade_message = a or "…"
                    if isinstance(t, ast.Name):
                        if notif_mod and t.id in NOTIF_VARS:
                            take(node.value, notif, rel)
                        # Billing notification copy table (tuples of format
                        # strings) is one indirection from its upsert() call.
                        if re.search(r"NOTIFICATION.*COPY", t.id):
                            for s in _all_str_constants(node.value):
                                if _is_prose(s):
                                    notif.add(s)

        if date_sites or num_sites:
            quals = _qualnames(tree)
            locale_date.update(_site_keys(date_sites, rel, quals))
            locale_num.update(_site_keys(num_sites, rel, quals))

    return {
        "http_exception_details": sorted(http),
        "limit_messages": sorted(limit),
        "notification_strings": sorted(notif),
        "email_subjects": sorted(subject),
        "locale_date_sites": sorted(locale_date),
        "locale_number_sites": sorted(locale_num),
    }


def _serialize(data: dict) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


if os.environ.get("REGEN_SERVER_STRINGS"):  # opt-in baseline regeneration
    FIXTURE.write_text(_serialize(_scan()), encoding="utf-8")


# --- tests -----------------------------------------------------------------
REGEN = (
    "Server-string surface drift. If intended, regenerate and review the diff:\n"
    "    REGEN_SERVER_STRINGS=1 python -m pytest \\\n"
    "        tests/unit/contract/test_server_strings.py -q\n"
    "(it scans the working tree: commit only your own hunks of the JSON diff)"
)


@pytest.fixture(scope="module")
def registry() -> dict:
    assert FIXTURE.exists(), f"missing {FIXTURE}; regenerate with REGEN_SERVER_STRINGS=1"
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def scanned() -> dict:
    return _scan()


def test_registry_has_every_category(registry):
    assert set(registry) == set(CATEGORIES), (
        f"registry categories drifted: {sorted(set(CATEGORIES) ^ set(registry))}"
    )


@pytest.mark.parametrize("category", CATEGORIES)
def test_surface_matches_registry(category, registry, scanned):
    frozen = set(registry.get(category, []))
    live = set(scanned[category])
    added = sorted(live - frozen)
    removed = sorted(frozen - live)
    assert live == frozen, (
        f"[{category}] added={added!r} removed={removed!r}\n{REGEN}"
    )


def test_no_new_locale_formatted_number_in_server_strings(registry, scanned):
    """N2: a user-facing string that bakes in ``{:,}`` renders 1,000 / 1.000 /
    1 000 depending on locale — the server must not decide that.

    The CURRENT offenders are pinned by ``<rel>:<qualname>:{:<spec>}`` (no line
    number: an edit above one leaves it pinned) and called out as a finding, NOT
    fixed in this test. This assertion keeps the count from growing: a NEW ``{:,}``
    on the surface — a second one in the same function too (``#2``) — is a red
    diff. The ideal end-state is an empty ``locale_number_sites``."""
    assert scanned["locale_number_sites"] == registry.get("locale_number_sites", []), (
        "locale-formatted-number surface drifted (pinned offenders are a known "
        f"concern):\n{REGEN}"
    )


def test_locale_date_sites_are_frozen(registry, scanned):
    """N3: ``strftime('%B'/'%b'/'%A'/'%a'/'%p')`` renders localized month/day/AM-PM
    names — locale-unsafe. Existing sites are pinned by ``<rel>:<qualname>:<fmt>``
    (no line number, so unrelated edits above one keep it pinned); a NEW one — a
    second in the same function too (``#2``) — is a red diff so it can't slip in
    unnoticed."""
    assert scanned["locale_date_sites"] == registry.get("locale_date_sites", []), REGEN


def test_registry_is_sorted_and_stably_formatted(registry):
    raw = FIXTURE.read_text(encoding="utf-8")
    assert raw == _serialize(registry), (
        f"server_strings.json is not stably formatted. {REGEN}"
    )
