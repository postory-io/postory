"""§94.12 X6-X9 — token lifetime, the UUID branch and SSRF.

Four unrelated hardening cases that share one property: each pins a decision the
product has already made, so that changing the decision has to be deliberate.

X6   an access token outlives the password it was minted with (accepted, documented)
X7   a token whose `sub` is not a UUID is a 401, never a 500
X8   DNS rebinding against `GET /api/link-preview` — see the section below
X9   `is_safe_url` rejects the private/loopback/link-local/scheme table, and
     `safe_fetch` rejects a public->private 302 *at the hop*, before following it

X8 — DNS rebinding, and why counting lookups is the assertion
-------------------------------------------------------------
§94.10 accepted a TOCTOU: validating a *name* twice still let httpx resolve it a
third time at connect time, and a 0-TTL record that answered public for both checks
and 169.254.169.254 for the connect was fetched. That is now closed by pinning
(`DnsPin` + `pinned_transport`): the host is resolved ONCE, and the address that
passed validation is the address the transport connects to.

So the property under test is no longer "the second check catches the flip" — there
is no second resolution to catch anything with. It is "the target host is resolved
exactly once per preview", which makes every later answer, hostile or not, dead
weight. That is what the two route tests below assert, and
`test_pinned_backend_connects_to_the_validated_address` covers the half respx cannot
reach: respx answers above the connection pool, so the pinned backend never runs in a
route test and is exercised directly instead.
"""

from __future__ import annotations

import socket

import httpx
import pytest

from app.utils.security import create_access_token
from app.utils.url_safety import DnsPin, _PinnedBackend, is_safe_url, safe_fetch
from tests.factories import auth_headers, make_user

OLD_PASSWORD = "0ldPassw0rd!"
NEW_PASSWORD = "N3wPassw0rd!"

# A routable literal. Passed to getaddrinfo as a numeric address it resolves without
# touching DNS, which keeps the whole X9 table offline and deterministic.
PUBLIC_IP = "93.184.216.34"
METADATA_IP = "169.254.169.254"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --------------------------------------------------------------------------- #
# X6 — an access token survives the password it was minted with
# --------------------------------------------------------------------------- #
def test_access_token_stops_authenticating_once_its_password_is_changed(client, db):
    """Renamed and inverted 2026-07-28 — this is the moment the docstring predicted.

    It used to assert the opposite, under the name
    ``test_access_token_still_authenticates_after_its_password_is_changed``: Postory
    issued stateless 30-day JWTs with no revocation list, so changing a password did
    not invalidate tokens already in the wild. The docstring recorded that as a
    decision rather than an oversight and said "add revocation and it goes red, which
    is the moment to update this docstring".

    ``users.token_version`` is that revocation (/M11). Changing a password
    now bumps it, which kills every token issued under the old credential — the point
    of changing a password being to evict whoever had it. The caller keeps working via
    the replacement token in the response, which is what `_bearer(token)` below is
    deliberately NOT using.
    """
    account = make_user(db, password=OLD_PASSWORD)
    login = client.post(
        "/api/auth/login",
        data={"username": account.email, "password": OLD_PASSWORD},
    )
    token = login.json()["access_token"]
    changed = client.put(
        "/api/auth/change-password",
        json={
            "current_password": OLD_PASSWORD,
            "new_password": NEW_PASSWORD,
            "new_password_confirm": NEW_PASSWORD,
        },
        headers=_bearer(token),
    )
    assert changed.status_code == 200, changed.text
    # The credential really rotated — without this the test would still be green
    # against a change-password that quietly does nothing.
    stale_login = client.post(
        "/api/auth/login",
        data={"username": account.email, "password": OLD_PASSWORD},
    )
    assert stale_login.status_code == 401

    me = client.get("/api/auth/me", headers=_bearer(token))

    assert me.status_code == 401

    # ...and the replacement handed back by change-password does still work, so the
    # user is not signed out of the tab they changed it in.
    replacement = changed.json()["access_token"]
    still_me = client.get("/api/auth/me", headers=_bearer(replacement))
    assert still_me.status_code == 200
    assert still_me.json()["id"] == str(account.id)


# --------------------------------------------------------------------------- #
# X7 — the UUID branch of get_current_user
# --------------------------------------------------------------------------- #
def test_gated_route_rejects_a_token_whose_subject_is_not_a_uuid(raw_client, db):
    """`UUID("not-a-uuid")` raises ValueError. `deps.py` catches it and 401s; without
    that branch the same token is an unhandled 500 — an authentication failure that
    reads as a server bug and pages someone."""
    token = create_access_token("not-a-uuid")

    response = raw_client.get("/api/auth/me", headers=_bearer(token))

    assert response.status_code == 401
    assert response.json()["detail"] == "Could not validate credentials"


# --------------------------------------------------------------------------- #
# X8 — DNS rebinding against the link preview fetcher
# --------------------------------------------------------------------------- #
_REAL_GETADDRINFO = socket.getaddrinfo


def _rebinding_resolver(host: str, answers: list[str], lookups: list[str]):
    """A `socket.getaddrinfo` that hands `host` a different answer on each call.

    Every other name falls through to the real resolver, so patching this in cannot
    disturb anything else the process is doing. `answers` is clamped at its last
    element, i.e. the final entry is what every later lookup sees.
    """

    def resolve(name, *args, **kwargs):
        if name != host:
            return _REAL_GETADDRINFO(name, *args, **kwargs)
        lookups.append(name)
        ip = answers[min(len(lookups) - 1, len(answers) - 1)]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

    return resolve


def test_link_preview_never_uses_the_rebound_answer_of_a_flipping_host(
    client, user, mock_http, monkeypatch
):
    """First lookup public, every later lookup the EC2/GCP metadata address.

    The preview resolves `rebind.test` once, validates that answer and connects to
    it, so the flip is never observed: the public target is fetched normally and no
    request is ever aimed at the metadata address. Un-pin the transport and the
    hostname gets resolved again at connect time, which is where the metadata answer
    would be waiting.

    Note what this replaced: the earlier version asserted a 400 here, because the
    route resolved the name twice and the second lookup caught the flip. Pinning is
    the stronger guarantee (nothing to catch — the hostile answer is never asked
    for), so the 400 was given up deliberately, not lost.
    """
    lookups: list[str] = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _rebinding_resolver("rebind.test", [PUBLIC_IP, METADATA_IP], lookups),
    )
    fetched = mock_http.get("http://rebind.test/page").respond(
        200, html="<html><head><title>t</title></head></html>"
    )
    response = client.get(
        "/api/link-preview",
        params={"url": "http://rebind.test/page"},
        headers=auth_headers(user),
    )

    assert response.status_code == 200
    assert response.json()["title"] == "t"
    assert fetched.called
    assert lookups == ["rebind.test"]
    assert all(METADATA_IP not in str(c.request.url) for c in mock_http.calls)


def test_link_preview_resolves_the_target_host_exactly_once(
    client, user, mock_http, monkeypatch
):
    """Every validation sees a public address; the flip is set up to land on whatever
    lookup comes next. Counting the lookups is the in-process observation of the
    pinned window — respx answers above the connection pool, so the connect-time
    resolution that a real deployment performs never happens here, and one lookup is
    the proof that there is nothing left for a later answer to influence."""
    lookups: list[str] = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _rebinding_resolver(
            "pinme.test", [PUBLIC_IP, PUBLIC_IP, METADATA_IP], lookups
        ),
    )
    mock_http.get("http://pinme.test/page").respond(
        200, html="<html><head><title>t</title></head></html>"
    )
    client.get(
        "/api/link-preview",
        params={"url": "http://pinme.test/page"},
        headers=auth_headers(user),
    )

    assert len(lookups) == 1


async def test_pinned_backend_connects_to_the_validated_address(monkeypatch):
    """The other half of the pin, which no route test can see.

    respx intercepts at the transport, so in-process the pinned backend is never
    reached. Drive it directly: one resolution feeds both the validation and the
    connect, the connect targets the validated ADDRESS while the caller's hostname
    (and therefore the Host header, TLS SNI and certificate check, which httpcore
    derives from the untouched request/origin) is left alone, and an unvalidated
    private host is refused at connect time.
    """
    lookups: list[str] = []
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _rebinding_resolver("pinme.test", [PUBLIC_IP, METADATA_IP], lookups),
    )
    connects: list[tuple[str, int]] = []

    class _InnerBackend:
        async def connect_tcp(self, host, port, **kwargs):
            connects.append((host, port))
            return object()

    pin = DnsPin()
    backend = _PinnedBackend(_InnerBackend(), pin)

    assert pin.is_safe("http://pinme.test/page") is True
    await backend.connect_tcp("pinme.test", 80)

    assert connects == [(PUBLIC_IP, 80)]
    assert lookups == ["pinme.test"]  # the metadata answer is never asked for

    with pytest.raises(ValueError):
        await backend.connect_tcp("127.0.0.1", 80)


# --------------------------------------------------------------------------- #
# X9 — the is_safe_url rejection table
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "url",
    [
        pytest.param("http://localhost/", id="hostname-localhost"),
        pytest.param("http://127.0.0.1/", id="loopback-v4"),
        pytest.param("http://[::1]/", id="loopback-v6"),
        pytest.param("http://169.254.169.254/latest/meta-data/", id="cloud-metadata"),
        pytest.param("http://10.0.0.1/", id="rfc1918-10"),
        pytest.param("http://172.17.0.1/", id="docker-bridge"),
        pytest.param("file:///etc/passwd", id="scheme-file"),
        # A PUBLIC literal on purpose: the scheme guard is the only thing that can
        # reject this one, so it cannot pass for the wrong reason (a name that
        # simply fails to resolve is rejected by getaddrinfo, not by the scheme).
        pytest.param("gopher://93.184.216.34/_GET%20/", id="scheme-gopher"),
    ],
)
def test_is_safe_url_rejects_private_loopback_and_non_http_targets(url):
    assert is_safe_url(url) is False


def test_is_safe_url_accepts_a_public_address():
    """The control for the table above: a rejection list that rejects everything
    would satisfy every case and protect nothing."""
    assert is_safe_url(f"http://{PUBLIC_IP}/page") is True


async def test_safe_fetch_rejects_a_redirect_to_a_private_address_at_the_hop(mock_http):
    """The private hop must be rejected *before* it is requested. Following it and
    discarding the body still lets the metadata service see the request, and still
    leaks anything a GET alone can trigger."""
    first_hop = mock_http.get(f"http://{PUBLIC_IP}/start").respond(
        302, headers={"location": f"http://{METADATA_IP}/latest/meta-data/"}
    )
    private_hop = mock_http.get(f"http://{METADATA_IP}/latest/meta-data/").respond(
        200, text="AKIA..."
    )

    async with httpx.AsyncClient(follow_redirects=False) as http:
        with pytest.raises(ValueError):
            await safe_fetch(http, f"http://{PUBLIC_IP}/start")

    assert first_hop.called
    assert not private_hop.called
