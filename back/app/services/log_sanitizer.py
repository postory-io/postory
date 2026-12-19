"""Redaction of database-error payloads before they leave the process.

Why this exists (security): SQLAlchemy renders
``[SQL: ...] [parameters: {...}]`` into ``str(exc)`` for every DBAPI error, and
the driver underneath adds its own ``DETAIL:  Key (email)=(a@b.com) already
exists.`` line. Both carry *literal row values* — user emails, post bodies,
chat prompts, password-reset tokens.

``AnalyticsErrorHandler`` ships the log message **and** the whole
``__cause__``/``__context__`` chain of the exception to product analytics (US), so
an unhandled ``IntegrityError`` on an INSERT exfiltrates the offending row to a
third-party analytics store. Turning error reporting off is not an option —
Product analytics is the only error channel this project has — so we redact instead.

What survives: the exception class, the driver error text, the constraint name
and the statement shape (``[SQL: INSERT INTO users (email, name) VALUES
(%(email)s, %(name)s)]``). What goes: the bound parameter values, the driver's
value-bearing ``DETAIL`` line, and any bare email address (the
email senders' failure paths and ``SMTPRecipientsRefused`` carry the recipient
in plain prose, outside every DB-shaped pattern).

Nothing here touches ``exc_info`` rendering to stderr/``docker logs``, so local
debugging of a constraint violation still shows the real parameters. In production
that channel holds no bound values either: the engine there is built with
``hide_parameters=True`` (``app/database.py``), so SQLAlchemy
renders no ``[parameters: …]`` into any exception at all.
"""

from __future__ import annotations

import re

# `[parameters: {'email': 'victim@example.com', ...}]` — SQLAlchemy joins the
# `[SQL: ...]` / `[parameters: ...]` details with "\n" and the params repr never
# contains a raw newline (repr escapes them), so line-bounded is exact.
_PARAMETERS_RE = re.compile(r"\[parameters:[^\n]*", re.IGNORECASE)

# psycopg2/libpq secondary line: "DETAIL:  Key (email)=(a@b.com) already exists."
# and "DETAIL:  Failing row contains (1, a@b.com, ...)." Both are pure values.
_DETAIL_RE = re.compile(r"^\s*DETAIL:[^\n]*", re.IGNORECASE | re.MULTILINE)

# asyncpg surfaces the same text through `.detail` (no "DETAIL:" prefix), and
# Product analytics reads `.detail` in preference to str(exc) — so match the shape too.
_KEY_VALUE_RE = re.compile(r"Key \([^)]*\)=\([^)]*\)")

# A bare recipient address, anywhere. The three patterns above are
# DB-shaped; an SMTP failure carries the address in plain prose instead —
# `SMTPRecipientsRefused` renders as
# "[SMTPRecipientRefused(550, '5.1.1 User unknown', 'victim@example.com')]" and
# reaches product analytics through `capture_exception` no matter what the log message
# says.
#
# Two shapes keep this linear, and this runs on EVERY error the app logs:
# the domain is segmented (no "." inside the label class), and the lookbehind
# stops the local part from being retried at every offset of a long run that
# has no "@" after it — a 100 KB payload in an error message (an LLM response,
# a scraped body) cost ~17s of inline CPU without it, 3ms with it. The
# lookbehind cannot hide an address: `+` would have absorbed the preceding
# character anyway, so any match it rejects starts one character earlier.
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)

# A capability token in a URL path: the public preview
# ``/p/<token>``, the client review ``/r/<token>`` and the public chat ``/share/<token>``,
# and their API reads ``/api/public/share/<token>``,
# ``/api/public/review/<token>`` and ``/api/public/chat/<token>``. The token is
# the whole access (``secrets.token_urlsafe(24)``: 32 URL-safe characters, and a
# lookup takes up to 64), so it never reaches a log line or Analytics. The whole
# token-alphabet segment goes, whatever its length (an exact {32}
# logged a 33-char guess whole): any length under ``/api/public/…``, 22+ under
# ``/p/``, ``/r/`` and ``/share/`` so a subreddit (``/r/<name>``, at most 21) is left alone.
# nginx.conf's ``$postory_log_request``/``$postory_log_referer`` maps match alike.
_CAPABILITY_PATH_RE = re.compile(
    r"(/(?:p|r|share)/(?=[A-Za-z0-9_-]{22})|/api/public/(?:share|review|chat)/)[A-Za-z0-9_-]+"
)
_REDACTED_TOKEN = r"\1[token]"

_REDACTED_PARAMETERS = "[parameters: redacted]"
_REDACTED_DETAIL = "DETAIL: redacted"
_REDACTED_KEY = "Key (redacted)=(redacted)"
# No "@" in the replacement, so a second pass is a no-op.
_REDACTED_EMAIL = "[email redacted]"

# Chain/length caps: a redacted stand-in is only ever read by a human in the
# Product analytics UI, and an unbounded chain walk on a corrupted exception graph is a
# worse failure than a truncated report.
_MAX_CHAIN = 12
_MAX_MESSAGE_CHARS = 2000


class RedactedError(Exception):
    """Base class of the stand-in exceptions handed to Analytics.

    Never raised — only constructed, so that ``str()`` on it yields a message
    with the bound values already removed.
    """


_CLONE_TYPES: dict[tuple[str, str], type] = {}


def sanitize_error_text(text: str) -> str:
    """Strip bound row values out of a rendered exception/log message.

    Idempotent: running it twice yields the same string, so callers can
    sanitize defensively at several layers.
    """
    if not text:
        return text
    out = _PARAMETERS_RE.sub(_REDACTED_PARAMETERS, text)
    out = _DETAIL_RE.sub(_REDACTED_DETAIL, out)
    out = _KEY_VALUE_RE.sub(_REDACTED_KEY, out)
    out = _EMAIL_RE.sub(_REDACTED_EMAIL, out)
    out = redact_capability_paths(out)
    return out


def redact_capability_paths(text: str) -> str:
    """``/p/<token>``, ``/r/<token>`` and their ``/api/public/…`` reads with
    the token replaced by ``[token]``. Idempotent."""
    if not text or "/" not in text:
        return text
    return _CAPABILITY_PATH_RE.sub(_REDACTED_TOKEN, text)


#: Paths whose access-log line is not written at all: a copy's weekly ping
#: (``api/routes/copy_ping.py``) promises its sender's address is kept nowhere,
#: and the line starts with it. nginx.conf's ``location = /api/copy/ping`` alike.
UNLOGGED_PATHS = frozenset({"/api/copy/ping"})


def _unlogged(args: tuple) -> bool:
    return any(isinstance(a, str) and a.split("?", 1)[0] in UNLOGGED_PATHS for a in args)


class CapabilityPathFilter:
    """A ``logging`` filter for the access log (``uvicorn.access``): its
    request line is ``record.args``, so the token is taken out of every
    string argument before the line is formatted. Drops only the line of an
    ``UNLOGGED_PATHS`` request."""

    def filter(self, record) -> bool:
        args = record.args
        if isinstance(args, tuple) and args:
            if _unlogged(args):
                return False
            record.args = tuple(redact_capability_paths(a) if isinstance(a, str) else a for a in args)
        elif isinstance(record.msg, str):
            record.msg = redact_capability_paths(record.msg)
        return True


def carries_bound_values(text: str) -> bool:
    """True when ``text`` contains something ``sanitize_error_text`` would drop."""
    return sanitize_error_text(text) != text


def _rendered(exc: BaseException) -> str:
    """Reproduce the string product analytics derives for an exception.

    Mirrors ``analytics.exception_utils.get_error_message``: ``.message``, then
    ``.detail``, then ``str()``. Matching the precedence matters — asyncpg's
    errors put the value-bearing text on ``.detail`` and leave ``str()`` clean.
    """
    message = getattr(exc, "message", "") or getattr(exc, "detail", "") or exc
    try:
        return str(message)
    except Exception:  # pragma: no cover - a __str__ that raises
        return exc.__class__.__name__


def _redacted_type(original: type) -> type:
    """A ``RedactedError`` subclass that impersonates ``original``'s identity.

    Product analytics groups issues by exception module + type name, so a redacted report
    has to keep ``sqlalchemy.exc.IntegrityError`` rather than collapsing every
    DB error into one bucket.
    """
    key = (getattr(original, "__module__", "builtins"), original.__qualname__)
    cached = _CLONE_TYPES.get(key)
    if cached is None:
        cached = type(original.__name__, (RedactedError,), {})
        cached.__module__ = key[0]
        cached.__qualname__ = original.__qualname__
        _CLONE_TYPES[key] = cached
    return cached


def sanitize_exception(exc: BaseException) -> BaseException:
    """Return ``exc`` unchanged, or a redacted stand-in of its whole chain.

    The stand-in keeps each link's type name, module and traceback, so the
    Product analytics issue looks and groups exactly like the real one — only the values
    are gone. The original exception object is never mutated: it is still
    propagating (Celery re-raises, FastAPI formats it for stderr) and must not
    change under its other readers.
    """
    chain: list[BaseException] = []
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen and len(chain) < _MAX_CHAIN:
        seen.add(id(cur))
        chain.append(cur)
        cur = cur.__cause__ if cur.__suppress_context__ else cur.__context__

    rendered = [_rendered(link) for link in chain]
    cleaned = [sanitize_error_text(text) for text in rendered]
    if cleaned == rendered:
        # Nothing value-bearing anywhere in the chain — the common case; hand
        # Product analytics the real exception so behaviour is bit-identical to before.
        return exc

    inner: BaseException | None = None
    for original, text in zip(reversed(chain), reversed(cleaned)):
        clone = _redacted_type(type(original))(text[:_MAX_MESSAGE_CHARS])
        clone.__traceback__ = original.__traceback__
        if inner is not None:
            if original.__cause__ is not None:
                clone.__cause__ = inner  # also sets __suppress_context__
            else:
                clone.__context__ = inner
        inner = clone
    return inner if inner is not None else exc
