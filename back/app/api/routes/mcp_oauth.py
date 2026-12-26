"""Consent API for the MCP OAuth flow.

The browser lands on the frontend page ``/ai-apps/connect?txn=<id>`` (sent there
by ``PostoryOAuthProvider.authorize``). That page authenticates with the
normal login session and calls these routes: peek the parked request to
render the consent card, then approve/deny. Approval mints the single-use
authorization code bound to the AUTHENTICATED caller — nothing
client-supplied decides whose data the grant covers.

An ordinary APIRoute under ``/api/mcp/oauth``: the MCP server itself is mounted
at ``/mcp`` (moved off ``/api/mcp``), so no mount overlaps it.
"""

from __future__ import annotations

import secrets
from typing import Annotated, Optional

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, status
from mcp.server.auth.provider import construct_redirect_uri
from pydantic import BaseModel, Field

from app.api.deps import get_current_active_user
from app.mcp import grant_store, oauth_store, telemetry_lifecycle
from app.mcp.client_family import redirect_identity
from app.mcp.oauth_provider import mint_authorization_code
from app.mcp.oauth_policy import safe_transaction
from app.mcp.scopes import REQUIRED_SCOPES, drop_unmet
from app.middleware.rate_limit import limiter
from app.models.user import User
from app.services import mcp_grants

router = APIRouter(prefix="/mcp/oauth", tags=["mcp-oauth"])


class McpOAuthTxnInfo(BaseModel):
    client_name: Optional[str] = None
    scopes: list[str]
    is_admin: bool
    user_id: str
    email: str
    is_reconnect: bool = False
    queued_deliveries: int = 0
    #: The labels of the caller's accounts (``mcp_grants.x_handles``), connect
    #: order. The consent card names them so a
    #: user with several accounts knows the app reaches all of them (and any
    #: connected later) — a grant is per user, never per account. Display only.
    x_handles: list[str] = Field(default_factory=list)
    #: Where Allow sends the authorization code: the callback's host (ASCII).
    #: ``client_name`` is self-declared by an unauthenticated registration, so
    #: the card always names this host; the code goes to whoever controls it.
    redirect_host: Optional[str] = None
    #: A loopback callback: an app on the user's own computer.
    redirect_local: bool = False
    #: The host is a known AI app's and ``client_name`` names that same app.
    name_verified: bool = False
    #: The app asked for Claude's directory address (``/mcp/claude``): its narrower catalog.
    listing: bool = False


class McpOAuthConsentRequest(BaseModel):
    txn_id: str
    approve: bool
    expected_user_id: str | None = None
    #: The optional scopes the user ticked. ``REQUIRED_SCOPES`` (``postory:read``
    #: + ``postory:drafts``, the "Postory drafts" row) are not checkboxes and are
    #: granted whether or not they appear here; anything else is granted only if
    #: the client asked for it AND the user ticked it. Capped so the body cannot
    #: grow unbounded; unknown values are simply never matched.
    approved_scopes: list[str] = Field(default_factory=list, max_length=10)


class McpOAuthConsentResponse(BaseModel):
    redirect_url: str
    cancelled_schedules: int = 0


def _txn_failed(user: User, stage: str, txn: Optional[dict]) -> HTTPException:
    """``mcp_consent_failed`` with the reason, then the one uniform 404."""
    telemetry_lifecycle.consent_failed(
        user_id=user.id, stage=stage,
        reason="txn_missing_or_expired" if txn is None else "unsafe_transaction",
    )
    return _txn_gone()


def _txn_gone() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="This connection request is invalid or expired. Retry from your MCP client.",
    )


@router.get("/txn/{txn_id}", response_model=McpOAuthTxnInfo)
@limiter.limit("20/minute")
async def get_mcp_oauth_txn(
    request: Request,
    txn_id: str,
    current_user: Annotated[User, Depends(get_current_active_user)],
    view: bool = False,
) -> McpOAuthTxnInfo:
    """Peek (not consume) the parked authorize request for the consent card.

    ``view``: the consent card itself is asking — /welcome peeks too, only to
    name the waiting app, and that is no view of the card."""
    txn = await anyio.to_thread.run_sync(oauth_store.peek_txn, txn_id)
    if not safe_transaction(txn):
        raise _txn_failed(current_user, "view", txn)
    handles = await anyio.to_thread.run_sync(
        mcp_grants.x_handles_for_user, current_user.id
    )
    from app.mcp.connection_state import reconnect_preview

    reconnect, queued = await anyio.to_thread.run_sync(
        reconnect_preview, current_user.id, txn["client_id"],
    )
    if view:
        telemetry_lifecycle.consent_viewed(
            user_id=current_user.id, client_id=txn.get("client_id"),
            client_name=txn.get("client_name"), scopes=list(txn.get("scopes") or []),
        )
    host, local, verified = redirect_identity(txn.get("redirect_uri"), txn.get("client_name"))
    return McpOAuthTxnInfo(
        client_name=txn.get("client_name"),
        scopes=list(txn.get("scopes") or []),
        is_admin=bool(current_user.is_admin),
        user_id=str(current_user.id), email=current_user.email,
        is_reconnect=reconnect, queued_deliveries=queued,
        x_handles=handles,
        redirect_host=host, redirect_local=local, name_verified=verified,
        listing=bool(txn.get("listing")),
    )


@router.post("/consent", response_model=McpOAuthConsentResponse)
@limiter.limit("10/minute")
async def submit_mcp_oauth_consent(
    request: Request,
    body: McpOAuthConsentRequest,
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> McpOAuthConsentResponse:
    """Consume the transaction; approval mints the code for the caller."""
    if body.expected_user_id is not None and body.expected_user_id != str(current_user.id):
        # Another account signed in on this browser after the consent page
        # loaded: the person meets a reload, so count it.
        telemetry_lifecycle.consent_failed(
            user_id=current_user.id, stage="submit", reason="account_changed"
        )
        raise HTTPException(status_code=409, detail="Your Postory account changed. Reload this connection request.")
    txn = await anyio.to_thread.run_sync(oauth_store.consume_txn, body.txn_id)
    if not safe_transaction(txn):
        raise _txn_failed(current_user, "submit", txn)

    if not body.approve:
        telemetry_lifecycle.consent_decided(
            user_id=current_user.id, client_id=txn["client_id"],
            client_name=txn.get("client_name"), approved=False,
        )
        return McpOAuthConsentResponse(
            redirect_url=construct_redirect_uri(
                txn["redirect_uri"], error="access_denied", state=txn.get("state")
            )
        )

    # The grant IS the approval: it is what every later MCP call re-reads, what
    # Settings lists and what a revoke kills. Created before the code so a code
    # can never exist without one — and creating it here, for the AUTHENTICATED
    # caller, is what keeps the txn's contents from deciding whose data the
    # connector reaches. A second consent for the same client replaces the
    # earlier grant rather than adding one (grant_store.create_grant).
    #
    # The granted set is an INTERSECTION, computed here and nowhere else: it
    # cannot exceed what the client registered and asked for (`txn["scopes"]`,
    # which the SDK already validated against the client's registration), and
    # within that it is what the user ticked. `REQUIRED_SCOPES` are not
    # checkboxes — the connection is meaningless without them, and `authorize`
    # already refuses a request without `postory:read` and adds
    # `postory:drafts` to one that has it, so both are always in the txn.
    # Duplicates in the request cannot duplicate a grant scope, because the
    # comprehension walks the txn's set, not the user's.
    #
    # `drop_unmet` is the last word on the set: a user may tick "Get your
    # account data" and untick "Read your account data", and a grant holding
    # `postory:import` without `postory:data` is one where every import tool
    # answers `scope_required` (`registry.require_scope`). The consent page
    # unticks the dependent row itself; this is what makes the rule true for a
    # request that did not come from it.
    approved = set(body.approved_scopes)
    granted_scopes = drop_unmet(
        scope
        for scope in (txn.get("scopes") or [])
        if scope in REQUIRED_SCOPES or scope in approved
    )
    grant_id, is_reconnect, cancelled = await anyio.to_thread.run_sync(
        grant_store.create_grant_replacing_with_counts,
        current_user.id,
        txn["client_id"],
        granted_scopes,
        current_user.token_version or 0,
    )

    code = secrets.token_urlsafe(48)
    payload = mint_authorization_code(
        txn,
        current_user.id,
        current_user.token_version or 0,
        grant_id,
        granted_scopes,
    )
    await anyio.to_thread.run_sync(oauth_store.store_code, code, payload)
    telemetry_lifecycle.consent_decided(
        user_id=current_user.id, client_id=txn["client_id"], client_name=txn.get("client_name"),
        approved=True, granted_scopes=granted_scopes, is_reconnect=is_reconnect,
    )
    return McpOAuthConsentResponse(
        redirect_url=construct_redirect_uri(
            txn["redirect_uri"], code=code, state=txn.get("state")
        ),
        cancelled_schedules=cancelled,
    )
