"""The walk half of ``url_safety`` — the guarded redirect chain.

One of the package's parts; the package header
(``url_safety/__init__.py``) carries the seam and the reason the core stayed
in ``__init__``. Import the public names from ``app.utils.url_safety``, which
re-exports everything here — this module is not an entry point.

What the walk does is validate every hop and buffer a bounded body. What it may
SPEND — the total deadline reaching all four phases of a hop, and the three byte
ceilings — is ``bounds``, split off when bounding the response-head
phase pushed this module past the 500-line cap. Read ``bounds`` first: the
non-obvious half of this file is that ``client.stream`` returns only once the
server has finished sending its head, so nothing written after that line can
bound it, which is why each hop is wrapped rather than merely checked.
"""

from contextlib import contextmanager
from typing import Callable, Iterator
from urllib.parse import urljoin

import anyio.to_thread
import httpx

from app.utils.url_safety import (
    DEFAULT_DEADLINE_S,
    DEFAULT_MAX_BYTES,
    DnsPin,
    ResponseTooLargeError,
    UnsafeUrlError,
    YouTubePageError,
    _DEFAULT_MAX_REDIRECTS,
    _check_deadline,
    _deadline_from,
    assert_safe_url,
    bind_deadline,
)
from app.utils.url_safety.bounds import (
    bind_raw_stream,
    budget_source,
    fail_after,
    hop_timeout,
    reject_content_encoding,
    reject_declared_size,
)
from app.utils.youtube_url import is_youtube_page


def _redirect_target(current_url: str, response: httpx.Response) -> str | None:
    """Absolutise a redirect ``Location``, or None when there is nothing to follow."""
    location = response.headers.get("location")
    if not location:
        return None
    return urljoin(current_url, location)


def _hop_checker(pin: DnsPin | None, hop_check) -> Callable[[str], None]:
    """The per-hop validator: no YouTube page, the SSRF core, plus the caller's extra veto.

    A YouTube page is refused here, where every guarded fetch and every redirect hop
    passes (its Developer Policies III.E.6: no scraping).

    ``_check_url`` answers "does this name resolve public" — enough for a link
    preview, not for a caller that also needs "https, no userinfo, no IP
    literal, port 443". Those rules must hold on **every hop**, since a
    ``https://cdn/x`` that 302s to ``http://169.254.169.254/`` is re-checked
    only by ``_check_url``, which accepts ``http`` and any port. An additional
    veto, never a replacement; the syntactic half runs first (no DNS lookup).
    """
    base = pin.assert_safe if pin is not None else assert_safe_url

    def check(url: str) -> None:
        if is_youtube_page(url):
            raise YouTubePageError(url)
        if hop_check is not None and not hop_check(url):
            raise UnsafeUrlError(f"URL is not safe to fetch: {url}", private=False)
        base(url)

    return check


def _store_body(response: httpx.Response, chunks: list[bytes]) -> httpx.Response:
    """Attach a bounded body to a streamed response so callers can use ``.text``.

    ``Response.read()`` is the only public way to populate ``_content`` and it is
    unbounded by design, which is the whole bug. Assigning what ``read()`` would
    have assigned is the smallest correct substitute — rebuilding a fresh
    ``httpx.Response`` from the original headers is *not* equivalent, because a
    carried-over ``Content-Encoding`` makes httpx try to gunzip already-decoded
    bytes.
    """
    response._content = b"".join(chunks)
    return response


async def safe_fetch(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_redirects: int = _DEFAULT_MAX_REDIRECTS,
    pin: DnsPin | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    truncate: bool = False,
    hop_check: Callable[[str], bool] | None = None,
    response_check: Callable[[httpx.Response], None] | None = None,
    deadline_s: float | None = DEFAULT_DEADLINE_S,
    reject_encoded: bool = False,
) -> httpx.Response:
    """GET a URL with manual redirect handling, re-validating each hop.

    The httpx client MUST be configured with follow_redirects=False so this
    function controls the redirect chain. Raises ValueError if the initial URL
    or any redirect target fails SSRF validation.

    Pass *pin* (together with a :func:`pinned_transport` client) to also pin each
    hop's address: every hop is then validated and connected to under the same
    single resolution.

    The retained body is capped at *max_bytes*. With compression enabled,
    a decoder can allocate a larger temporary chunk before that cap runs.
    ``reject_encoded=True`` closes that gap by rejecting any non-identity
    Content-Encoding before reading every hop, including redirects and errors.
    It defaults off for existing callers that require compressed responses.
    By default a body past the cap raises :class:`ResponseTooLargeError`; pass
    ``truncate=True`` when the caller only ever reads a prefix (a link preview
    reads the ``<head>``), which turns the cap into "stop reading here" and
    closes the connection instead of failing the request.

    ``hop_check`` is an extra per-hop veto on the initial URL and every
    redirect target, on top of the SSRF core (:func:`_hop_checker`).
    ``response_check`` sees each non-redirect response's status and headers
    **before a byte of its body is read**, so a caller that can tell from the
    ``Content-Type`` that this is not what it asked for refuses without paying
    for the download; anything it raises propagates unchanged.

    ``deadline_s`` bounds the WHOLE call in wall clock — every connect, every
    response head, every body, across every hop, on ONE budget that does not
    reset per hop. It defaults to ``DEFAULT_DEADLINE_S`` because an opt-in
    deadline is one nobody passes; ``deadline_s=None`` opts out explicitly.
    Only the DNS lookups inside it are unbounded, and ``_resolve`` says why.
    """
    check = _hop_checker(pin, hop_check)
    # Started before the first validation: that lookup is DNS, it can hang, and
    # a deadline that only begins once it returns does not bound the call.
    deadline = _deadline_from(deadline_s)
    with bind_deadline(budget_source(deadline)):
        return await _walk(
            client,
            url,
            check=check,
            deadline=deadline,
            max_redirects=max_redirects,
            max_bytes=max_bytes,
            truncate=truncate,
            response_check=response_check,
            reject_encoded=reject_encoded,
        )


async def _walk(
    client: httpx.AsyncClient,
    url: str,
    *,
    check: Callable[[str], None],
    deadline: float | None,
    max_redirects: int,
    max_bytes: int,
    truncate: bool,
    response_check: Callable[[httpx.Response], None] | None,
    reject_encoded: bool,
) -> httpx.Response:
    """:func:`safe_fetch`'s redirect walk, with the deadline already bound.

    Each hop's check resolves DNS, which blocks: it runs in a worker thread so the event loop serves others."""
    await anyio.to_thread.run_sync(check, url)
    current_url = url
    response: httpx.Response | None = None
    for _ in range(max_redirects):
        _check_deadline(deadline, current_url)
        timeout = hop_timeout(client, deadline, current_url)
        try:
            # The scope covers the connect, the response HEAD and the body: the
            # head is inside ``client.stream``'s own await, so nothing checked
            # after that line can bound it.
            with fail_after(deadline):
                async with client.stream(
                    "GET", current_url, timeout=timeout
                ) as response:
                    _check_deadline(deadline, current_url)
                    if reject_encoded:
                        reject_content_encoding(response)
                    if not truncate:
                        reject_declared_size(response, current_url, max_bytes)
                    if response_check is not None and not response.is_redirect:
                        response_check(response)
                    bind_raw_stream(
                        response,
                        current_url,
                        max_bytes,
                        truncate,
                        deadline,
                        is_async=True,
                    )
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in response.aiter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            if not truncate:
                                raise ResponseTooLargeError(current_url, max_bytes)
                            keep = max_bytes - (total - len(chunk))
                            if keep > 0:
                                chunks.append(chunk[:keep])
                            break
                        chunks.append(chunk)
                    _store_body(response, chunks)
        except TimeoutError as exc:
            # anyio's scope fired. Reported as the deadline error every caller
            # of this module already handles as "not fetchable".
            raise httpx.ReadTimeout(
                f"Total fetch deadline exceeded: {current_url}"
            ) from exc
        if not response.is_redirect:
            return response
        location = _redirect_target(current_url, response)
        if location is None:
            return response
        await anyio.to_thread.run_sync(check, location)
        current_url = location
    assert response is not None  # loop always sets it
    return response


def safe_fetch_sync(
    client: httpx.Client,
    url: str,
    *,
    max_redirects: int = _DEFAULT_MAX_REDIRECTS,
    pin: DnsPin | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    hop_check: Callable[[str], bool] | None = None,
    response_check: Callable[[httpx.Response], None] | None = None,
    deadline_s: float | None = DEFAULT_DEADLINE_S,
    reject_encoded: bool = False,
) -> httpx.Response:
    """:func:`safe_fetch` for a sync client. Same validation, cap and knobs.

    One difference in what ``deadline_s`` can promise: there is no cancel scope
    here, so the total bound on the response HEAD comes from the per-socket
    clamp in ``transports._BoundedStream`` and therefore requires a client built
    on ``pinned_transport_sync`` — which every sync caller in the codebase is,
    and which ``safe_get_sync`` guarantees. A hand-built unpinned sync client
    keeps only the per-operation clamp of ``bounds.hop_timeout``.
    """
    check = _hop_checker(pin, hop_check)
    deadline = _deadline_from(deadline_s)
    with bind_deadline(budget_source(deadline)):
        return _walk_sync(
            client,
            url,
            check=check,
            deadline=deadline,
            max_redirects=max_redirects,
            max_bytes=max_bytes,
            response_check=response_check,
            reject_encoded=reject_encoded,
        )


def _walk_sync(
    client: httpx.Client,
    url: str,
    *,
    check: Callable[[str], None],
    deadline: float | None,
    max_redirects: int,
    max_bytes: int,
    response_check: Callable[[httpx.Response], None] | None,
    reject_encoded: bool,
) -> httpx.Response:
    """:func:`safe_fetch_sync`'s redirect walk, with the deadline already bound."""
    check(url)
    current_url = url
    response: httpx.Response | None = None
    for _ in range(max_redirects):
        _check_deadline(deadline, current_url)
        timeout = hop_timeout(client, deadline, current_url)
        with client.stream("GET", current_url, timeout=timeout) as response:
            _check_deadline(deadline, current_url)
            if reject_encoded:
                reject_content_encoding(response)
            reject_declared_size(response, current_url, max_bytes)
            if response_check is not None and not response.is_redirect:
                response_check(response)
            bind_raw_stream(
                response, current_url, max_bytes, False, deadline, is_async=False
            )
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise ResponseTooLargeError(current_url, max_bytes)
                chunks.append(chunk)
            _store_body(response, chunks)
        if not response.is_redirect:
            return response
        location = _redirect_target(current_url, response)
        if location is None:
            return response
        check(location)
        current_url = location
    assert response is not None  # loop always sets it
    return response


class GuardedStream:
    """The final response of :func:`safe_stream_sync`, its body not yet read.

    ``response`` carries the status and headers. :meth:`iter_bytes` is the only
    body reader a caller should use: it keeps the DECODED ``max_bytes`` ceiling
    and the total deadline that :func:`_walk_sync` keeps inside its own loop —
    the raw-stream bound (``bounds._RawBound``) is already installed underneath.
    """

    def __init__(
        self, response: httpx.Response, url: str, max_bytes: int, deadline: float | None
    ) -> None:
        self.response = response
        self.url = url
        self.max_bytes = max_bytes
        self._deadline = deadline

    def iter_bytes(self) -> Iterator[bytes]:
        total = 0
        for chunk in self.response.iter_bytes():
            _check_deadline(self._deadline, self.url)
            total += len(chunk)
            if total > self.max_bytes:
                raise ResponseTooLargeError(self.url, self.max_bytes)
            yield chunk


@contextmanager
def safe_stream_sync(
    client: httpx.Client,
    url: str,
    *,
    max_redirects: int = _DEFAULT_MAX_REDIRECTS,
    pin: DnsPin | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    hop_check: Callable[[str], bool] | None = None,
    response_check: Callable[[httpx.Response], None] | None = None,
    deadline_s: float | None = DEFAULT_DEADLINE_S,
    reject_encoded: bool = False,
) -> Iterator[GuardedStream]:
    """:func:`safe_fetch_sync` that hands back the final body UNREAD.

    For a caller that must not buffer: it reads the first bytes, decides what
    the body is, and then streams the rest where it belongs (a temp file) or
    stops. Same guard, knob for knob — every hop validated (SSRF core plus
    ``hop_check``), ``reject_encoded`` and ``response_check`` before a body
    byte, the declared-size refusal, the raw-stream bound, and ONE total
    deadline that keeps running while the caller reads, because the deadline
    stays bound to the transports until the ``with`` block exits.

    Differences from the buffered walk, both deliberate: a redirect's body is
    never read (it is closed, which costs nothing), and ``max_bytes`` is the
    ceiling of the whole stream — a caller with a tighter per-type cap applies
    it while reading. Added 2026-09-13 for ``mcp/media_fetch.py``'s video path;
    the buffered walks and their callers are unchanged.
    """
    check = _hop_checker(pin, hop_check)
    deadline = _deadline_from(deadline_s)
    with bind_deadline(budget_source(deadline)):
        check(url)
        current_url = url
        for hop in range(max_redirects):
            _check_deadline(deadline, current_url)
            timeout = hop_timeout(client, deadline, current_url)
            with client.stream("GET", current_url, timeout=timeout) as response:
                _check_deadline(deadline, current_url)
                if reject_encoded:
                    reject_content_encoding(response)
                location = (
                    _redirect_target(current_url, response)
                    if response.is_redirect
                    else None
                )
                if location is None or hop == max_redirects - 1:
                    # The final response — or a redirect with the budget spent,
                    # which the caller sees as ``is_redirect`` exactly as the
                    # buffered walk returns it.
                    reject_declared_size(response, current_url, max_bytes)
                    if response_check is not None and not response.is_redirect:
                        response_check(response)
                    bind_raw_stream(
                        response, current_url, max_bytes, False, deadline, is_async=False
                    )
                    yield GuardedStream(response, current_url, max_bytes, deadline)
                    return
            check(location)
            current_url = location
