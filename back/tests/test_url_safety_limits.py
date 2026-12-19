"""`safe_fetch` streams and is bounded, and the SSRF core still holds.

Before this, `safe_fetch` did `response = await client.get(url)`: no streaming,
no `Content-Length` check, the whole body in memory before any caller-side cap
ran. A validated-public host answering multi-GB — or dribbling bytes to stay
inside the 8 s per-read timeout — exhausted worker memory. The DNS pinning and
per-hop redirect revalidation in that file were already correct; the size cap
was the missing half.

Half of this file is therefore the cap, and half is proof the correct half did
not get broken while adding it.
"""

from __future__ import annotations

import httpx
import pytest

from app.utils import url_safety
from app.utils.url_safety import (
    DEFAULT_MAX_BYTES,
    DnsPin,
    ResponseTooLargeError,
    safe_fetch,
    safe_fetch_sync,
)

URL = "https://example.com/big"
PUBLIC_IP = "93.184.216.34"


@pytest.fixture()
def public_dns(monkeypatch):
    """Every hostname resolves public, so these tests exercise size, not SSRF."""
    monkeypatch.setattr(url_safety, "_resolve", lambda hostname: [PUBLIC_IP])


def _client(handler, **kwargs) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False, **kwargs
    )


def _sync_client(handler, **kwargs) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(handler), follow_redirects=False, **kwargs
    )


def _declared(size: int, *, body: bytes | None = None):
    """A response that truthfully declares an oversized Content-Length."""
    payload = body if body is not None else b"x" * size

    def handler(request):
        return httpx.Response(
            200,
            headers={"content-type": "text/html", "content-length": str(size)},
            content=payload,
        )

    return handler


def _chunked(total: int, chunk: int = 64 * 1024):
    """A chunked response with no Content-Length — the lying-server case.

    Counts what it actually yielded so a test can prove we stopped reading
    rather than merely refusing the finished body.
    """
    sent = {"bytes": 0}

    async def stream():
        remaining = total
        while remaining > 0:
            n = min(chunk, remaining)
            sent["bytes"] += n
            remaining -= n
            yield b"y" * n

    def handler(request):
        return httpx.Response(
            200, headers={"content-type": "text/html"}, content=stream()
        )

    return handler, sent


# --------------------------------------------------------------------------- #
# The cap
# --------------------------------------------------------------------------- #


async def test_oversized_content_length_is_refused_before_the_body_is_read(public_dns):
    """The cheap half of the cap: a truthful server is rejected on headers alone."""
    async with _client(_declared(50_000, body=b"x" * 10)) as client:
        with pytest.raises(ResponseTooLargeError) as exc:
            await safe_fetch(client, URL, max_bytes=1_000)

    assert exc.value.limit == 1_000
    assert exc.value.url == URL


async def test_a_lying_server_is_aborted_mid_stream(public_dns):
    """The half that matters: no Content-Length, body far past the cap.

    Asserting on *bytes the server got to send* is the point — a check that only
    ran after `b"".join(...)` would pass a "raises" assertion while still having
    buffered the whole thing, which is the original bug.
    """
    handler, sent = _chunked(total=4 * 1024 * 1024, chunk=64 * 1024)

    async with _client(handler) as client:
        with pytest.raises(ResponseTooLargeError):
            await safe_fetch(client, URL, max_bytes=128 * 1024)

    assert sent["bytes"] < 4 * 1024 * 1024
    assert sent["bytes"] <= 128 * 1024 + 64 * 1024  # cap plus at most one chunk


async def test_a_body_inside_the_cap_is_returned_intact(public_dns):
    """Streaming must not cost callers `.text` — it is what every one of them uses."""
    async with _client(_declared(1_000)) as client:
        resp = await safe_fetch(client, URL, max_bytes=DEFAULT_MAX_BYTES)

    assert resp.status_code == 200
    assert resp.text == "x" * 1_000
    assert len(resp.content) == 1_000


async def test_the_default_cap_is_two_megabytes(public_dns):
    """Pinned because every caller that passes nothing inherits it."""
    assert DEFAULT_MAX_BYTES == 2 * 1024 * 1024

    handler, _ = _chunked(total=DEFAULT_MAX_BYTES + 1024, chunk=64 * 1024)
    async with _client(handler) as client:
        with pytest.raises(ResponseTooLargeError):
            await safe_fetch(client, URL)


async def test_truncate_keeps_a_prefix_instead_of_failing(public_dns):
    """`truncate=True` is what the link preview uses: it reads only the `<head>`.

    A 5 MB page must still produce a preview, and must still cost us only the
    window — "fail the request" would be a regression on a working feature.
    """
    handler, sent = _chunked(total=4 * 1024 * 1024, chunk=64 * 1024)

    async with _client(handler) as client:
        resp = await safe_fetch(client, URL, max_bytes=32_000, truncate=True)

    assert len(resp.content) == 32_000
    assert sent["bytes"] < 4 * 1024 * 1024


async def test_truncate_ignores_an_oversized_content_length(public_dns):
    """Under truncate the declared size is not a reason to refuse — it is a
    reason to stop early, which the streaming check already does."""
    async with _client(_declared(500_000)) as client:
        resp = await safe_fetch(client, URL, max_bytes=1_000, truncate=True)

    assert resp.status_code == 200
    assert len(resp.content) == 1_000


# --------------------------------------------------------------------------- #
# The SSRF core, unchanged — regression guard on the rewrite
# --------------------------------------------------------------------------- #


def _redirect_chain(hops: dict[str, str]):
    def handler(request):
        target = hops.get(str(request.url))
        if target:
            return httpx.Response(302, headers={"location": target})
        return httpx.Response(
            200, headers={"content-type": "text/html"}, content=b"final"
        )

    return handler


async def test_every_redirect_hop_is_still_revalidated(monkeypatch):
    """The load-bearing property of this module: a public host that 30x's to a
    private address must be refused at the hop, not followed."""
    monkeypatch.setattr(
        url_safety,
        "_resolve",
        lambda hostname: ["10.0.0.7"] if hostname == "internal.example" else [PUBLIC_IP],
    )
    handler = _redirect_chain({URL: "https://internal.example/admin"})

    async with _client(handler) as client:
        with pytest.raises(ValueError, match="not safe to fetch"):
            await safe_fetch(client, URL)


async def test_a_safe_redirect_chain_is_still_followed_and_read(public_dns):
    handler = _redirect_chain(
        {URL: "https://example.com/one", "https://example.com/one": "/two"}
    )

    async with _client(handler) as client:
        resp = await safe_fetch(client, URL)

    assert resp.status_code == 200
    assert resp.text == "final"


async def test_the_redirect_budget_still_bounds_the_walk(public_dns):
    """A loop must terminate on the budget rather than spin."""
    handler = _redirect_chain(
        {f"https://example.com/{i}": f"https://example.com/{i + 1}" for i in range(50)}
    )

    async with _client(handler) as client:
        resp = await safe_fetch(client, "https://example.com/0", max_redirects=3)

    assert resp.is_redirect  # gave up on budget, did not follow forever


async def test_a_redirect_body_cannot_smuggle_past_the_cap(public_dns):
    """Each hop is read under the same cap — otherwise a 302 with a 5 GB body is
    a free bypass of the whole control."""

    def handler(request):
        return httpx.Response(
            302,
            headers={"location": "https://example.com/next", "content-length": "999999"},
            content=b"x" * 10,
        )

    async with _client(handler) as client:
        with pytest.raises(ResponseTooLargeError):
            await safe_fetch(client, URL, max_bytes=1_000)


# --------------------------------------------------------------------------- #
# The synchronous twin (used by the share-card renderers, A07)
# --------------------------------------------------------------------------- #


def test_safe_fetch_sync_applies_the_same_cap(public_dns):
    with _sync_client(_declared(50_000)) as client:
        with pytest.raises(ResponseTooLargeError):
            safe_fetch_sync(client, URL, max_bytes=1_000)


def test_safe_fetch_sync_revalidates_every_hop(monkeypatch):
    monkeypatch.setattr(
        url_safety,
        "_resolve",
        lambda hostname: ["127.0.0.1"] if hostname == "internal.example" else [PUBLIC_IP],
    )
    handler = _redirect_chain({URL: "https://internal.example/admin"})

    with _sync_client(handler) as client:
        with pytest.raises(ValueError, match="not safe to fetch"):
            safe_fetch_sync(client, URL)


def test_safe_fetch_sync_returns_a_readable_body(public_dns):
    with _sync_client(_declared(1_000)) as client:
        resp = safe_fetch_sync(client, URL, max_bytes=DEFAULT_MAX_BYTES)

    assert resp.text == "x" * 1_000


def test_pinned_transport_sync_connects_only_to_validated_addresses(public_dns):
    """The sync twin must pin, or it is a rebinding hole the async path does not
    have. Asserted at the backend, which is the only place the substitution
    happens."""
    pin = DnsPin()
    transport = url_safety.pinned_transport_sync(pin)

    backend = transport._pool._network_backend
    assert isinstance(backend, url_safety._SyncPinnedBackend)
    assert pin.address_for("example.com") == PUBLIC_IP


@pytest.mark.parametrize("strict", [False, True])
def test_sync_http_encoding_policy_is_opt_in(public_dns, strict):
    import gzip
    from app.utils.url_safety import UnsupportedContentEncodingError

    plain = b"small compressed response" * 10
    encoded = gzip.compress(plain)
    reads = []

    def body():
        reads.append(True)
        yield encoded

    def handler(request):
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=body())

    with _sync_client(handler) as client:
        if strict:
            with pytest.raises(UnsupportedContentEncodingError):
                safe_fetch_sync(client, URL, reject_encoded=True)
            assert reads == []
        else:
            assert safe_fetch_sync(client, URL).content == plain
            assert reads == [True]


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("status", [200, 302, 500])
async def test_async_http_encoding_policy_is_opt_in_for_every_status(public_dns, strict, status):
    import gzip
    from app.utils.url_safety import UnsupportedContentEncodingError

    plain = b"small compressed response" * 10
    encoded = gzip.compress(plain)
    reads = []

    async def body():
        reads.append(True)
        yield encoded

    def handler(request):
        return httpx.Response(status, headers={"content-encoding": "gzip"}, content=body())

    async with _client(handler) as client:
        if strict:
            with pytest.raises(UnsupportedContentEncodingError):
                await safe_fetch(client, URL, reject_encoded=True)
            assert reads == []
        else:
            assert (await safe_fetch(client, URL)).content == plain
            assert reads == [True]
