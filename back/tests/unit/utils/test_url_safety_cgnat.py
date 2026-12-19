"""Carrier-grade NAT (100.64.0.0/10, RFC 6598) is not a public address.

``ipaddress`` counts it neither private nor global, so the shared guard that
webhooks, feeds and every link fetch go through let it pass. It is refused now,
as the private ranges are, also when written as an IPv4-mapped IPv6 address;
the Bluesky PDS guard reads the same predicate.
"""

from __future__ import annotations

import ipaddress

import pytest

from app.services.bluesky import security as bluesky_security
from app.utils import url_safety


@pytest.mark.parametrize("address", ["100.64.0.1", "100.100.100.200", "100.127.255.254", "::ffff:100.64.0.1"])
def test_cgnat_addresses_are_refused_as_private(address, monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda host: [address])

    assert url_safety.is_non_public_ip(ipaddress.ip_address(address))
    assert not url_safety.is_safe_url("https://hooks.example.com/in")
    with pytest.raises(url_safety.UnsafeUrlError) as refused:
        url_safety.assert_safe_url("https://feed.example.com/rss.xml")
    assert refused.value.private


@pytest.mark.parametrize("address", ["100.63.255.255", "100.128.0.1", "93.184.216.34"])
def test_neighbours_of_the_range_stay_public(address, monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda host: [address])

    assert url_safety.is_safe_url("https://hooks.example.com/in")


def test_the_bluesky_guard_blocks_cgnat_too(monkeypatch):
    monkeypatch.setattr(
        bluesky_security.socket, "getaddrinfo", lambda host, port: [(None, None, None, None, ("100.64.3.4", 0))]
    )

    assert bluesky_security._host_resolves_to_blocked_ip("pds.example.com")


# An IPv6 address that carries an IPv4 one is judged as that IPv4 address:
# IPv4-mapped, 6to4 (2002::/16, the IPv4 in bits 16-48) and NAT64 (64:ff9b::/96,
# the low 32 bits). Site-local fec0::/10 is never public.
@pytest.mark.parametrize(
    "address",
    [
        "2002:7f00:1::1",  # 6to4 of 127.0.0.1
        "2002:a9fe:a9fe::",  # 6to4 of 169.254.169.254
        "2002:0a00:0001::5",  # 6to4 of 10.0.0.1
        "64:ff9b::7f00:1",  # NAT64 of 127.0.0.1
        "64:ff9b::a9fe:a9fe",  # NAT64 of 169.254.169.254
        "64:ff9b::6440:1",  # NAT64 of 100.64.0.1
        "fec0::1",
        "feff:ffff::1",
    ],
)
def test_ipv6_forms_of_private_ipv4_and_site_local_are_refused(address, monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", lambda host: [address])

    assert url_safety.is_non_public_ip(ipaddress.ip_address(address))
    assert not url_safety.is_safe_url("https://hooks.example.com/in")


@pytest.mark.parametrize("address", ["2002:5db8:d822::1", "64:ff9b::5db8:d822"])
def test_ipv6_forms_of_a_public_ipv4_are_judged_by_it(address):
    # 93.184.216.34 inside 6to4 and NAT64.
    assert not url_safety.is_non_public_ip(ipaddress.ip_address(address))
