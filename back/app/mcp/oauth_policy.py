"""MCP callback and resource boundaries, including legacy persisted inputs."""
from __future__ import annotations

from urllib.parse import urlsplit

import jwt
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.config import settings

#: Where the MCP server is mounted — the public URL is ``<origin>/mcp``. It was
#: ``/api/mcp`` until 2026-09-13; that spelling is refused everywhere below
#: (clean cut — tokens bound to it fail, clients reconnect).
MCP_PATH = "/mcp"

#: Claude's directory address: the same server
#: at ``<origin>/mcp/claude``, which Claude's directory listing points at, serves
#: the catalog Claude's directory policy allows — no AI image or video tools
#: (``claude_catalog``). ``/mcp`` is the full catalog for every client, Claude's
#: custom connector included.
DIRECTORY_PATH = f"{MCP_PATH}/claude"

#: ASGI scope key the directory entry sets (``resource_paths``); read per request
#: by ``claude_catalog.directory_request``.
DIRECTORY_SCOPE_KEY = "postory.mcp_claude_directory"


def mcp_issuer() -> str:
    """Issuer follows the authorization server metadata URL."""
    return f"{settings.mcp_public_origin}{MCP_PATH}"


def mcp_resource() -> str:
    """Match the SDK resource for the app mounted at /mcp with path=/ ."""
    return f"{mcp_issuer()}/"


def mcp_resources() -> tuple[str, str]:
    """Both spellings of the ONE resource: ``/mcp/`` (canonical — what tokens
    are minted for) and ``/mcp`` (what the product page tells users to
    register). A client echoes whichever metadata document it discovered, so
    both must bind; see ``mcp/resource_paths.py``. Same origin, same issuer."""
    return (mcp_resource(), mcp_issuer())


def directory_resources() -> tuple[str, str]:
    """Both spellings of the directory address, ``/mcp/claude`` and ``/mcp/claude/``:
    accepted as the RFC 8707 ``resource`` a client sends. Its tokens are minted
    for the one MCP audience (``mcp_resource``): the address a request arrives
    at, not its token, picks the catalog."""
    base = f"{settings.mcp_public_origin}{DIRECTORY_PATH}"
    return (base, f"{base}/")


def valid_resource(resource: object) -> bool:
    # Older supported clients omit RFC 8707; omission selects our sole resource.
    return resource is None or resource in mcp_resources() or resource in directory_resources()


#: The two apps that receive the code on an address of their own scheme, so not https: Cursor (which Grok Bot's
#: connectors run on) and the Grok Bot app. A client that lists one among its callbacks was refused whole, since
#: every callback must pass. These two addresses only — no other scheme, host, path or query. A scheme sent in
#: capitals is the same address (RFC 3986 §3.1): the SDK lowercases it, and the code goes to the one listed here.
#: Another program on the machine can claim such a scheme; the code alone is useless to it, for the token exchange
#: needs the PKCE verifier (S256, required by the SDK). The consent page holds the same two
#: (front/src/lib/mcpCallback.ts).
NATIVE_CALLBACKS = frozenset({
    "cursor://anysphere.cursor-mcp/oauth/callback",
    "grokbot://mcp/oauth/callback",
})


def safe_callback(value: object) -> bool:
    """HTTPS, exact loopback HTTP, or one of ``NATIVE_CALLBACKS``; never normalize an unsafe raw URL."""
    if not isinstance(value, str) or not value or len(value) > 4096:
        return False
    if value in NATIVE_CALLBACKS:
        return True
    if any(ord(char) <= 32 or ord(char) == 127 for char in value):
        return False
    if "\\" in value or "#" in value:
        return False
    try:
        url = urlsplit(value)
        if not url.hostname or url.username is not None or url.password is not None:
            return False
        if url.port is not None and not 1 <= url.port <= 65535:
            return False
        if url.scheme == "https":
            return True
        # Literal loopback only; no alternate numeric IPs, no other native scheme.
        return url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
    except (ValueError, TypeError):
        return False


def safe_client(client) -> bool:
    return bool(client.redirect_uris) and all(safe_callback(str(uri)) for uri in client.redirect_uris)


def safe_transaction(txn: dict | None) -> bool:
    return bool(txn and safe_callback(txn.get("redirect_uri")) and valid_resource(txn.get("resource")))


def decode_mcp_token(token: str) -> dict:
    # The audience check is ours, not the library's: an
    # exact string in mcp_resources() — a list `aud` or any other value fails.
    payload = jwt.decode(
        token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm],
        issuer=mcp_issuer(), options={"verify_aud": False},
    )
    # Fail closed for old access tokens; their client must refresh/reconnect.
    if payload.get("aud") not in mcp_resources() or payload.get("iss") != mcp_issuer():
        raise jwt.InvalidTokenError("Invalid MCP resource binding")
    if not payload.get("exp"):
        raise jwt.InvalidTokenError("Missing MCP token expiration")
    return payload


def expired_mcp_claims(token: str) -> dict | None:
    """The claims of a correctly SIGNED, correctly bound MCP token whose only
    fault is its age — so an expiry rejection can name its user and grant in
    telemetry. Never an authorization input: the caller has already rejected."""
    try:
        claims = jwt.decode(
            token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm],
            issuer=mcp_issuer(), options={"verify_exp": False, "verify_aud": False},
        )
    except jwt.PyJWTError:
        return None
    return claims if claims.get("aud") in mcp_resources() else None


def code_rejection(payload: dict | None, client_id: str) -> str | None:
    """Why a presented authorization code cannot be exchanged (telemetry reason;
    the SDK answers every one of these with the same ``invalid_grant``)."""
    if payload is None:
        return "code_unknown_or_used"  # never issued, expired from Redis, or replayed
    if payload.get("client_id") != client_id:
        return "client_mismatch"
    if not safe_transaction(payload):
        return "unsafe_transaction"
    return None


class TokenResourceGuard:
    """The SDK ignores /token resource fields; validate before code consumption."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        body = await request.body()
        form = await request.form()
        resources = form.getlist("resource")
        if len(resources) > 1 or (resources and not valid_resource(resources[0])):
            return await JSONResponse(
                {"error": "invalid_target", "error_description": "Unsupported MCP resource"},
                status_code=400, headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
            )(scope, receive, send)
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        return await self.app(scope, replay, send)
