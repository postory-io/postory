"""Property tests for token encryption + SSRF URL validation (§93.1 P25/P26).

Targets
-------
- ``app/utils/crypto.py`` — ``encrypt_value`` / ``decrypt_value``: a Fernet-backed
  symmetric cipher with a **plaintext-fallback** branch (when no key is configured);
  a value that is itself a ciphertext is encrypted like any other.
- ``app/utils/url_safety/`` — ``is_safe_url``: the SSRF gate that rejects any URL
  whose host resolves to a loopback / private / link-local / reserved / multicast
  address, plus a small hard-blocked-hostname set.

Purity
------
No real cipher key and no DNS are touched:

- The Fernet cipher is installed directly onto ``crypto._fernet`` (or ``_get_fernet``
  is stubbed to ``None`` for the fallback branch) via ``monkeypatch`` — the test never
  depends on ``TOKEN_ENCRYPTION_KEY`` being present in the env.
- ``socket.getaddrinfo`` is replaced with an in-memory resolver so ``is_safe_url``
  performs zero network I/O. The resolver mimics the OS resolver's two SSRF-relevant
  behaviours the real code leans on: an IPv4 **decimal** host (``2130706433``) maps to
  its dotted address, and an IP literal resolves to itself. This keeps the properties
  pure while still exercising the exact classification path.

P25 — ``decrypt_value(encrypt_value(s)) == s`` for arbitrary unicode incl. ``""``, a
      10 kB payload, NUL bytes and ``None``; with a key configured the ciphertext is
      never equal to the plaintext; the no-key fallback branch round-trips too (and is
      a pure pass-through).

P26 (P0) — ``is_safe_url`` never raises for any string (always returns ``bool``) and
      returns ``False`` for a generated set of loopback / RFC1918 / link-local /
      IPv4-mapped-IPv6 / decimal-IP / userinfo-``@`` SSRF forms — while still returning
      ``True`` for genuinely public hosts (so the property can't pass vacuously).
"""

from __future__ import annotations

import ipaddress
import socket

import pytest
from cryptography.fernet import Fernet
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.utils import crypto, url_safety

pytestmark = pytest.mark.property

# A per-test @settings that keeps the loaded ``ci`` profile's example budget but
# tolerates the function-scoped ``monkeypatch`` fixture (set up once per @given
# test, not reset per example — exactly what we want for the stub install).
_FIXTURE_OK = settings(
    suppress_health_check=[
        HealthCheck.function_scoped_fixture,
        HealthCheck.too_slow,
    ]
)


# --------------------------------------------------------------------------- #
# Crypto — payloads and fixtures
# --------------------------------------------------------------------------- #
# Arbitrary unicode that stays utf-8 encodable (``codec="utf-8"`` excludes lone
# surrogates, which ``.encode("utf-8")`` could never serialize), plus the awkward
# fixed shapes the spec calls out: empty, NUL bytes, a ~10 kB blob, and ``None``.
_crypto_payloads = st.one_of(
    st.none(),
    st.just(""),
    st.just("\x00"),
    st.just("a\x00b\x00c"),
    st.just("\x00" * 64),
    st.just("A" * 10_240),  # ~10 kB
    st.just("🚀" * 3_000),  # ~12 kB multi-byte
    st.just("ключ\x00\ttab\nline мир 你好 🚀"),
    st.text(st.characters(codec="utf-8"), max_size=300),
)


@pytest.fixture
def configured_crypto(monkeypatch):
    """Install a real, freshly-keyed Fernet so the cipher branch is active — no
    dependency on the ambient ``TOKEN_ENCRYPTION_KEY``."""
    monkeypatch.setattr(crypto, "_fernet", Fernet(Fernet.generate_key()))
    return crypto


@pytest.fixture
def plaintext_crypto(monkeypatch):
    """Force the no-key fallback branch (``_get_fernet() -> None``)."""
    monkeypatch.setattr(crypto, "_get_fernet", lambda: None)
    return crypto


# --------------------------------------------------------------------------- #
# P25 — crypto round-trip
# --------------------------------------------------------------------------- #
@_FIXTURE_OK
@given(s=_crypto_payloads)
def test_encrypt_decrypt_round_trips_with_key(configured_crypto, s):
    enc = configured_crypto.encrypt_value(s)
    assert configured_crypto.decrypt_value(enc) == s


@_FIXTURE_OK
@given(s=_crypto_payloads)
def test_ciphertext_differs_from_plaintext_with_key(configured_crypto, s):
    enc = configured_crypto.encrypt_value(s)
    if s is None:
        assert enc is None
    else:
        # A real Fernet token is never equal to its cleartext.
        assert enc != s
        assert isinstance(enc, str)


@_FIXTURE_OK
@given(s=_crypto_payloads)
def test_plaintext_fallback_round_trips_and_passes_through(plaintext_crypto, s):
    enc = plaintext_crypto.encrypt_value(s)
    # No key configured → encryption is an identity pass-through in both directions.
    assert enc == s
    assert plaintext_crypto.decrypt_value(enc) == s


@_FIXTURE_OK
@given(s=_crypto_payloads)
def test_a_ciphertext_is_encrypted_like_any_other_value(configured_crypto, s):
    """A value that already decrypts under the key is no exception: it is wrapped again and reads back
    as itself. Passed through, whoever supplies a stored ciphertext as their own secret (a server's app
    secret, a token, an API key) would be handed its plaintext when the secret is sent back to them."""
    once = configured_crypto.encrypt_value(s)
    twice = configured_crypto.encrypt_value(once)
    if s is None:
        assert twice is None
        return
    assert twice != once
    assert configured_crypto.decrypt_value(twice) == once


# --------------------------------------------------------------------------- #
# URL safety — in-memory resolver + SSRF strategies
# --------------------------------------------------------------------------- #
_PUBLIC_IP = "93.184.216.34"  # stand-in public address for hostnames
_octet = st.integers(min_value=0, max_value=255)


def _fake_getaddrinfo(host, *args, **kwargs):
    """Deterministic, network-free stand-in for ``socket.getaddrinfo``.

    Mimics only what ``is_safe_url`` relies on:
      * an IP literal (v4/v6, incl. IPv4-mapped IPv6) resolves to itself,
      * an all-digit host is interpreted as a 32-bit IPv4 (``2130706433`` →
        ``127.0.0.1``) exactly as the libc resolver would,
      * any other hostname resolves to a fixed public address.
    """
    ip = _resolve(host)
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]


def _resolve(host: str) -> str:
    h = host.strip("[]")
    try:
        return str(ipaddress.ip_address(h))
    except ValueError:
        pass
    if h.isdigit():
        try:
            return str(ipaddress.ip_address(int(h)))
        except (ValueError, OverflowError):
            return _PUBLIC_IP
    return _PUBLIC_IP


@pytest.fixture
def stub_resolver(monkeypatch):
    monkeypatch.setattr(url_safety.socket, "getaddrinfo", _fake_getaddrinfo)
    return url_safety


@st.composite
def _private_ipv4(draw) -> str:
    """A dotted IPv4 inside one of the SSRF-blocked ranges."""
    kind = draw(
        st.sampled_from(
            ["loopback", "ten", "seventeen_two", "one_ninety_two", "link_local"]
        )
    )
    if kind == "loopback":
        return f"127.{draw(_octet)}.{draw(_octet)}.{draw(_octet)}"
    if kind == "ten":
        return f"10.{draw(_octet)}.{draw(_octet)}.{draw(_octet)}"
    if kind == "seventeen_two":
        return f"172.{draw(st.integers(16, 31))}.{draw(_octet)}.{draw(_octet)}"
    if kind == "one_ninety_two":
        return f"192.168.{draw(_octet)}.{draw(_octet)}"
    return f"169.254.{draw(_octet)}.{draw(_octet)}"  # link-local incl. metadata IP


_userinfo = st.sampled_from(
    ["evil.com", "admin", "user:pass", "a.b.c", "trusted.example.org"]
)


@st.composite
def _ssrf_urls(draw) -> str:
    """A URL whose host, in one of several disguises, resolves into a blocked range."""
    ip = draw(_private_ipv4())
    scheme = draw(st.sampled_from(["http", "https"]))
    form = draw(st.sampled_from(["plain", "userinfo", "decimal", "mapped6", "ipv6"]))
    if form == "plain":
        host = ip
    elif form == "userinfo":
        host = f"{draw(_userinfo)}@{ip}"
    elif form == "decimal":
        host = str(int(ipaddress.ip_address(ip)))
    elif form == "mapped6":
        host = f"[::ffff:{ip}]"
    else:  # a bare IPv6 loopback / link-local literal
        host = draw(st.sampled_from(["[::1]", "[::ffff:127.0.0.1]", "[fe80::1]"]))
    return f"{scheme}://{host}/path"


# Fixed forms the spec names explicitly, plus the hard-blocked hostnames.
_EXPLICIT_SSRF = [
    "http://evil.com@127.0.0.1/",
    "http://2130706433/",
    "http://[::ffff:169.254.169.254]/",
    "http://127.0.0.1/",
    "https://localhost/admin",
    "http://0.0.0.0:8080/",
    "http://[::1]/",
    "http://10.0.0.5/internal",
    "https://169.254.169.254/latest/meta-data/",
    "http://192.168.1.1/",
    "http://user@[::ffff:10.0.0.1]/",
    "http://3232235777/",  # decimal 192.168.1.1
]

_PUBLIC_URLS = [
    "http://example.com/",
    "https://cdn.example.org/asset.png",
    "http://8.8.8.8/",
    "https://1.1.1.1/dns-query",
    "http://93.184.216.34/index.html",
]


# --------------------------------------------------------------------------- #
# P26 (P0) — SSRF gate
# --------------------------------------------------------------------------- #
@_FIXTURE_OK
@given(u=_ssrf_urls())
def test_ssrf_forms_are_rejected(stub_resolver, u):
    result = stub_resolver.is_safe_url(u)
    assert result is False


@_FIXTURE_OK
@given(
    u=st.one_of(
        st.text(),
        st.text(st.characters()),
        st.text(st.characters(codec="utf-8"), max_size=200),
    )
)
def test_is_safe_url_never_raises(stub_resolver, u):
    result = stub_resolver.is_safe_url(u)
    assert isinstance(result, bool)


def test_explicit_ssrf_forms_are_rejected(stub_resolver):
    for u in _EXPLICIT_SSRF:
        assert stub_resolver.is_safe_url(u) is False, u


def test_public_urls_are_allowed(stub_resolver):
    # Guards the oracle: if the gate degraded to "always False", P26 would pass
    # vacuously. Genuine public hosts must still be accepted.
    for u in _PUBLIC_URLS:
        assert stub_resolver.is_safe_url(u) is True, u


@_FIXTURE_OK
@given(
    a=st.integers(1, 223),
    b=_octet,
    c=_octet,
    d=st.integers(1, 254),
    scheme=st.sampled_from(["http", "https"]),
)
def test_public_ipv4_literals_allowed(stub_resolver, a, b, c, d, scheme):
    ip = f"{a}.{b}.{c}.{d}"
    addr = ipaddress.ip_address(ip)
    # Only assert for addresses that really are public — skip anything the SSRF
    # rules legitimately block so this stays a clean "public ⇒ allowed" property.
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
    ):
        return
    assert stub_resolver.is_safe_url(f"{scheme}://{ip}/") is True
