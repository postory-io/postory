"""OAuth discovery of a user-named MCP server, every fetch through :mod:`outbound`.

MCP authorization: an unauthenticated ``initialize`` answers 401
with ``WWW-Authenticate: Bearer resource_metadata="…", scope="…"``. The
protected-resource metadata (RFC 9728) names the resource and its authorization
servers; the authorization-server metadata (RFC 8414, OpenID Connect discovery as
the fallback) names the endpoints. A server with no protected-resource metadata
(the 2025-03-26 revision) is its own authorization server at its origin.

What we refuse, before any registration: an authorization server that offers no
PKCE S256, one that offers neither a client-ID metadata document nor dynamic
registration, metadata whose ``issuer`` is not the server we asked, a
``resource`` that does not cover the server URL, and endpoints that are not
https. Every URL is fetched through the pinned layer, so a metadata document
that points inward is refused there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from app.services.tool_connectors import mcp_client, outbound
from app.services.tool_connectors.errors import AUTH_UNSUPPORTED, RESOURCE_MISMATCH, ToolConnectorError

_PARAM = re.compile(r'([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^\s,]+))')


@dataclass(frozen=True)
class AuthPlan:
    """Everything the OAuth start needs, all of it non-secret."""

    server_url: str
    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    revocation_endpoint: str | None
    cimd_supported: bool
    iss_parameter: bool
    token_auth_methods: tuple[str, ...]
    scopes: tuple[str, ...] = field(default_factory=tuple)


def challenge_params(header: str) -> dict[str, str]:
    """The auth-params of a ``WWW-Authenticate`` challenge (lower-cased names)."""
    return {m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3)) for m in _PARAM.finditer(header or "")}


def _strip(url: str) -> str:
    return url.rstrip("/")


def resource_covers(resource: str, server_url: str) -> bool:
    """RFC 8707/9728 as the MCP SDK reads it: same origin, and the server's path
    is the resource's path or below it."""
    try:
        r, s = urlsplit(resource), urlsplit(server_url)
        if (r.scheme, (r.hostname or "").lower(), r.port or 443) != (s.scheme, (s.hostname or "").lower(), s.port or 443):
            return False
    except ValueError:  # a bad port
        return False
    rp, sp = r.path.rstrip("/"), s.path.rstrip("/")
    return sp == rp or sp.startswith(rp + "/")


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def prm_candidates(server_url: str, resource_metadata: str | None) -> list[str]:
    """Where the protected-resource metadata may be: the challenge's URL, else
    the path-suffixed well-known, then the root one."""
    if resource_metadata:
        return [resource_metadata]
    parts = urlsplit(server_url)
    path = parts.path.rstrip("/")
    root = f"{_origin(server_url)}/.well-known/oauth-protected-resource"
    return [f"{root}{path}", root] if path else [root]


def as_candidates(issuer: str) -> list[str]:
    """RFC 8414 §3.1 with the OpenID Connect fallbacks, path-aware."""
    parts = urlsplit(issuer)
    origin = _origin(issuer)
    path = parts.path.rstrip("/")
    if not path:
        return [f"{origin}/.well-known/oauth-authorization-server", f"{origin}/.well-known/openid-configuration"]
    return [
        f"{origin}/.well-known/oauth-authorization-server{path}",
        f"{origin}/.well-known/openid-configuration{path}",
        f"{origin}{path}/.well-known/openid-configuration",
    ]


async def _json_doc(url: str) -> dict | None:
    """GET a metadata document: a JSON object on 200, else None. Refusals raise."""
    response = await outbound.request("GET", url, headers={"Accept": "application/json"})
    if response.status != 200:
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


async def protected_resource(server_url: str, resource_metadata: str | None) -> dict | None:
    for url in prm_candidates(server_url, resource_metadata):
        doc = await _json_doc(url)
        if doc is not None and isinstance(doc.get("resource"), str):
            return doc
    return None


async def authorization_server(issuer: str) -> dict:
    for url in as_candidates(issuer):
        doc = await _json_doc(url)
        if doc is None:
            continue
        if _strip(str(doc.get("issuer") or "")) != _strip(issuer):
            raise ToolConnectorError(AUTH_UNSUPPORTED, "The server's sign-in metadata names another issuer.")
        return doc
    raise ToolConnectorError(AUTH_UNSUPPORTED, "The server publishes no sign-in metadata.")


def _https(url: object) -> str | None:
    if not isinstance(url, str):
        return None
    try:
        outbound.check_url(url)
    except outbound.OutboundRefused:
        return None
    return url


def plan_from(server_url: str, resource: str, issuer: str, meta: dict, scopes: tuple[str, ...]) -> AuthPlan:
    """Validate authorization-server metadata into an :class:`AuthPlan`."""
    methods = meta.get("code_challenge_methods_supported") or []
    if "S256" not in methods:
        raise ToolConnectorError(AUTH_UNSUPPORTED, "The server does not support PKCE (S256).")
    response_types = meta.get("response_types_supported")
    if isinstance(response_types, list) and response_types and "code" not in response_types:
        raise ToolConnectorError(AUTH_UNSUPPORTED, "The server does not offer the authorization code flow.")
    authorize, token = _https(meta.get("authorization_endpoint")), _https(meta.get("token_endpoint"))
    if not authorize or not token:
        raise ToolConnectorError(AUTH_UNSUPPORTED, "The server's sign-in endpoints are not https.")
    registration = _https(meta.get("registration_endpoint"))
    cimd = meta.get("client_id_metadata_document_supported") is True
    if not registration and not cimd:
        raise ToolConnectorError(AUTH_UNSUPPORTED, "The server offers no way for Postory to register.")
    auth_methods = meta.get("token_endpoint_auth_methods_supported")
    return AuthPlan(
        server_url=server_url,
        resource=resource,
        issuer=str(meta.get("issuer") or issuer),
        authorization_endpoint=authorize,
        token_endpoint=token,
        registration_endpoint=registration,
        revocation_endpoint=_https(meta.get("revocation_endpoint")),
        cimd_supported=cimd,
        iss_parameter=meta.get("authorization_response_iss_parameter_supported") is True,
        token_auth_methods=tuple(m for m in auth_methods if isinstance(m, str)) if isinstance(auth_methods, list) else (),
        scopes=scopes,
    )


async def discover(server_url: str) -> AuthPlan | None:
    """The server's OAuth plan, or ``None`` when it answers ``initialize`` with no
    credentials at all (a public server)."""
    try:
        await mcp_client.probe(server_url)
        return None
    except mcp_client.McpAuthRequired as exc:
        challenge = challenge_params(exc.www_authenticate)
    except mcp_client.McpServerError:
        # Some servers refuse a bare initialize with 400/405 instead of 401: try
        # the well-known documents anyway before giving up.
        challenge = {}
    prm = await protected_resource(server_url, challenge.get("resource_metadata"))
    if prm is not None:
        resource = prm["resource"]
        if not resource_covers(resource, server_url):
            raise ToolConnectorError(RESOURCE_MISMATCH, "The server's metadata names another resource.")
        servers = [s for s in (prm.get("authorization_servers") or []) if isinstance(s, str)]
        if not servers:
            raise ToolConnectorError(AUTH_UNSUPPORTED, "The server names no sign-in server.")
        issuer = servers[0]
        scope_list = prm.get("scopes_supported") if isinstance(prm.get("scopes_supported"), list) else []
    else:
        resource, issuer, scope_list = server_url, _origin(server_url), []
    if challenge.get("scope"):
        scopes = tuple(challenge["scope"].split())
    else:
        scopes = tuple(s for s in scope_list if isinstance(s, str))
    if _https(issuer) is None:
        raise ToolConnectorError(AUTH_UNSUPPORTED, "The server's sign-in server is not https.")
    meta = await authorization_server(issuer)
    return plan_from(server_url, resource, issuer, meta, scopes)
