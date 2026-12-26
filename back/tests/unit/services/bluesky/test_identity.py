"""AT-Protocol identity resolution (``app.services.bluesky.identity``).

Handle ↔ DID resolution is the front door to every Bluesky write path, and it is
where an attacker's crafted identity document first meets our HTTP client. Two
properties matter here and are tested accordingly: (1) resolution is
**bi-directional** — a DID must claim the handle that pointed at it, or the whole
resolution is rejected, so a hijacked handle cannot borrow another account's DID;
(2) the well-known fallback goes out through ``hardened_http`` (the SSRF guard),
never a bare client, and DNS-TXT success never issues HTTP at all.
"""

from __future__ import annotations

import types

import httpx
import pytest

from app.services.bluesky import identity
from tests.factories.bluesky_oauth import patch_public_dns


# ── is_valid_handle / is_valid_did (pure) ──────────────────────────────────────


@pytest.mark.parametrize(
    "handle,expected",
    [
        ("a.bsky.social", True),
        ("x.co", True),
        ("-bad.com", False),   # a label may not start with '-'
        ("nodot", False),      # a handle needs at least two labels
        ("", False),
        ("a" * 64 + ".com", False),  # a DNS label caps at 63 chars
    ],
)
def test_is_valid_handle_table(handle: str, expected: bool):
    assert identity.is_valid_handle(handle) is expected


@pytest.mark.parametrize(
    "did,expected",
    [
        ("did:plc:abc", True),
        ("did:web:x.com", True),
        ("did:", False),        # no method, no id
        ("notadid", False),
    ],
)
def test_is_valid_did_table(did: str, expected: bool):
    assert identity.is_valid_did(did) is expected


# ── handle_from_doc ────────────────────────────────────────────────────────────


def test_handle_from_doc_returns_the_at_uri_handle_ignoring_others():
    doc = {
        "alsoKnownAs": [
            "https://not-an-at-uri.example",
            "at://alice.bsky.social",
            "at://second.bsky.social",
        ]
    }
    # First valid at:// wins; the https entry is skipped, the second is not reached.
    assert identity.handle_from_doc(doc) == "alice.bsky.social"


def test_handle_from_doc_none_when_at_uri_value_is_not_a_valid_handle():
    assert identity.handle_from_doc({"alsoKnownAs": ["at://-nope"]}) is None


# ── pds_endpoint ───────────────────────────────────────────────────────────────


def test_pds_endpoint_strips_trailing_slash():
    doc = {
        "service": [
            {"id": "#atproto_pds", "serviceEndpoint": "https://pds.example.com/"}
        ]
    }
    assert identity.pds_endpoint(doc) == "https://pds.example.com"


def test_pds_endpoint_raises_when_no_pds_service():
    with pytest.raises(Exception):
        identity.pds_endpoint({"service": [{"id": "#other"}]})


# ── resolve_handle ─────────────────────────────────────────────────────────────


def test_resolve_handle_dns_txt_returns_did_without_any_http(monkeypatch, mock_http):
    """DNS TXT is the cheap, authoritative path — a hit must short-circuit before the
    well-known HTTPS fetch, so a valid handle never costs an outbound request."""
    rdata = types.SimpleNamespace(strings=[b"did=did:plc:fromdns"])
    monkeypatch.setattr("dns.resolver.resolve", lambda *a, **k: [rdata])

    assert identity.resolve_handle("alice.bsky.social") == "did:plc:fromdns"
    assert mock_http.calls.call_count == 0


def test_resolve_handle_falls_back_to_well_known_through_hardened_http(
    monkeypatch, mock_http
):
    """DNS miss ⇒ GET https://<handle>/.well-known/atproto-did through the SSRF-guarded
    session (the handle host is attacker-influenceable)."""
    monkeypatch.setattr(
        "dns.resolver.resolve", lambda *a, **k: (_ for _ in ()).throw(Exception("nxdomain"))
    )
    patch_public_dns(monkeypatch)
    route = mock_http.get(
        "https://alice.bsky.social/.well-known/atproto-did"
    ).mock(return_value=httpx.Response(200, text="did:plc:fromweb"))

    assert identity.resolve_handle("alice.bsky.social") == "did:plc:fromweb"
    assert route.called


def test_resolve_handle_returns_none_when_well_known_body_is_not_a_did(
    monkeypatch, mock_http
):
    monkeypatch.setattr(
        "dns.resolver.resolve", lambda *a, **k: (_ for _ in ()).throw(Exception("nxdomain"))
    )
    patch_public_dns(monkeypatch)
    mock_http.get("https://alice.bsky.social/.well-known/atproto-did").mock(
        return_value=httpx.Response(200, text="totally not a did")
    )

    assert identity.resolve_handle("alice.bsky.social") is None


# ── resolve_identity (bi-directional check) ────────────────────────────────────


def test_resolve_identity_rejects_did_whose_doc_handle_differs(monkeypatch):
    """Handle path: the DID document must claim the very handle we started from,
    otherwise a handle could be pointed at someone else's DID."""
    monkeypatch.setattr(identity, "resolve_handle", lambda h: "did:plc:target")
    monkeypatch.setattr(
        identity,
        "resolve_did",
        lambda d: {"alsoKnownAs": ["at://someone-else.bsky.social"]},
    )

    with pytest.raises(Exception, match="Handle did not match DID"):
        identity.resolve_identity("alice.bsky.social")


def test_resolve_identity_takes_a_handle_in_any_case(monkeypatch):
    doc = {"alsoKnownAs": ["at://alice.bsky.social"]}
    monkeypatch.setattr(identity, "resolve_handle", lambda h: "did:plc:alice")
    monkeypatch.setattr(identity, "resolve_did", lambda d: doc)

    assert identity.resolve_identity("Alice.bsky.social") == ("did:plc:alice", "Alice.bsky.social", doc)


def test_resolve_identity_rejects_did_that_does_not_resolve_back(monkeypatch):
    """DID path: the doc's handle must resolve back to the same DID, or the binding
    is one-directional (spoofable). Raises the 'bi-directionally' error."""
    monkeypatch.setattr(
        identity,
        "resolve_did",
        lambda d: {"alsoKnownAs": ["at://alice.bsky.social"]},
    )
    # The handle resolves to a *different* DID than the one we started with.
    monkeypatch.setattr(identity, "resolve_handle", lambda h: "did:plc:mismatch")

    with pytest.raises(Exception, match="bi-directionally"):
        identity.resolve_identity("did:plc:original")
