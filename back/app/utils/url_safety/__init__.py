"""SSRF-safe URL validation and fetching.

Used by any code path that fetches a user-supplied URL. Blocks requests whose
hostname resolves to private/loopback/link-local/reserved ranges so the backend
cannot be coerced into reaching internal services (cloud metadata, intra-Docker
services, RFC1918, etc.).

Validating a *name* is only half the job: a 0-TTL record can answer public for the
check and private for the connection that follows (DNS rebinding). ``DnsPin`` +
``pinned_transport`` close that window — the hostname is resolved once, and the
address that passed validation is the address httpx connects to.

*Where* we connect is only half of the second job. A validated public host can
still answer with a multi-gigabyte body, or dribble bytes forever inside the
per-read timeout, and buffering that is a memory-exhaustion DoS with no SSRF
needed. So every fetch here streams and is bounded three ways over: an oversized
``Content-Length`` is rejected before a byte is read, the DECODED stream is
aborted the moment ``max_bytes`` is crossed, and the RAW stream carries the
total deadline plus its own ceiling — because a body that decodes to nothing
never reaches the decoded loop at all (``bounds._RawBound``).

*Time* is the third job, and the body is the easy half of it. A fetch has four
phases — DNS, connect, response HEAD, body — and until 2026-09-13 only the last
was on the clock: ``client.stream(...)`` returns once the server has finished
sending its head, so a head dribbled one byte every ``read - epsilon`` seconds
outlived any deadline consulted after it. ``DEFAULT_DEADLINE_S`` now applies to
every caller by default and reaches all four phases — per-hop ``httpx.Timeout``
values clamped to the remaining budget, every socket operation clamped again
inside the pinned transports (``transports._BoundedStream``), and each async hop
inside ``anyio.fail_after``. DNS is the one exception and says so (``_resolve``).

--- The shape of this package ---

Split on its seams to stay under the 500-line cap: **address core · pinned
transports · bounds · the walk**:

* this file — the address core: resolution, the public/private verdict,
  ``DnsPin``, the total deadline, and ``safe_get_sync``;
* ``transports`` — the two DNS-pinned httpx transports, plus the per-socket
  deadline clamp they install;
* ``bounds`` — what a fetch may spend: the time bounds (per-hop timeout clamp,
  the async cancel scope) and the byte ceilings (``_RawBound``, the header
  refusals);
* ``fetchers`` — the guarded redirect walk that applies them;
* ``clients`` — the same byte and time bounds on a whole httpx client, for a
  connector's API calls (POST, uploads) to a server its user named.

The core lives in ``__init__`` rather than in a module of its own, and the other
two are re-exported from here, because the whole surface is patched by name in
the test suite — ``url_safety._resolve``, ``url_safety.socket``,
``url_safety.time``, ``url_safety.pinned_transport_sync``,
``url_safety._SyncPinnedBackend``. A function reads its module globals at call
time, so a reader that moved away from a patched global would silently stop
being patched (backend standard, *A name a test patches by string cannot
move*). Keeping every one of those names, and every reader of one, in this
namespace is what makes the split invisible to callers and to tests alike.
"""

import ipaddress
import socket
import time
from typing import Callable, Iterable
from urllib.parse import urlparse

import httpx

from app.utils.url_safety.transports import (  # noqa: F401 — re-exported, see above
    _PinnedBackend,
    _SyncPinnedBackend,
    bind_deadline,
    pinned_transport,
    pinned_transport_sync,
)

_DEFAULT_MAX_REDIRECTS = 5
_BLOCKED_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1"})
# Bodies above this are refused unless the caller raises the ceiling. Sized for
# "an HTML page or an avatar", which is what every current caller fetches.
DEFAULT_MAX_BYTES = 2 * 1024 * 1024

#: The total wall clock a guarded fetch gets when its caller names none.
#:
#: A DEFAULT, not an opt-in parameter, because an opt-in one bounds only the
#: call sites that remembered it: ``deadline_s`` existed for three weeks and
#: exactly one caller in the codebase passed it, so every other guarded fetch
#: could be held open for as long as a server cared to pace its bytes. A new
#: caller is now bounded by construction and has to write ``deadline_s=None``
#: to opt OUT.
#:
#: 30 s is chosen to be looser than every existing caller's own budget, so
#: turning it on changes no legitimate fetch. Callers that want tighter
#: (a share card, the MCP media fetch) pass their own number.
DEFAULT_DEADLINE_S = 30.0


class UnsupportedContentEncodingError(ValueError):
    """A strict fetch rejected HTTP compression before any decoding or read."""


class UnsafeUrlError(ValueError):
    """A URL, a redirect hop or a host the guard refuses to fetch.

    Subclasses ``ValueError`` so every existing ``except ValueError`` keeps treating
    it as "this URL is not fetchable". ``private`` is True when the refusal is a
    private or local address (a blocked local name, or a name resolving to a
    private, loopback, link-local or reserved address), so a caller can tell the
    user why without reading the message.
    """

    def __init__(self, message: str, *, private: bool) -> None:
        super().__init__(message)
        self.private = private


class YouTubePageError(UnsafeUrlError):
    """A page of YouTube, as the URL or a redirect hop: never fetched (``utils/youtube_url``)."""

    def __init__(self, url: str) -> None:
        super().__init__(f"A YouTube page is not fetched: {url}", private=False)


def _unsafe_url_error(url: str, reason: str) -> UnsafeUrlError:
    return UnsafeUrlError(f"URL is not safe to fetch: {url}", private=reason == _PRIVATE)


class ResponseTooLargeError(ValueError):
    """A response body exceeded the caller's ``max_bytes`` budget.

    Subclasses ``ValueError`` so the existing ``except ValueError`` around every
    ``safe_fetch`` call site keeps treating it as "this URL is not fetchable",
    which is exactly the right outcome.
    """

    def __init__(self, url: str, limit: int) -> None:
        super().__init__(f"Response body exceeds {limit} bytes: {url}")
        self.url = url
        self.limit = limit


def _resolve(hostname: str) -> list[str]:
    """Return every address `hostname` resolves to. Raises socket.gaierror.

    THE ONE PHASE OF A FETCH THAT IS NOT BOUNDED, and it cannot be from inside
    this process: ``socket.getaddrinfo`` takes no timeout, blocks in libc, and
    is not interruptible by a signal off the main thread or by an anyio cancel
    scope. Handing it to a helper thread would free the caller and leak the
    thread — the same resource this deadline exists to protect — so we do not.
    (An async caller still runs the check in a worker thread and awaits it —
    ``anyio.to_thread.run_sync`` — so the event loop is not frozen meanwhile;
    that waits for the lookup, it never abandons it.)

    What bounds it instead is arithmetic: the deadline is started BEFORE the
    first lookup, and every later phase (connect, head, body, each subsequent
    hop) is clamped to what is left, so a lookup only ever begins while budget
    remains. The overrun a fetch can suffer is therefore ONE resolver call's
    own ceiling — glibc's, not ours — and never a multiple of it, whatever the
    redirect chain does. ``DnsPin`` also collapses a chain that stays on one
    host to a single lookup.
    """
    return [info[4][0] for info in socket.getaddrinfo(hostname, None)]


#: Carrier-grade NAT (RFC 6598): shared address space inside a provider's
#: network, so not reachable from the internet. ``ipaddress`` counts it neither
#: private nor global, so it is named here.
SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")

#: NAT64's well-known prefix (RFC 6052): the low 32 bits are an IPv4 address a
#: translator on the path reaches on the caller's behalf.
NAT64_PREFIX = ipaddress.ip_network("64:ff9b::/96")


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv6 one carries and is routed to: IPv4-mapped,
    6to4 (2002::/16) or NAT64 (64:ff9b::/96)."""
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip.sixtofour is not None:
        return ip.sixtofour
    if ip in NAT64_PREFIX:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def is_non_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Private, loopback, link-local, site-local, reserved, multicast,
    unspecified or CGNAT — an IPv6 address that carries an IPv4 one
    (IPv4-mapped, 6to4, NAT64) judged as that IPv4 address."""
    if ip.version == 6:
        if ip.is_site_local:  # fec0::/10: deprecated, but still routed inside some networks
            return True
        embedded = _embedded_ipv4(ip)
        if embedded is not None:
            ip = embedded
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
        or (ip.version == 4 and ip in SHARED_ADDRESS_SPACE)
    )


def _is_public_address(raw_ip: str) -> bool:
    return not is_non_public_ip(ipaddress.ip_address(raw_ip))


# Why `_unsafe_reason` refused a URL. _PRIVATE: the name is a blocked local one or
# resolves to a private, loopback, link-local or reserved address. _UNFETCHABLE: not
# http(s), no host, or the name does not resolve.
_PRIVATE = "private"
_UNFETCHABLE = "unfetchable"


def _unsafe_reason(url: str, resolve: Callable[[str], Iterable[str]]) -> str | None:
    """Shared body of the guard: None when the scheme is http(s) and every address
    is public, else why not (_PRIVATE or _UNFETCHABLE)."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return _UNFETCHABLE
        hostname = parsed.hostname
        if not hostname:
            return _UNFETCHABLE
        if hostname.lower() in _BLOCKED_HOSTNAMES:
            return _PRIVATE
        try:
            addresses = resolve(hostname)
        except socket.gaierror:
            return _UNFETCHABLE
        addresses = list(addresses)
        if not addresses:  # ``all()`` of no address is True: a name with none was not checked at all
            return _UNFETCHABLE
        return None if all(_is_public_address(ip) for ip in addresses) else _PRIVATE
    except Exception:
        return _UNFETCHABLE


def _check_url(url: str, resolve: Callable[[str], Iterable[str]]) -> bool:
    """http(s) scheme, and every address is public."""
    return _unsafe_reason(url, resolve) is None


def is_safe_url(url: str) -> bool:
    """Return True if the URL is http/https and resolves to a public address."""
    return _check_url(url, _resolve)


def assert_safe_url(url: str) -> None:
    """Raise UnsafeUrlError (a ValueError) if the URL is unsafe to fetch.

    Caller decides how to surface the error (HTTP 400, generic failure, etc.).
    """
    reason = _unsafe_reason(url, _resolve)
    if reason is not None:
        raise _unsafe_url_error(url, reason)


class DnsPin:
    """Resolve each hostname once, and remember the answer that was validated.

    A validation and the connection that follows it must agree on the address, or
    the check is decorative: with a 0-TTL record an attacker answers public for
    ``getaddrinfo`` and 169.254.169.254 for the connect that comes microseconds
    later. One pin instance covers one logical fetch (a preview, including every
    redirect hop): the first lookup of a host is the only lookup of that host, and
    :meth:`address_for` hands the connect layer exactly what passed the check.

    Not thread-safe and not meant to be shared or long-lived — a process-wide pin
    would be a DNS cache that ignores TTLs.
    """

    def __init__(self) -> None:
        self._addresses: dict[str, list[str]] = {}

    def resolve(self, hostname: str) -> list[str]:
        """Resolve once per hostname; every later call replays the same answer."""
        cached = self._addresses.get(hostname)
        if cached is None:
            cached = _resolve(hostname)
            self._addresses[hostname] = cached
        return cached

    def is_safe(self, url: str) -> bool:
        """``is_safe_url``, but the resolution it makes is the one we will connect to."""
        return _check_url(url, self.resolve)

    def assert_safe(self, url: str) -> None:
        reason = _unsafe_reason(url, self.resolve)
        if reason is not None:
            raise _unsafe_url_error(url, reason)

    def address_for(self, hostname: str) -> str:
        """Return the validated address to connect to for *hostname*.

        Fails closed: a host that was never validated is resolved and validated
        here rather than connected to on trust.
        """
        if hostname.lower() in _BLOCKED_HOSTNAMES:
            raise UnsafeUrlError(f"Host is not safe to connect to: {hostname}", private=True)
        addresses = self.resolve(hostname)
        if not addresses or not all(_is_public_address(ip) for ip in addresses):
            raise UnsafeUrlError(f"Host is not safe to connect to: {hostname}", private=True)
        return addresses[0]


def _check_deadline(deadline: float | None, url: str) -> None:
    """Raise once the caller's TOTAL wall-clock budget is spent.

    httpx has no total timeout: ``connect`` and ``read`` each bound ONE
    operation, so a server sending one byte every 9 s never trips ``read=10``
    and dribbles ``max_bytes`` out over hours — the cap bounds memory, not
    time. Nothing upstream reclaims such a fetch either: under
    ``anyio.to_thread.run_sync`` (``abandon_on_cancel=False``) an outer
    ``fail_after`` cancels neither the thread nor its capacity token (40 per
    process, shared with every sync FastAPI route), so a handful of these pins
    the worker. ``ReadTimeout`` on purpose: callers treat one as "not
    fetchable" already.

    Lives in the core, not in ``fetchers``, because the tests drive it by
    replacing ``url_safety.time`` — and a function reads its own module's
    globals, so the fetchers calling this one still see the fake clock.
    """
    if deadline is not None and time.monotonic() > deadline:
        raise httpx.ReadTimeout(f"Total fetch deadline exceeded: {url}")


def _deadline_from(deadline_s: float | None) -> float | None:
    """The monotonic instant a fetch must be done by, or ``None`` for unbounded.

    Here for the same reason as :func:`_check_deadline`: both ends of the
    deadline have to read the same ``time``, and ``time`` is the name the tests
    replace on this module.
    """
    return None if deadline_s is None else time.monotonic() + deadline_s


def _remaining(deadline: float | None) -> float | None:
    """Seconds left on the budget, or ``None`` when the fetch is unbounded.

    Can go negative; every caller treats ``<= 0`` as spent. Reads ``time`` from
    this module for the same reason :func:`_check_deadline` does.
    """
    return None if deadline is None else deadline - time.monotonic()


def safe_get_sync(
    url: str,
    *,
    timeout,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_redirects: int = _DEFAULT_MAX_REDIRECTS,
    headers: dict[str, str] | None = None,
    deadline_s: float | None = DEFAULT_DEADLINE_S,
) -> httpx.Response:
    """One-shot synchronous GET under the full guard: pin, per-hop check, cap.

    The convenience wrapper the sync share-card renderers use, so neither of them
    has to hand-assemble a pinned client (and neither can quietly forget to).

    ``timeout`` bounds ONE operation; ``deadline_s`` bounds the whole walk and
    is what keeps a dribbling server off a threadpool worker. Both renderers
    want a far tighter total than the 30 s default and pass their own.

    Stays in the core with ``pinned_transport_sync`` and ``safe_fetch_sync``
    read as globals of this module: both are names the tests replace here.
    """
    pin = DnsPin()
    with httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers=headers or {},
        transport=pinned_transport_sync(pin),
    ) as client:
        return safe_fetch_sync(
            client,
            url,
            max_redirects=max_redirects,
            pin=pin,
            max_bytes=max_bytes,
            deadline_s=deadline_s,
        )


# At the bottom because ``fetchers`` imports the core above: by the time this
# line runs, every name it asks for exists. Importing the package always runs
# this file first, so ``app.utils.url_safety.fetchers`` can never be reached
# with the core half-built.
from app.utils.url_safety.clients import (  # noqa: E402,F401 — re-exported
    BoundedAsyncClient,
    BoundedClient,
)
from app.utils.url_safety.fetchers import (  # noqa: E402,F401 — re-exported
    GuardedStream,
    safe_fetch,
    safe_fetch_sync,
    safe_stream_sync,
)
