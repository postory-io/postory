"""AT Protocol identity resolution (handle ↔ DID)."""

from __future__ import annotations

import re
from typing import Optional, Tuple

import dns.resolver

from app.services.bluesky.security import hardened_http

HANDLE_REGEX = (
    r"^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+"
    r"[a-zA-Z]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?$"
)
DID_REGEX = r"^did:[a-z]+:[a-zA-Z0-9._:%-]*[a-zA-Z0-9._-]$"


def is_valid_handle(handle: str) -> bool:
    return re.match(HANDLE_REGEX, handle) is not None


def is_valid_did(did: str) -> bool:
    return re.match(DID_REGEX, did) is not None


def handle_from_doc(doc: dict) -> Optional[str]:
    for aka in doc.get("alsoKnownAs", []):
        if aka.startswith("at://"):
            handle = aka[5:]
            if is_valid_handle(handle):
                return handle
    return None


def pds_endpoint(doc: dict) -> str:
    for svc in doc.get("service", []) or []:
        if svc.get("id") in ("#atproto_pds", "atproto_pds") or svc.get(
            "type"
        ) == "AtprotoPersonalDataServer":
            endpoint = svc.get("serviceEndpoint")
            if endpoint:
                return endpoint.rstrip("/")
    raise Exception("DID document missing PDS endpoint")


def resolve_handle(handle: str) -> Optional[str]:
    """Resolve handle → DID via DNS TXT, falling back to HTTPS well-known."""
    try:
        answers = dns.resolver.resolve(f"_atproto.{handle}", "TXT")
        for rdata in answers:
            txt = "".join(s.decode() if isinstance(s, bytes) else s for s in rdata.strings)
            if txt.startswith("did="):
                return txt[4:]
    except Exception:
        pass

    # Well-known fetch to an untrusted handle host: route through the hardened
    # session so it gets the same DNS-based private-IP rejection (SSRF guard).
    # follow_redirects stays False (hardened session default).
    try:
        with hardened_http.get_session() as sess:
            resp = sess.get(f"https://{handle}/.well-known/atproto-did", timeout=10)
        if resp.status_code == 200:
            did = resp.text.strip()
            if is_valid_did(did):
                return did
    except Exception:
        pass
    return None


def resolve_did(did: str) -> Optional[dict]:
    if did.startswith("did:plc:"):
        url = f"https://plc.directory/{did}"
        with hardened_http.get_session() as sess:
            resp = sess.get(url)
        if resp.status_code == 200:
            return resp.json()
        return None
    if did.startswith("did:web:"):
        host = did[len("did:web:") :].replace(":", "/").replace("%3A", ":")
        url = f"https://{host}/.well-known/did.json"
        with hardened_http.get_session() as sess:
            resp = sess.get(url)
        if resp.status_code == 200:
            return resp.json()
        return None
    return None


def resolve_identity(atid: str) -> Tuple[str, str, dict]:
    """Resolve handle or DID → (did, handle, did_doc) with bi-directional handle check."""
    if is_valid_handle(atid):
        handle = atid
        did = resolve_handle(handle)
        if not did:
            raise Exception("Failed to resolve handle: " + handle)
        doc = resolve_did(did)
        if not doc:
            raise Exception("Failed to resolve DID: " + did)
        doc_handle = handle_from_doc(doc)
        if not doc_handle or doc_handle.lower() != handle.lower():  # a handle has no case
            raise Exception("Handle did not match DID: " + handle)
        return did, handle, doc
    if is_valid_did(atid):
        did = atid
        doc = resolve_did(did)
        if not doc:
            raise Exception("Failed to resolve DID: " + did)
        handle = handle_from_doc(doc)
        if not handle:
            raise Exception("DID document missing handle: " + did)
        resolved = resolve_handle(handle)
        if resolved != did:
            raise Exception("Handle did not bi-directionally resolve to DID: " + handle)
        return did, handle, doc
    raise Exception("Not a valid handle or DID: " + atid)
