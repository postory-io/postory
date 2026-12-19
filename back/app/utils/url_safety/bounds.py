"""What a guarded fetch may SPEND — the time bounds and the byte bounds.

Split out of ``fetchers`` (seam: **the bounds · the walk**), when
bounding the response-head phase pushed that module past the 500-line cap. The
package header (``url_safety/__init__.py``) carries the package's own seam.
Nothing here is an entry point and nothing here is patched by name in the test
suite; ``_check_deadline`` and ``_remaining`` are imported from the core so the
clock stays the one a test replaces there.

--- Time: the head is not the body, and needed its own answer ---

``client.stream("GET", url)`` does not return when the request is sent: it
returns when the server has finished sending its RESPONSE HEAD. So every check
written after that line — including the ``_check_deadline`` that used to be the
only one — runs at a moment the server chooses. httpcore reads the head in a
loop whose only cumulative ceiling is 100 KB of incomplete head, a byte budget
rather than a time one, and the ``read`` timeout re-arms on every pass; a server
sending one byte every 9 s under ``read=10`` held a walk open essentially
forever, and on the sync path that is a threadpool worker nothing upstream can
reclaim (``anyio.to_thread.run_sync(abandon_on_cancel=False)``).

Three bounds, applied together, put every phase on one clock:

* :func:`hop_timeout` — before each hop, every ``httpx.Timeout`` field becomes
  ``min(configured, remaining)``, so no single operation can end after the
  deadline. The strongest bound available to a caller whose client is not ours.
* ``transports._BoundedStream`` — inside the pinned transports, the same clamp
  per SOCKET operation, which is what makes N head reads cost the budget once
  instead of N times. The only bound that works on the sync path.
* :func:`fail_after` — each async hop runs inside an anyio cancel scope, so an
  unpinned async client (a proxied fetch) is bounded whatever its transport does.

--- Bytes: three ceilings, answering different attacks ---

* ``reject_encoded`` (:func:`reject_content_encoding`) refuses HTTP compression
  before any decoding when set.
* ``max_bytes`` on the DECODED stream — retained memory. A validated-public host
  that answers with gigabytes, or lies in its ``Content-Length``
  (:func:`reject_declared_size` is the cheap half of that).
* :class:`_RawBound` on the RAW stream — time, and the thread. A body that never
  finishes decoding produces no decoded chunk at all, so the decoded loop never
  runs and neither does the deadline inside it.
"""

import contextlib

import anyio
import httpx

from app.utils.url_safety import (
    ResponseTooLargeError,
    UnsupportedContentEncodingError,
    _check_deadline,
    _remaining,
)

# How far the RAW (still-encoded) stream may run past the decoded ceiling
# before we call it a lie. Compression can only enlarge incompressible input by
# framing overhead — gzip costs 18 bytes plus ~0.03% — so anything beyond this
# is a server sending bytes that are not the body it claims to be sending.
_RAW_HEADROOM_BYTES = 64 * 1024


def _clamp(configured: float | None, remaining: float) -> float:
    """One httpx timeout field, never longer than the budget that is left."""
    return remaining if configured is None else min(configured, remaining)


def hop_timeout(client, deadline: float | None, url: str):
    """This hop's ``httpx.Timeout``, every field capped by the remaining budget.

    ``connect``, ``read``, ``write`` and ``pool`` each bound ONE operation, so
    capping them does not by itself bound a phase made of many operations (the
    head loop is exactly that — see the module docstring). What it does
    guarantee is that no single operation can end after the deadline, which is
    the difference between "overshoots by one full ``read``" and "overshoots by
    nothing" on the last read of a walk, and is the strongest bound available
    to a caller whose client is not one of ours.
    """
    remaining = _remaining(deadline)
    if remaining is None:
        return httpx.USE_CLIENT_DEFAULT
    if remaining <= 0:
        raise httpx.ReadTimeout(f"Total fetch deadline exceeded: {url}")
    base = client.timeout
    return httpx.Timeout(
        connect=_clamp(base.connect, remaining),
        read=_clamp(base.read, remaining),
        write=_clamp(base.write, remaining),
        pool=_clamp(base.pool, remaining),
    )


def fail_after(deadline: float | None):
    """An anyio cancel scope for what is left of the budget, or nothing.

    The async path's whole-hop bound: connect, head and body all sit inside it,
    so it holds however the server paces any of them and whatever transport the
    caller handed us. Has no sync twin — a blocking read cannot be cancelled
    from outside its own thread, which is why ``transports._BoundedStream``
    exists.
    """
    remaining = _remaining(deadline)
    if remaining is None:
        return contextlib.nullcontext()
    return anyio.fail_after(max(remaining, 0.0))


def budget_source(deadline: float | None):
    """What :func:`bind_deadline` publishes to the transports for this walk."""
    if deadline is None:
        return None
    return lambda: _remaining(deadline)


class _RawBound:
    """The deadline and a byte ceiling, charged on the UNDECODED stream.

    The decoded loop below cannot carry either check on its own.
    ``httpx.Response.iter_bytes`` yields only when the content decoder produced
    output, so a server that declares ``Content-Encoding: gzip`` (httpx asks
    for it on every request) and dribbles raw bytes which never complete a
    member yields nothing at all: the loop body — and with it
    ``_check_deadline`` and the ``max_bytes`` test — never runs, while every
    individual socket read stays inside ``read`` and keeps resetting it. On the
    sync path that is a worker thread pinned for as long as the server cares to
    hold it, since ``anyio.to_thread.run_sync(abandon_on_cancel=False)`` leaves
    nothing upstream able to reclaim it.

    So the bound sits where one turn of the loop is one socket read, whatever
    the decoder does with it. The decoded ``max_bytes`` check stays exactly
    where it was: this is an addition, and a body that arrives normally never
    reaches this ceiling.
    """

    def __init__(
        self,
        inner,
        *,
        deadline: float | None,
        url: str,
        max_bytes: int,
        truncate: bool,
    ) -> None:
        self._inner = inner
        self._deadline = deadline
        self._url = url
        self._max_bytes = max_bytes
        self._max_raw = max_bytes + _RAW_HEADROOM_BYTES
        self._truncate = truncate
        self._raw_total = 0

    def _admit(self, raw: bytes) -> bool:
        """Charge one raw read. ``False`` means stop reading (truncate only)."""
        _check_deadline(self._deadline, self._url)
        self._raw_total += len(raw)
        if self._raw_total <= self._max_raw:
            return True
        if self._truncate:
            # The answer truncate already gives the decoded cap: stop here and
            # keep what we have, rather than fail a preview that was working.
            return False
        # Reported against the caller's own ceiling and not the raw headroom:
        # ``max_bytes`` is the number the caller set and the number every
        # refusal message quotes.
        raise ResponseTooLargeError(self._url, self._max_bytes)


class _BoundedRawStream(_RawBound, httpx.SyncByteStream):
    """:class:`_RawBound` over a synchronous response stream."""

    def __iter__(self):
        for raw in self._inner:
            if not self._admit(raw):
                return
            yield raw

    def close(self) -> None:
        self._inner.close()


class _BoundedRawStreamAsync(_RawBound, httpx.AsyncByteStream):
    """:class:`_RawBound` over an asynchronous response stream."""

    async def __aiter__(self):
        async for raw in self._inner:
            if not self._admit(raw):
                return
            yield raw

    async def aclose(self) -> None:
        await self._inner.aclose()


def bind_raw_stream(response, url, max_bytes, truncate, deadline, *, is_async):
    """Wrap ``response.stream`` so the raw side carries the deadline and cap."""
    guard = _BoundedRawStreamAsync if is_async else _BoundedRawStream
    response.stream = guard(
        response.stream,
        deadline=deadline,
        url=url,
        max_bytes=max_bytes,
        truncate=truncate,
    )


def reject_content_encoding(response: httpx.Response) -> None:
    """Reject encoded bodies from headers before HTTPX creates a decoder.

    A decoded byte cap runs after decompression has already allocated output.
    Unknown, combined and malformed encodings fail closed as well as gzip/br.
    This applies to every status, including redirect and error bodies.
    """
    encoding = response.headers.get("content-encoding")
    if encoding is not None and encoding.strip().lower() != "identity":
        raise UnsupportedContentEncodingError("Encoded response body is not supported")


def reject_declared_size(response: httpx.Response, url: str, max_bytes: int) -> None:
    """Refuse before reading a byte when the server declares an oversized body.

    A truthful ``Content-Length`` is the cheap half of the cap; the streaming
    check below is the half that survives a lying or chunked server.
    """
    raw = response.headers.get("content-length")
    if raw is None:
        return
    try:
        declared = int(raw)
    except (TypeError, ValueError):
        return
    if declared > max_bytes:
        raise ResponseTooLargeError(url, max_bytes)

