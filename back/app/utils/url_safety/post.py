"""One guarded outbound POST — the webhook sender's half of ``url_safety``.

The GET walks in ``fetchers`` follow redirects and buffer a page; a webhook
attempt does neither, so it is its own small function rather than a knob on
them. What it shares with them is the address core:

* **DNS pinned per attempt.** A fresh :class:`DnsPin` resolves the host once,
  every address must be public, and :func:`pinned_transport_sync` connects to
  exactly the address that passed — a 0-TTL record that answers public for the
  check and ``169.254.169.254`` for the connect (DNS rebinding) never reaches
  the private one. Each attempt re-resolves, so an endpoint that was public at
  create time and points inward later is refused then.
* **https only, no userinfo, no redirects.** A 3xx is an answer, not a hop.
* **One total deadline** (``deadline_s``) on every socket operation through
  the pinned transport's clamp (``transports._BoundedStream``), and at most
  ``max_response_bytes`` of the answer read, then the connection is closed.

``allow_private`` (``settings.webhooks_allow_private_targets``, False in
production) is for a local receiver in development: it skips the address
verdict and the pin and also accepts plain ``http``.
"""

from __future__ import annotations

import time as _time
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from app.utils import url_safety
from app.utils.url_safety.bounds import budget_source


@dataclass(frozen=True)
class PostResult:
    status_code: int
    elapsed_ms: int


def check_target(url: str, *, allow_private: bool = False) -> None:
    """The syntactic rules of a webhook target; raises ``UnsafeUrlError``."""
    try:
        parsed = urlparse(url)
        parsed.port  # raises on a port that is no number, or out of range
    except ValueError:  # an unclosed "[" in the host too
        raise url_safety.UnsafeUrlError(f"URL is not an allowed webhook target: {url}", private=False) from None
    schemes = ("https", "http") if allow_private else ("https",)
    if parsed.scheme not in schemes or not parsed.hostname or parsed.username or parsed.password:
        raise url_safety.UnsafeUrlError(f"URL is not an allowed webhook target: {url}", private=False)


def post_json_sync(
    url: str,
    body: bytes,
    *,
    headers: dict[str, str],
    deadline_s: float = 5.0,
    max_response_bytes: int = 4096,
    allow_private: bool = False,
) -> PostResult:
    """POST ``body`` as JSON to ``url`` under the guard; the status code and time.

    Raises ``UnsafeUrlError`` (refused before any connect), ``httpx.TimeoutException``
    or another ``httpx.HTTPError`` (the attempt failed)."""
    check_target(url, allow_private=allow_private)
    deadline = url_safety._deadline_from(deadline_s)
    if allow_private:
        transport: httpx.BaseTransport = httpx.HTTPTransport()
    else:
        pin = url_safety.DnsPin()
        pin.assert_safe(url)
        transport = url_safety.pinned_transport_sync(pin)
    started = _time.monotonic()
    with url_safety.bind_deadline(budget_source(deadline)):
        with httpx.Client(
            timeout=httpx.Timeout(deadline_s), follow_redirects=False, transport=transport,
        ) as client:
            with client.stream(
                "POST", url, content=body,
                headers={"Content-Type": "application/json", "User-Agent": "Postory-Webhooks/1", **headers},
            ) as response:
                read = 0
                for chunk in response.iter_raw():
                    read += len(chunk)
                    url_safety._check_deadline(deadline, url)
                    if read >= max_response_bytes:
                        break
                status = response.status_code
    return PostResult(status_code=status, elapsed_ms=int((_time.monotonic() - started) * 1000))
