"""``UnsafeUrlError``: the guard's refusal as a type, with why.

A caller that shows the user a refusal decides by the type and its ``private``
flag, never by the message's words. It stays a ``ValueError`` so every
``except ValueError`` around the guard keeps working.
"""

from __future__ import annotations

import socket

import pytest

from app.utils import url_safety
from app.utils.url_safety import DnsPin, UnsafeUrlError, assert_safe_url

PUBLIC_IP = "93.184.216.34"


def _resolver(answers: dict[str, str]):
    def resolve(hostname: str) -> list[str]:
        if hostname not in answers:
            raise socket.gaierror("no such name")
        return [answers[hostname]]

    return resolve


@pytest.fixture()
def dns(monkeypatch):
    monkeypatch.setattr(url_safety, "_resolve", _resolver({
        "public.example": PUBLIC_IP,
        "intranet.example": "10.0.0.5",
        "metadata.example": "169.254.169.254",
        "127.0.0.2": "127.0.0.2",
    }))


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/x",
    "http://localhost/x",
    "http://127.0.0.2/x",
    "https://intranet.example/x",
    "http://metadata.example/latest",
])
def test_a_private_or_local_address_is_refused_as_private(dns, url):
    for check in (assert_safe_url, DnsPin().assert_safe):
        with pytest.raises(UnsafeUrlError) as caught:
            check(url)
        assert caught.value.private is True
        assert isinstance(caught.value, ValueError)


@pytest.mark.parametrize("url", [
    "ftp://public.example/x",
    "https:///nohost",
    "https://nope.example/x",
])
def test_a_bad_scheme_host_or_name_is_refused_but_not_as_private(dns, url):
    for check in (assert_safe_url, DnsPin().assert_safe):
        with pytest.raises(UnsafeUrlError) as caught:
            check(url)
        assert caught.value.private is False


def test_a_public_url_passes(dns):
    assert_safe_url("https://public.example/x")
    DnsPin().assert_safe("https://public.example/x")


def test_the_pinned_connect_refuses_a_private_host_as_private(dns):
    pin = DnsPin()
    for host in ("localhost", "intranet.example"):
        with pytest.raises(UnsafeUrlError) as caught:
            pin.address_for(host)
        assert caught.value.private is True
    assert pin.address_for("public.example") == PUBLIC_IP
