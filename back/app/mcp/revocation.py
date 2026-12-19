"""What happens when an already-rotated refresh token is presented again.

Split out of ``oauth_provider`` on the object boundary: that module is the OAuth
authorization server (clients, codes, tokens, minting), while these two
functions are one decision — *which record does a spent refresh token deserve* —
and they are the only place in the codebase that reads the request route to
answer it.

Both are synchronous: the async provider runs ``record_spent_refresh`` through
``anyio.to_thread.run_sync`` (repo convention), and ``is_revocation_request``
only reads a ContextVar.
"""

from __future__ import annotations

import logging

from app.mcp import grant_store

logger = logging.getLogger(__name__)


def is_revocation_request() -> bool:
    """Whether the request being served is RFC 7009 ``/revoke``.

    The SDK calls ``load_refresh_token`` from BOTH the token handler and the
    revocation handler, which need opposite verdicts on an already-rotated
    refresh token: at ``/token`` a replay (logged, ``refresh_reuse``), at
    ``/revoke`` a client handing back a credential it kept, which §2.2 answers
    with a quiet 200. Which route is being served is a FACT (fastmcp's
    ``RequestContextMiddleware`` is the mounted app's outermost, so every OAuth
    route has its request in context), so it is read, not guessed from the
    token. No request in context — a direct call in a test — reads as the token
    endpoint, the stricter of the two.
    """
    from fastmcp.server.dependencies import get_http_request

    try:
        return get_http_request().url.path.rstrip("/").endswith("/revoke")
    except Exception:  # noqa: BLE001 — no active request is not an error here
        return False


def record_spent_refresh(replayed: dict, *, revocation: bool) -> None:
    """One recorder for an already-rotated refresh token presented again.

    The grant dies either way — a stolen token gains nothing by asking at
    ``/revoke`` — but the RECORD differs. At ``/token`` it is a replay:
    ``refresh_reuse``, a ``denied`` row, a ``logger.error`` because somebody
    holds a credential they should not. At ``/revoke`` the same token is a
    client handing back what it kept, which RFC 7009 §2.2 answers with a quiet
    200: ``client_revoke``, an ``ok`` row, and no error to page us for a client
    behaving correctly. Sync — run on a worker thread.
    """
    reason = "client_revoke" if revocation else "refresh_reuse"
    grant_store.revoke_grant(replayed["grant_id"], reason)
    if not revocation:
        from app.mcp import telemetry_lifecycle

        telemetry_lifecycle.token_exchange_failed(
            grant_type="refresh_token", reason="refresh_reuse", client_id=replayed["client_id"]
        )
        logger.error(
            "MCP refresh token replayed; grant revoked",
            extra={
                "failure_kind": "mcp_refresh_reuse",
                "mcp_client_id": replayed["client_id"],
            },
        )
