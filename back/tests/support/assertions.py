"""Shared assertion helpers — plain callables, **not** fixtures.

    from tests.support.assertions import assert_json_subset, assert_status

Rules this module follows:

* **Every failure prints the evidence.** A bare ``assert 403 == 200`` is the single
  most time-wasting failure in this suite, so :func:`assert_status` always dumps the
  body and request line, and :func:`assert_json_subset` names the exact path that broke.
* **No ``app.*`` imports** — importable from a unit test that must never drag in the
  application package (and its settings/engine import-time side effects).
* **No sleeps, no network, no commits.**
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, Protocol

from sqlalchemy import event, inspect as sa_inspect
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

__all__ = [
    "ABSENT",
    "ANY",
    "QueryCounter",
    "assert_error_code",
    "assert_json_subset",
    "assert_no_extra_queries",
    "assert_row_unchanged",
    "assert_status",
    "count_queries",
    "error_codes",
]

# A 500's HTML page or a 200-item list drowns the real message; truncate, never omit.
_MAX_BODY_CHARS = 4000
_MAX_VALUE_CHARS = 240
_MAX_LISTED_STATEMENTS = 25


class _Sentinel:
    """Named marker object with a readable repr in assertion messages."""

    __slots__ = ("_name",)

    def __init__(self, name: str) -> None:
        self._name = name

    def __repr__(self) -> str:
        return self._name


#: Expected value marker: the key must be present, its value is irrelevant.
ANY = _Sentinel("<ANY>")
#: Expected value marker: the key must **not** be present.
ABSENT = _Sentinel("<ABSENT>")
_MISSING = _Sentinel("<missing>")


class HttpResponse(Protocol):
    """Structural type for anything response-shaped (httpx / TestClient / Starlette)."""

    status_code: int

    def json(self) -> Any: ...


# --------------------------------------------------------------------------- #
# Response introspection
# --------------------------------------------------------------------------- #
def _raw_text(response: Any) -> str:
    """Best-effort body text for httpx responses *and* bare Starlette responses."""
    text = getattr(response, "text", None)
    if isinstance(text, str):
        return text
    body = getattr(response, "body", None)
    if isinstance(body, (bytes, bytearray)):
        return body.decode("utf-8", "replace")
    return "" if body is None else str(body)


def _body_for_message(response: Any) -> str:
    text = _raw_text(response).strip()
    if not text:
        return "<empty body>"
    if len(text) > _MAX_BODY_CHARS:
        text = text[:_MAX_BODY_CHARS] + f"… (+{len(text) - _MAX_BODY_CHARS} chars)"
    return text


def _response_json(response: Any) -> Any:
    """Parsed body, or ``None`` when the body is not JSON."""
    loader = getattr(response, "json", None)
    if callable(loader):
        try:
            return loader()
        except Exception:  # noqa: BLE001 — non-JSON body is an expected case
            pass
    try:
        return json.loads(_raw_text(response))
    except Exception:  # noqa: BLE001
        return None


def _request_line(response: Any) -> str:
    """``POST http://testserver/api/posts`` when the response carries its request."""
    try:
        request = getattr(response, "request", None)
    except Exception:  # noqa: BLE001 — httpx raises when the request was never set
        return ""
    if request is None:
        return ""
    method = getattr(request, "method", None)
    url = getattr(request, "url", None)
    if not method or url is None:
        return ""
    return f"{method} {url}"


def _short(value: Any, limit: int = _MAX_VALUE_CHARS) -> str:
    try:
        text = json.dumps(value, default=str, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        text = repr(value)
    return text if len(text) <= limit else text[:limit] + "…"


# --------------------------------------------------------------------------- #
# assert_status
# --------------------------------------------------------------------------- #
def assert_status(response: HttpResponse, expected: int) -> None:
    """Assert the HTTP status, printing the body when it does not match.

    The body is what tells you *why* the 403/422 happened, so it is never omitted.
    """
    __tracebackhide__ = True
    actual = getattr(response, "status_code", None)
    if actual == expected:
        return

    where = _request_line(response)
    lines = [f"expected HTTP {expected}, got {actual}" + (f" from {where}" if where else "")]
    detail = None
    body = _response_json(response)
    if isinstance(body, Mapping):
        detail = body.get("detail")
    if detail is not None:
        lines.append(f"detail: {_short(detail)}")
    lines.append(f"body: {_body_for_message(response)}")
    raise AssertionError("\n".join(lines))


# --------------------------------------------------------------------------- #
# assert_json_subset
# --------------------------------------------------------------------------- #
def assert_json_subset(actual: Any, expected: Any) -> None:
    """Assert every key/value in ``expected`` appears in ``actual``, recursively.

    Extra keys in ``actual`` are ignored — that is the point: response schemas grow,
    and a test should pin only the fields it is about.

    * nested dicts recurse; lists must match in length and are compared element-wise;
    * ``True``/``1`` and ``False``/``0`` are **not** interchangeable (JSON bool vs int);
    * use :data:`ANY` for "present, don't care" and :data:`ABSENT` for "must not exist";
    * every mismatch is reported, each with its full path (``$.detail.quota.limit``).
    """
    __tracebackhide__ = True
    problems: list[str] = []
    _compare(actual, expected, "$", problems)
    if not problems:
        return
    raise AssertionError(
        "JSON subset mismatch:\n  - "
        + "\n  - ".join(problems)
        + f"\nactual: {_short(actual, _MAX_BODY_CHARS)}"
    )


def _is_seq(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray))


def _compare(actual: Any, expected: Any, path: str, problems: list[str]) -> None:
    if expected is ABSENT:
        if actual is not _MISSING:
            problems.append(f"{path}: expected to be absent, found {_short(actual)}")
        return
    if actual is _MISSING:
        problems.append(f"{path}: missing (expected {_short(expected)})")
        return
    if expected is ANY:
        return

    if isinstance(expected, Mapping):
        if not isinstance(actual, Mapping):
            problems.append(
                f"{path}: expected an object, got {type(actual).__name__} {_short(actual)}"
            )
            return
        for key, exp in expected.items():
            child = actual[key] if key in actual else _MISSING
            _compare(child, exp, f"{path}.{key}", problems)
        return

    if _is_seq(expected):
        if not _is_seq(actual):
            problems.append(
                f"{path}: expected a list, got {type(actual).__name__} {_short(actual)}"
            )
            return
        if len(actual) != len(expected):
            problems.append(f"{path}: expected {len(expected)} items, got {len(actual)}")
        for index in range(min(len(actual), len(expected))):
            _compare(actual[index], expected[index], f"{path}[{index}]", problems)
        return

    # Scalars. Guard the bool/int conflation JSON makes easy to miss.
    if isinstance(expected, bool) != isinstance(actual, bool) or actual != expected:
        problems.append(f"{path}: expected {expected!r}, got {actual!r}")


# --------------------------------------------------------------------------- #
# assert_error_code
# --------------------------------------------------------------------------- #
def error_codes(response: HttpResponse) -> list[str]:
    """Machine-readable error codes found in the body, most specific first.

    The API has four error envelopes, all in active use:

    * ``{"detail": {"code": …}}`` — ``LimitExceeded`` (429) / ``FeatureLocked`` (403) via
      the global handlers, plus route-raised ``HTTPException(detail={"code": …})``
      (``x_reauth_required``, ``token_expired``, ``already_subscribed``, …);
    * ``{"detail": {"type": "banned"|"suspended"}}`` — the account-status gate in deps;
    * ``{"error": "quota_exhausted"}`` — public guard rejections, rendered into the
      normal response model;
    * ``{"detail": "some sentence"}`` — plain text, which carries *no* code and is never
      reported here (it shows up in the failure message instead).
    """
    body = _response_json(response)
    found: list[str] = []

    def _add(value: Any) -> None:
        if isinstance(value, str) and value and value not in found:
            found.append(value)

    if isinstance(body, Mapping):
        detail = body.get("detail")
        if isinstance(detail, Mapping):
            for key in ("code", "error_code", "type"):
                _add(detail.get(key))
        error = body.get("error")
        if isinstance(error, Mapping):
            for key in ("code", "error_code", "type"):
                _add(error.get(key))
        else:
            _add(error)
        for key in ("code", "error_code"):
            _add(body.get(key))
    return found


def assert_error_code(response: HttpResponse, code: str) -> None:
    """Assert the response carries the machine-readable error ``code``.

    Accepts any of the envelopes documented on :func:`error_codes`, so a test does not
    have to know whether the code came from a global exception handler or a route.
    """
    __tracebackhide__ = True
    found = error_codes(response)
    if code in found:
        return

    where = _request_line(response)
    status = getattr(response, "status_code", None)
    lines = [
        f"expected error code {code!r}, "
        + (f"found {found!r}" if found else "found no error code")
        + f" (HTTP {status})"
        + (f" from {where}" if where else "")
    ]
    lines.append(f"body: {_body_for_message(response)}")
    raise AssertionError("\n".join(lines))


# --------------------------------------------------------------------------- #
# assert_row_unchanged
# --------------------------------------------------------------------------- #
def _field_names(fields: Sequence[str] | str) -> tuple[str, ...]:
    # `fields="status"` would otherwise silently iterate characters.
    if isinstance(fields, str):
        return (fields,)
    names = tuple(fields)
    if not names:
        raise ValueError("assert_row_unchanged() needs at least one field name")
    return names


def _identity(obj: Any) -> tuple[Any, ...] | None:
    """Primary-key tuple of a persistent instance, ``None`` when it has never been flushed."""
    try:
        return sa_inspect(obj).identity
    except Exception:  # noqa: BLE001 — not a mapped instance
        return None


def _row_label(obj: Any) -> str:
    identity = _identity(obj)
    pk = ",".join(str(part) for part in identity) if identity else "unflushed"
    return f"{type(obj).__name__}({pk})"


def _pending_fields(obj: Any, names: Sequence[str]) -> set[str]:
    """Fields with un-flushed in-session modifications (never emits a load)."""
    try:
        state = sa_inspect(obj)
        attrs = state.attrs
    except Exception:  # noqa: BLE001 — not a mapped instance
        return set()
    pending: set[str] = set()
    for name in names:
        try:
            if attrs[name].history.has_changes():
                pending.add(name)
        except Exception:  # noqa: BLE001 — not a mapped attribute
            continue
    return pending


def _read(obj: Any, names: Sequence[str], label: str) -> dict[str, Any]:
    __tracebackhide__ = True
    try:
        return {name: getattr(obj, name) for name in names}
    except ObjectDeletedError as exc:
        raise AssertionError(f"{label}: the row was DELETED — expected it untouched") from exc


@contextmanager
def assert_row_unchanged(
    db: Session, obj: Any, *, fields: Sequence[str] | str
) -> Iterator[dict[str, Any]]:
    """Assert a row survives the block untouched — the peer-tenant workhorse.

        with assert_row_unchanged(db, victim_post, fields=("content", "status")):
            assert_status(client.put(f"/api/posts/{victim_post.id}", json=…), 404)

    A 404/403 alone does not prove isolation: the handler may have written *before*
    rejecting. This checks both halves — pending in-session changes (the app shares the
    test's session under the savepoint fixture) **and** the row as the database actually
    holds it, re-read with ``populate_existing`` so a write from another session, a bulk
    ``UPDATE`` or raw SQL cannot hide behind the identity map. A deleted row fails
    loudly instead of silently passing. Yields the "before" snapshot.
    """
    __tracebackhide__ = True
    names = _field_names(fields)
    label = _row_label(obj)
    identity = _identity(obj)
    before = _read(obj, names, label)

    yield dict(before)

    diffs: list[str] = []
    changed: set[str] = set()
    pending = _pending_fields(obj, names)
    for name, value in _read(obj, names, label).items():
        if value != before[name]:
            changed.add(name)
            where = "pending in session" if name in pending else "in the database"
            diffs.append(f"{name}: {_short(before[name])} -> {_short(value)} ({where})")

    # Re-read from the database. no_autoflush so this check never pushes the block's
    # own pending writes out; they are already accounted for above.
    if identity is not None:
        try:
            with db.no_autoflush:
                fresh = db.get(type(obj), identity, populate_existing=True)
        except InvalidRequestError:
            fresh = obj  # unusual session state — the in-memory verdict is all we have
        if fresh is None:
            raise AssertionError(f"{label}: the row was DELETED — expected it untouched")
        for name, value in _read(fresh, names, label).items():
            if value != before[name] and name not in changed:
                changed.add(name)
                diffs.append(
                    f"{name}: {_short(before[name])} -> {_short(value)} (in the database)"
                )

    if diffs:
        raise AssertionError(
            f"{label}: expected these fields to be unchanged, but the block modified:\n  - "
            + "\n  - ".join(diffs)
        )


# --------------------------------------------------------------------------- #
# Query counting (N+1 guards)
# --------------------------------------------------------------------------- #
_BOOKKEEPING_PREFIXES = ("SAVEPOINT", "RELEASE", "ROLLBACK", "BEGIN", "COMMIT")


class QueryCounter:
    """Statements recorded by :func:`count_queries`.

    ``len(counter)`` and :attr:`statements` exclude transaction bookkeeping
    (``SAVEPOINT``/``RELEASE``/…) that the savepoint-per-test fixture emits constantly
    and no test is ever about; :attr:`all_statements` keeps everything.
    """

    def __init__(self) -> None:
        self.all_statements: list[str] = []

    def _record(self, statement: str) -> None:
        self.all_statements.append(" ".join(statement.split()))

    @property
    def statements(self) -> list[str]:
        return [s for s in self.all_statements if not s.upper().startswith(_BOOKKEEPING_PREFIXES)]

    @property
    def count(self) -> int:
        return len(self.statements)

    def matching(self, fragment: str) -> list[str]:
        """Statements containing ``fragment`` (case-insensitive) — e.g. ``"UPDATE posts"``."""
        needle = fragment.lower()
        return [s for s in self.statements if needle in s.lower()]

    def __len__(self) -> int:
        return self.count

    def __repr__(self) -> str:
        return f"<QueryCounter {self.count} statements>"

    def report(self) -> str:
        shown = self.statements[:_MAX_LISTED_STATEMENTS]
        extra = self.count - len(shown)
        body = "\n  - ".join(s[:200] for s in shown)
        return body + (f"\n  … +{extra} more" if extra > 0 else "")


@contextmanager
def count_queries(db: Session) -> Iterator[QueryCounter]:
    """Record every SQL statement executed on ``db``'s bind inside the block.

        with count_queries(db) as queries:
            client.get("/api/posts")
        assert queries.count <= 4, queries.report()
        assert not queries.matching("UPDATE posts")   # no self-heal write

    Listens on the connection the test transaction owns, so sessions the application
    opens for itself are counted too.
    """
    counter = QueryCounter()
    bind = db.get_bind()

    def _before_cursor_execute(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        counter._record(statement)

    event.listen(bind, "before_cursor_execute", _before_cursor_execute)
    try:
        yield counter
    finally:
        event.remove(bind, "before_cursor_execute", _before_cursor_execute)


@contextmanager
def assert_no_extra_queries(db: Session, *, max_queries: int) -> Iterator[QueryCounter]:
    """Fail if the block issues more than ``max_queries`` statements (N+1 guard).

    The failure lists the statements, so the extra query is identifiable without
    re-running under ``echo=True``.
    """
    __tracebackhide__ = True
    with count_queries(db) as counter:
        yield counter
    if counter.count > max_queries:
        raise AssertionError(
            f"expected at most {max_queries} queries, got {counter.count}:\n  - {counter.report()}"
        )
