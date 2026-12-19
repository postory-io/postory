"""The pinned transports of ``url_safety`` — one of its three named seams.

One of the package's parts; the package header
(``url_safety/__init__.py``) carries the seam and why the address core stayed
in ``__init__``. Import these from ``app.utils.url_safety``, which re-exports
them — ``url_safety.pinned_transport_sync`` is still the name ``safe_get_sync``
reads and still the name a test replaces.

Nothing here reads a patched global: both classes take the pin as an argument,
which is what makes this half safe to move at all. The one exception is the
deadline, which belongs to a *fetch* and not to a transport, so it arrives
through a ContextVar :func:`bind_deadline` sets around the walk.

--- Why the deadline reaches down to the socket ---

``httpx``'s ``read`` timeout bounds ONE socket read and re-arms on the next, and
httpcore's header loop (``_receive_response_headers``) calls ``_receive_event``
once per read — so a server that dribbles its RESPONSE HEAD one byte every
``read - epsilon`` seconds is bounded only by httpcore's 100 KB incomplete-head
byte budget, which is not a time budget at all. A total deadline consulted
between phases cannot see inside that loop; nothing above the socket can.

So :class:`_BoundedStream` charges every read, write, TLS handshake and connect
against what is left of the fetch's budget. The clamp shrinks monotonically, so
N reads cost at most the whole budget once — head phase included. On the sync
path this is the *only* bound that works, because a blocking read on a worker
thread cannot be cancelled from outside (``anyio.to_thread.run_sync`` with
``abandon_on_cancel=False``); the async walk additionally runs each hop inside
``anyio.fail_after`` (``fetchers``), which needs no cooperation from the
transport at all.

A fetch whose client does NOT use one of these transports therefore keeps the
weaker guarantee: per-hop timeouts clamped to the remaining budget, so one
phase can overshoot by at most one clamped read. Every sync caller in the
codebase is pinned; the unpinned ones (a proxied client) are async.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Callable, Iterator

import httpcore
import httpx

if TYPE_CHECKING:  # pragma: no cover - import cycle at runtime, types only
    from app.utils.url_safety import DnsPin

#: How many seconds the fetch running in THIS context has left, or ``None``
#: when there is no fetch or it is unbounded. A callable rather than a deadline
#: instant so the clock stays the one ``url_safety`` reads — the test suite
#: replaces ``url_safety.time`` and both ends must agree.
_REMAINING: ContextVar[Callable[[], float | None] | None] = ContextVar(
    "url_safety_remaining", default=None
)


@contextmanager
def bind_deadline(remaining: Callable[[], float | None] | None) -> Iterator[None]:
    """Publish a fetch's remaining-budget callable to the transports below it.

    Set per task (async) and per call stack (sync), so a client shared between
    concurrent fetches still charges each socket operation against the budget
    of the fetch that is actually using it. A connection taken from the pool
    reads the value at call time, not at connect time.
    """
    token = _REMAINING.set(remaining)
    try:
        yield
    finally:
        _REMAINING.reset(token)


def _budget(timeout: float | None, exc: type[Exception], what: str) -> float | None:
    """One socket operation's timeout, capped by the fetch's remaining budget.

    Raises when the budget is already spent rather than passing ``0`` down: a
    zero timeout puts the socket in non-blocking mode and surfaces as a
    ``BlockingIOError`` httpx does not map to a timeout.
    """
    source = _REMAINING.get()
    remaining = None if source is None else source()
    if remaining is None:
        return timeout
    if remaining <= 0:
        raise exc(f"Total fetch deadline exceeded before {what}")
    return remaining if timeout is None else min(timeout, remaining)


class _BoundedStream(httpcore.NetworkStream):
    """Every operation on a sync socket charged against the fetch's deadline."""

    def __init__(self, inner: httpcore.NetworkStream) -> None:
        self._inner = inner

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._inner.read(
            max_bytes, _budget(timeout, httpcore.ReadTimeout, "a read")
        )

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._inner.write(buffer, _budget(timeout, httpcore.WriteTimeout, "a write"))

    def close(self) -> None:
        self._inner.close()

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        return _BoundedStream(
            self._inner.start_tls(
                ssl_context,
                server_hostname,
                _budget(timeout, httpcore.ConnectTimeout, "the TLS handshake"),
            )
        )

    def get_extra_info(self, info: str):
        return self._inner.get_extra_info(info)


class _BoundedStreamAsync(httpcore.AsyncNetworkStream):
    """Async twin of :class:`_BoundedStream`."""

    def __init__(self, inner: httpcore.AsyncNetworkStream) -> None:
        self._inner = inner

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return await self._inner.read(
            max_bytes, _budget(timeout, httpcore.ReadTimeout, "a read")
        )

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        await self._inner.write(
            buffer, _budget(timeout, httpcore.WriteTimeout, "a write")
        )

    async def aclose(self) -> None:
        await self._inner.aclose()

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        return _BoundedStreamAsync(
            await self._inner.start_tls(
                ssl_context,
                server_hostname,
                _budget(timeout, httpcore.ConnectTimeout, "the TLS handshake"),
            )
        )

    def get_extra_info(self, info: str):
        return self._inner.get_extra_info(info)


class _PinnedBackend(httpcore.AsyncNetworkBackend):
    """Network backend that connects to the pinned address instead of re-resolving.

    Only the TCP target is substituted. The request URL, the ``Host`` header and
    httpcore's ``server_hostname`` (hence TLS SNI and certificate verification)
    all still carry the original hostname, because httpcore takes them from the
    unmodified request/origin — see ``AsyncHTTPConnection._connect``.

    The stream it hands back is wrapped so the fetch's total deadline reaches
    every socket operation on it (module docstring).
    """

    def __init__(self, inner: httpcore.AsyncNetworkBackend, pin: DnsPin) -> None:
        self._inner = inner
        self._pin = pin

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        return _BoundedStreamAsync(
            await self._inner.connect_tcp(
                self._pin.address_for(host),
                port,
                timeout=_budget(timeout, httpcore.ConnectTimeout, "a connect"),
                local_address=local_address,
                socket_options=socket_options,
            )
        )

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        return _BoundedStreamAsync(
            await self._inner.connect_unix_socket(
                path,
                timeout=_budget(timeout, httpcore.ConnectTimeout, "a connect"),
                socket_options=socket_options,
            )
        )

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def pinned_transport(pin: DnsPin, **transport_kwargs) -> httpx.AsyncHTTPTransport:
    """An httpx transport that connects only to addresses *pin* has validated.

    Do NOT use for proxied clients: through a proxy the *proxy* resolves the
    hostname, so there is nothing for us to pin.

    Raises RuntimeError rather than degrading to an unpinned transport if httpx's
    internals move — losing the pin silently is the failure mode worth avoiding.
    """
    transport = httpx.AsyncHTTPTransport(**transport_kwargs)
    pool = getattr(transport, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        raise RuntimeError(
            "Cannot pin DNS: httpx.AsyncHTTPTransport no longer exposes "
            "_pool._network_backend (httpx/httpcore upgrade?)"
        )
    pool._network_backend = _PinnedBackend(pool._network_backend, pin)
    return transport


class _SyncPinnedBackend(httpcore.NetworkBackend):
    """Sync twin of :class:`_PinnedBackend` — same substitution, same guarantees.

    Needed because the share-card renderers are synchronous (Pillow) and run in
    FastAPI's threadpool, so they cannot await the async client.
    """

    def __init__(self, inner: httpcore.NetworkBackend, pin: DnsPin) -> None:
        self._inner = inner
        self._pin = pin

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        return _BoundedStream(
            self._inner.connect_tcp(
                self._pin.address_for(host),
                port,
                timeout=_budget(timeout, httpcore.ConnectTimeout, "a connect"),
                local_address=local_address,
                socket_options=socket_options,
            )
        )

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        return _BoundedStream(
            self._inner.connect_unix_socket(
                path,
                timeout=_budget(timeout, httpcore.ConnectTimeout, "a connect"),
                socket_options=socket_options,
            )
        )

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


def pinned_transport_sync(pin: DnsPin, **transport_kwargs) -> httpx.HTTPTransport:
    """:func:`pinned_transport` for a synchronous ``httpx.Client``."""
    transport = httpx.HTTPTransport(**transport_kwargs)
    pool = getattr(transport, "_pool", None)
    if pool is None or not hasattr(pool, "_network_backend"):
        raise RuntimeError(
            "Cannot pin DNS: httpx.HTTPTransport no longer exposes "
            "_pool._network_backend (httpx/httpcore upgrade?)"
        )
    pool._network_backend = _SyncPinnedBackend(pool._network_backend, pin)
    return transport
