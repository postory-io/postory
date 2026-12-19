"""The three knobs ``mcp/media_fetch.py`` needs on the guarded fetch.

``hop_check`` (R2-004) is the first and the reason the other two exist here
rather than in the caller: a guard that buffers the body and has no total
deadline cannot be made safe from outside.

* ``hop_check`` — the extra per-hop veto, below.
* ``response_check`` — sees status and headers BEFORE the body is read, so a
  caller can refuse a web page without paying for the download. Applied to the
  final response only; a redirect hop has no body worth judging.
* ``deadline_s`` — the total wall clock for the whole walk, and since
  2026-09-13 a DEFAULT rather than an opt-in. httpx has no total timeout:
  ``read=10`` bounds one read, so one byte every 9 s streams the full byte cap
  out over hours, and an outer ``fail_after`` cannot reclaim a sync fetch on a
  worker thread. Two models of that server live at the bottom of this file —
  a slow BODY, and the harder one, a slow response HEAD.

--- ``hop_check`` --- R2-004 — applied to every hop, not just the first.

``_check_url`` answers "does this name resolve to a public address", which is
the right question for a link preview and not enough for a caller that also
needs "https, no userinfo, no IP literal, port 443". Those extra rules were the
easy thing to apply once, to the URL the user typed — and a redirect is then a
free downgrade: a public `https://cdn.example/x` that 302s to
`http://169.254.169.254/` or to an IP literal passes the initial check and the
hop is only re-validated by `_check_url`, which accepts both.

So each case below asserts the same pair: **refused when the check is given,
accepted when it is not**. The second half is what proves the test is testing
``hop_check`` rather than the SSRF core that was always there.
"""

from __future__ import annotations

import httpcore
import httpx
import pytest

from app.mcp.media_fetch import hop_is_public_https
from app.utils import url_safety
from app.utils.url_safety import safe_fetch, safe_fetch_sync, transports

BASE = "https://cdn.example.com"
START = f"{BASE}/start"
PUBLIC_IP = "93.184.216.34"


class _Clock:
    """A monotonic clock the test drives. Replaces the ``time`` module bound in
    ``url_safety`` only, so nothing else in the process sees a fake clock."""

    def __init__(self) -> None:
        self.t = 0.0

    def monotonic(self) -> float:
        return self.t


@pytest.fixture()
def public_dns(monkeypatch):
    """Every hostname resolves public, so these tests exercise the hop rules and
    nothing else — including the IP-literal host, which IS public."""
    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: [PUBLIC_IP])


def _redirects_to(target: str):
    """One 302 to ``target``, then 200 with a body."""

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == START:
            return httpx.Response(302, headers={"location": target})
        return httpx.Response(200, content=b"landed")

    return handler


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    )


def _sync_client(handler) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(handler), follow_redirects=False
    )


@pytest.mark.parametrize(
    "target",
    [
        "http://cdn.example.com/final",  # scheme downgrade
        f"https://{PUBLIC_IP}/final",  # IP literal
        "https://user:pw@cdn.example.com/final",  # userinfo
        "https://cdn.example.com:8443/final",  # another port
    ],
)
async def test_a_redirect_cannot_escape_the_hop_rules(public_dns, target):
    async with _client(_redirects_to(target)) as client:
        with pytest.raises(ValueError):
            await safe_fetch(
                client, START, max_redirects=3, hop_check=hop_is_public_https
            )

    # Without the extra veto the SSRF core follows it happily — which is
    # exactly why the veto has to run per hop.
    async with _client(_redirects_to(target)) as client:
        response = await safe_fetch(client, START, max_redirects=3)
    assert response.content == b"landed"


async def test_the_initial_url_is_checked_too(public_dns):
    async with _client(_redirects_to("https://cdn.example.com/final")) as client:
        with pytest.raises(ValueError):
            await safe_fetch(
                client,
                "http://cdn.example.com/start",
                hop_check=hop_is_public_https,
            )


async def test_a_clean_https_chain_is_still_followed(public_dns):
    async with _client(_redirects_to("https://img.example.com/final")) as client:
        response = await safe_fetch(
            client, START, max_redirects=3, hop_check=hop_is_public_https
        )
    assert response.content == b"landed"


def test_safe_fetch_sync_applies_the_same_per_hop_check(public_dns):
    handler = _redirects_to("http://cdn.example.com/final")
    with _sync_client(handler) as client:
        with pytest.raises(ValueError):
            safe_fetch_sync(
                client, START, max_redirects=3, hop_check=hop_is_public_https
            )
    with _sync_client(handler) as client:
        assert safe_fetch_sync(client, START, max_redirects=3).content == b"landed"


# --------------------------------------------------------------------------- #
# response_check — the headers decide, before the body is paid for
# --------------------------------------------------------------------------- #
def _streams(body: bytes, *, content_type: str):
    """A response whose body is only produced when someone iterates it, so a
    test can prove nothing did."""
    read: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        def stream():
            read.append(1)
            yield body

        return httpx.Response(
            200, headers={"content-type": content_type}, content=stream()
        )

    return handler, read


class _Refused(Exception):
    pass


def test_response_check_runs_before_a_byte_of_the_body_is_read(public_dns):
    handler, read = _streams(b"<html>nope</html>", content_type="text/html")

    def refuse(response: httpx.Response) -> None:
        if (response.headers.get("content-type") or "").startswith("text/"):
            raise _Refused()

    with _sync_client(handler) as client:
        with pytest.raises(_Refused):
            safe_fetch_sync(client, START, response_check=refuse)
    assert read == []


def test_response_check_skips_a_redirect_hop(public_dns):
    """A 30x carries no body worth judging, and its content type is the
    redirect page's — judging it would refuse a chain that is perfectly fine."""
    seen: list[int] = []
    with _sync_client(_redirects_to(f"{BASE}/final")) as client:
        response = safe_fetch_sync(
            client,
            START,
            max_redirects=3,
            response_check=lambda r: seen.append(r.status_code),
        )
    assert seen == [200] and response.content == b"landed"


async def test_response_check_is_applied_by_the_async_fetch_too(public_dns):
    read: list[int] = []

    async def stream():
        read.append(1)
        yield b"x" * 16

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-type": "application/pdf"}, content=stream()
        )

    def refuse(response: httpx.Response) -> None:
        raise _Refused()

    async with _client(handler) as client:
        with pytest.raises(_Refused):
            await safe_fetch(client, START, response_check=refuse)
    assert read == []


# --------------------------------------------------------------------------- #
# deadline_s — the only bound on a server that dribbles
# --------------------------------------------------------------------------- #
def _dribbles(clock: _Clock, *, seconds_per_chunk: float, chunks: int):
    """A body that stays inside ``read=10`` forever: one chunk every 9 s."""
    sent: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        def stream():
            for _ in range(chunks):
                clock.t += seconds_per_chunk
                sent.append(1)
                yield b"y" * 1024

        return httpx.Response(200, content=stream())

    return handler, sent


def test_a_dribbling_server_hits_the_total_deadline(public_dns, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(url_safety, "time", clock)
    handler, sent = _dribbles(clock, seconds_per_chunk=9.0, chunks=10_000)

    with _sync_client(handler) as client:
        with pytest.raises(httpx.ReadTimeout):
            safe_fetch_sync(client, START, deadline_s=25.0)
    # 9 + 9 + 9 crosses 25: three chunks, not ten thousand, and no body is
    # returned for the caller to have buffered.
    assert sent == [1, 1, 1]


def test_without_a_deadline_the_same_server_is_not_stopped(public_dns, monkeypatch):
    """The half that proves the test tests ``deadline_s``: unbounded, the same
    stream runs to completion inside ``read=10``.

    ``deadline_s=None`` is now the explicit opt-out — the parameter defaults to
    ``DEFAULT_DEADLINE_S``, and 4 x 9 s would trip it."""
    clock = _Clock()
    monkeypatch.setattr(url_safety, "time", clock)
    handler, sent = _dribbles(clock, seconds_per_chunk=9.0, chunks=4)

    with _sync_client(handler) as client:
        content = safe_fetch_sync(client, START, deadline_s=None).content
    assert len(content) == 4 * 1024
    assert len(sent) == 4


def test_the_deadline_is_on_by_default(public_dns, monkeypatch):
    """An opt-in deadline is one nobody passes: the SAME call as the test above,
    minus the explicit opt-out, must stop itself."""
    clock = _Clock()
    monkeypatch.setattr(url_safety, "time", clock)
    handler, sent = _dribbles(clock, seconds_per_chunk=9.0, chunks=10_000)

    with _sync_client(handler) as client:
        with pytest.raises(httpx.ReadTimeout):
            safe_fetch_sync(client, START)
    # 9 x 4 = 36 crosses the 30 s default, and the walk stops there.
    assert len(sent) == 4


async def test_the_async_fetch_honours_the_deadline_too(public_dns, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(url_safety, "time", clock)

    async def stream():
        for _ in range(10_000):
            clock.t += 9.0
            yield b"y" * 1024

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=stream())

    async with _client(handler) as client:
        with pytest.raises(httpx.ReadTimeout):
            await safe_fetch(client, START, deadline_s=25.0)


def test_the_deadline_is_checked_before_each_hop(public_dns, monkeypatch):
    """Not only mid-body: a chain of slow-but-not-dribbling hops must stop too."""
    clock = _Clock()
    monkeypatch.setattr(url_safety, "time", clock)
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        clock.t += 20.0
        return httpx.Response(302, headers={"location": f"{BASE}/{clock.t}"})

    with _sync_client(handler) as client:
        with pytest.raises(httpx.ReadTimeout):
            safe_fetch_sync(client, START, max_redirects=9, deadline_s=25.0)
    assert len(requests) == 2


# --------------------------------------------------------------------------- #
# The redirect budget — ``max_redirects`` counts REQUESTS
# --------------------------------------------------------------------------- #
def _hops(total: int):
    """``total`` consecutive 30x, then a 200. Start the walk at ``BASE``/0."""

    def handler(request: httpx.Request) -> httpx.Response:
        step = int((request.url.path.strip("/") or "0"))
        if step < total:
            return httpx.Response(302, headers={"location": f"{BASE}/{step + 1}"})
        return httpx.Response(200, content=b"landed")

    return handler


def test_media_fetch_follows_three_redirects_and_refuses_a_fourth(public_dns):
    """The plan's number is three redirects RE-VALIDATED, and
    ``url_safety``'s loop counts requests — so the constant is 4."""
    from app.mcp.media_fetch import MAX_REDIRECTS

    with _sync_client(_hops(3)) as client:
        assert safe_fetch_sync(
            client,
            f"{BASE}/0",
            max_redirects=MAX_REDIRECTS,
            hop_check=hop_is_public_https,
        ).content == b"landed"

    with _sync_client(_hops(4)) as client:
        response = safe_fetch_sync(
            client,
            f"{BASE}/0",
            max_redirects=MAX_REDIRECTS,
            hop_check=hop_is_public_https,
        )
    # Budget spent: the walk hands back the un-followed 30x, and
    # ``fetch_media`` turns that into ``unreachable_url`` rather than reading
    # the redirect page as an image.
    assert response.is_redirect


# --------------------------------------------------------------------------- #
# The RESPONSE HEAD — the phase ``client.stream`` hides
# --------------------------------------------------------------------------- #
# ``_dribbles`` above models a slow BODY, which is the easy half: the body is
# read in a loop we own, so a deadline consulted per chunk bounds it. The head
# is not. ``client.stream("GET", url)`` returns only once the server has
# finished sending its head, so every check written after that line runs at a
# moment the server chooses, and httpcore's header loop re-arms the ``read``
# timeout on every socket read — leaving httpcore's 100 KB incomplete-head
# allowance as the only ceiling, which is a byte budget and not a time one.
#
# Modelling that needs a socket, not a mocked response: respx (the suite's
# autouse `_no_unmocked_http`) intercepts at `httpcore.ConnectionPool`, above
# the phase under test, and a mocked response hands back a head that is already
# complete. So these drive the real `httpcore.HTTP11Connection` over a stream
# that never finishes its head — which is also exactly where the fix lives
# (`url_safety.transports._BoundedStream`) and the only bound that can work on
# the sync path, where a blocking read cannot be cancelled from outside its own
# thread.

_HEAD_LINE = b"X-Pad: aaaaaaaa\r\n"
_DRIP_CAP = 200
_ORIGIN = httpcore.Origin(b"http", b"cdn.example.com", 80)


class _DripStream(httpcore.NetworkStream):
    """A server that never finishes its response head.

    Every read returns one well-formed header line and burns the WHOLE timeout
    it was given, so no single read ever times out on its own — the attack the
    per-read timeout cannot see.
    """

    def __init__(self, clock: _Clock, reads: list[float]) -> None:
        self._clock = clock
        self._reads = reads
        self._sent_status = False

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        if len(self._reads) >= _DRIP_CAP:
            # Only reachable when nothing bounded the head. Fail loudly rather
            # than hang the suite, and let the assertions name the cap.
            raise httpcore.ReadTimeout("drip cap reached")
        self._reads.append(-1.0 if timeout is None else timeout)
        self._clock.t += 0.0 if timeout is None else timeout
        if not self._sent_status:
            self._sent_status = True
            return b"HTTP/1.1 200 OK\r\n"
        return _HEAD_LINE

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        return None

    def close(self) -> None:
        return None

    def get_extra_info(self, info: str):
        return False if info == "is_readable" else None


def _drip_head(clock: _Clock, reads: list[float]) -> httpcore.HTTP11Connection:
    """The real header loop, over the real clamp, over the dripping server."""
    return httpcore.HTTP11Connection(
        origin=_ORIGIN, stream=transports._BoundedStream(_DripStream(clock, reads))
    )


def _request_head(conn: httpcore.HTTP11Connection) -> None:
    conn.request(
        "GET", "http://cdn.example.com/start", extensions={"timeout": {"read": 10.0}}
    )


def test_a_dripping_response_head_is_bounded_by_the_total_deadline(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(url_safety, "time", clock)
    reads: list[float] = []

    with url_safety.bind_deadline(lambda: 25.0 - clock.t):
        with pytest.raises(httpcore.ReadTimeout):
            _request_head(_drip_head(clock, reads))

    # Three reads, not two hundred: 10 + 10 + 5 spends the budget and the fourth
    # is refused before the socket is touched.
    assert reads == [10.0, 10.0, 5.0]
    # The clamp is what did it — the last read was given what was LEFT of the
    # 25 s, not the configured 10 s, so the head ends AT the deadline and never
    # one read past it.
    assert clock.t == 25.0


def test_without_a_deadline_the_same_head_is_never_bounded(monkeypatch):
    """The half that proves the test tests the deadline: unbound, every read gets
    the full ``read=10`` again and the head never ends."""
    clock = _Clock()
    monkeypatch.setattr(url_safety, "time", clock)
    reads: list[float] = []

    with pytest.raises(httpcore.ReadTimeout):
        _request_head(_drip_head(clock, reads))

    assert len(reads) == _DRIP_CAP and set(reads) == {10.0}
    # 2000 seconds of a worker thread, stopped only by this test's own cap. That
    # is what the MCP media fetch was exposed to before 2026-09-13.
    assert clock.t == 10.0 * _DRIP_CAP


def test_every_guarded_sync_fetch_gets_that_clamp(public_dns):
    """The wiring the test above assumes: the transport ``safe_get_sync`` builds
    hands httpcore a clamped stream, so the bound is not opt-in per call site."""
    recorded: list[str] = []

    class _Backend(httpcore.NetworkBackend):
        def connect_tcp(self, host, port, timeout=None, **kwargs):
            recorded.append(host)
            return _DripStream(_Clock(), [])

    pin = url_safety.DnsPin()
    transport = url_safety.pinned_transport_sync(pin)
    backend = transport._pool._network_backend
    assert isinstance(backend, transports._SyncPinnedBackend)
    backend._inner = _Backend()

    stream = backend.connect_tcp("cdn.example.com", 80)
    assert isinstance(stream, transports._BoundedStream)
    # And the pin still decided the address — the clamp wraps it, never replaces it.
    assert recorded == [PUBLIC_IP]
