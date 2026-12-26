"""Authoritative authorization at each MCP delivery boundary.

Queries scalar columns afresh: a worker's identity-map snapshot is never proof
that a grant is still live. Web deliveries retain their existing semantics.
"""
from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.mcp.registry import SCOPE_PUBLISH, SCOPE_READ
from app.models.mcp_oauth import McpOAuthGrant
from app.models.social_connection import SocialConnection
from app.models.user import BLOCKED_STATUSES, User
from app.services import cloud_copies
from app.services.networks.registry import publish_platforms
from app.services.posts.provenance import is_agent_write

#: A delivery refused because the owner paused AI access (and nothing else was
#: wrong). Raised as the 403 detail when a pause lands before or during a
#: publish, so the failure handlers can tell it from a revoke and never say
#: "reconnect your account" (``tasks/publisher/failures.py``).
#:
#: Does NOT name the account, for the same reason ``MCP_ACCESS_PAUSED_SKIPPED``
#: below does not: ``grant_denial`` answers ``"paused"`` for ONE paused app as
#: well as for the account-wide switch, so "your Postory account was paused"
#: would be simply false for a user whose other apps kept publishing.
MCP_ACCESS_PAUSED_ERROR = (
    "Stopped: AI access was paused before this post finished publishing."
)
#: The same refusal for a queued delivery whose time came while paused — it is
#: skipped, not retried, and resuming does not re-queue it.
MCP_ACCESS_PAUSED_SKIPPED = (
    "Skipped: AI access was paused when this post was due."
)
#: Everything else that makes this grant unfit to deliver: revoked, a token
#: version bumped under it, the scopes gone, the owner blocked or unverified, a
#: row whose approved settings are missing. One sentence on purpose — which of
#: them it was is the user's own audit trail, not the agent's business.
MCP_ACCESS_DENIED_ERROR = "AI app access revoked/paused"
#: The approved price no longer matches what the delivery would cost, so the
#: approval the user gave is not the approval being spent.
MCP_APPROVAL_STALE_ERROR = "Approved publishing cost changed. Request a new approval."

#: Why ``mcp_delivery_denial`` refuses a delivery — the code callers decide by;
#: the sentences above are only what the row and the user read.
DENIAL_PAUSED = "paused"
DENIAL_DENIED = "denied"
DENIAL_COST_CHANGED = "cost_changed"
_ERROR_BY_DENIAL = {
    DENIAL_PAUSED: MCP_ACCESS_PAUSED_ERROR,
    DENIAL_DENIED: MCP_ACCESS_DENIED_ERROR,
    DENIAL_COST_CHANGED: MCP_APPROVAL_STALE_ERROR,
}
#: The same sentences when a ``pst_`` key queued the delivery
#: (``mcp_client_names`` kind): it is no AI app, so the row names what it is.
#: Whole sentences, never pieces (``notify_mcp_schedule_skipped`` likewise).
_ERROR_BY_KIND = {
    "api_key": {
        DENIAL_PAUSED: "Stopped: API access was paused before this post finished publishing.",
        DENIAL_DENIED: "API key access revoked/paused",
        DENIAL_COST_CHANGED: MCP_APPROVAL_STALE_ERROR,
    },
}
_PAUSED_SKIPPED_BY_KIND = {
    "api_key": "Skipped: API access was paused when this post was due.",
}


def grant_client_kind(db: Session, grant_id) -> str | None:
    """``api_key`` when a key holds the grant; None for an
    AI app, no grant, or a grant that is gone. Never raises: it only words a row."""
    try:
        from app.services.mcp_client_names import client_identity_for_grant

        identity = client_identity_for_grant(db, grant_id)
    except Exception:  # noqa: BLE001
        return None
    kind = identity.kind if identity else None
    return kind if kind in _ERROR_BY_KIND else None


def delivery_grant(db: Session, row):
    """The grant a delivery goes out by: an AI app's or key's, or its owner's copy's. None for the owner's own."""
    return getattr(row, "mcp_grant_id", None) or cloud_copies.delivery_grant(db, row)


def paused_skipped_error(kind: str | None = None) -> str:
    """The skipped row's sentence for a pause, named by who queued it."""
    return _PAUSED_SKIPPED_BY_KIND.get(kind, MCP_ACCESS_PAUSED_SKIPPED)


def grant_allowed(db: Session, *, user_id, grant_id, token_version) -> bool:
    return grant_denial(
        db, user_id=user_id, grant_id=grant_id, token_version=token_version
    ) is None


def grant_denial(db: Session, *, user_id, grant_id, token_version) -> str | None:
    """``None`` when the grant may deliver; ``"paused"`` when a pause is the ONLY
    thing refusing it (resuming would restore it); ``"denied"`` for everything
    else, a pause on top of a revoke included.

    Either pause answers ``"paused"``: the account-wide switch
    (``users.mcp_access_paused_at``) or this one app's own
    (``mcp_oauth_grants.paused_at``). They are the same promise to the user —
    nothing is revoked, the queued row is skipped rather than retried, and the
    caller's wording must not say the app lost permission — so the publisher and
    the approvals service need no new branch."""
    if not (settings.mcp_writes_enabled and settings.mcp_publish_enabled):
        return "denied"
    if grant_id is None or token_version is None:
        return "denied"
    row = (
        db.query(
            McpOAuthGrant.scopes, McpOAuthGrant.revoked_at,
            McpOAuthGrant.token_version, User.token_version,
            User.mcp_access_paused_at, User.status,
            or_(User.is_email_verified, User.admitted_unconfirmed),
            McpOAuthGrant.paused_at,
        )
        .select_from(McpOAuthGrant)
        .join(User, User.id == McpOAuthGrant.user_id)
        .filter(McpOAuthGrant.id == grant_id, McpOAuthGrant.user_id == user_id)
        .first()
    )
    if row is None:
        return "denied"
    scopes, revoked, grant_ver, user_ver, paused, status, verified, app_paused = row
    otherwise_allowed = (
        revoked is None and verified
        and status not in BLOCKED_STATUSES
        and token_version == (grant_ver or 0) == (user_ver or 0)
        and {SCOPE_READ, SCOPE_PUBLISH}.issubset(scopes or [])
    )
    if not otherwise_allowed:
        return "denied"
    return "paused" if (paused is not None or app_paused is not None) else None


#: ``hold_grant``'s answer when ``skip_locked`` met the grant row held by a
#: writer (a revoke or a scope change in flight): ask again later.
GRANT_BUSY = "busy"


def hold_grant(db: Session, *, user_id, grant_id, skip_locked: bool = False) -> str | None:
    """Share-lock the grant's row to the end of the caller's transaction, then
    answer :func:`grant_denial` for it at its own token version (``None``,
    ``"paused"``, ``"denied"``) — or :data:`GRANT_BUSY` when ``skip_locked``
    and a writer holds the row.

    For a write that makes something this grant's (a repeat copy's plug or
    delivery rows): every grant-stop path takes the row
    first (``grant_lifecycle.revoke_row`` holds it FOR UPDATE through
    ``mcp_cancel.cancel_grant_deliveries``; a scope change updates it before
    its cancellation), so under this lock the write sees a revoke or scope
    removal already committed, or the stop waits and then sees the write.
    ``skip_locked`` for a caller already holding a post row a stop will
    update: it never waits there, so the two never deadlock."""
    held = (
        db.query(McpOAuthGrant.token_version)
        .filter(McpOAuthGrant.id == grant_id, McpOAuthGrant.user_id == user_id)
        .with_for_update(read=True, skip_locked=skip_locked)
        .first()
    )
    if held is None:
        if skip_locked and db.query(McpOAuthGrant.id).filter(
            McpOAuthGrant.id == grant_id, McpOAuthGrant.user_id == user_id,
        ).first() is not None:
            return GRANT_BUSY
        return DENIAL_DENIED
    return grant_denial(db, user_id=user_id, grant_id=grant_id, token_version=held.token_version or 0)


def grant_stopped(db: Session, *, user_id, grant_id) -> bool:
    """True when the grant is revoked or lacks the publish scope — the state a
    grant-stop path writes (``grant_lifecycle.revoke_row``, a scope change)
    before its cancellation (``mcp_cancel.cancel_grant_deliveries``). Read it
    under :func:`hold_grant`'s lock for a write that makes something the
    grant's: what a stop would undo is not written after it."""
    row = (
        db.query(McpOAuthGrant.revoked_at, McpOAuthGrant.scopes)
        .filter(McpOAuthGrant.id == grant_id, McpOAuthGrant.user_id == user_id)
        .first()
    )
    return row is None or row.revoked_at is not None or SCOPE_PUBLISH not in (row.scopes or [])


def is_mcp_delivery(row) -> bool:
    return row is not None and (
        is_agent_write(getattr(row, "created_via", None))
        or getattr(row, "mcp_grant_id", None) is not None
    )


def mcp_delivery_denial(db: Session, row) -> str | None:
    """``None`` when the row may deliver, else a ``DENIAL_*`` code."""
    from app.services.publish import added_comment

    if added_comment.is_open(row):
        return added_comment.denial(db, row)  # who added the comment, not who published the post
    if not is_mcp_delivery(row):
        return cloud_copies.delivery_denial(db, row)
    denied = DENIAL_DENIED
    if not isinstance(row.confirmed_settings, dict) or not row.resolved_parts:
        return denied
    if not {"community_id", "share_with_followers", "credits_per_delivery"}.issubset(row.confirmed_settings):
        return denied
    if hasattr(row, "scheduled_at") and row.parts_confirmed_at is None:
        return denied
    denial = grant_denial(db, user_id=row.user_id, grant_id=row.mcp_grant_id,
                          token_version=row.mcp_grant_token_version)
    if denial == "paused":
        return DENIAL_PAUSED
    if denial:
        return denied
    owner = db.query(User).filter(User.id == row.user_id).populate_existing().first()
    if owner is None:
        return denied
    connection = db.query(SocialConnection).filter(
        SocialConnection.id == row.social_connection_id,
        SocialConnection.user_id == row.user_id,
        # The platforms an AI app publishes to for this owner (``mcp.accounts.publish_platforms``):
        # a network in preview for an admin or app reviewer only.
        SocialConnection.platform.in_(publish_platforms(owner)),
    ).first()
    if connection is None or cloud_copies.network_stopped(db, row.mcp_grant_id, connection.platform):
        return denied
    from app.services.publish_credits import (
        approved_maximum, delivery_row_cost, legacy_accepted_delivery, publication_price, publish_cost,
    )

    settings = row.confirmed_settings
    if legacy_accepted_delivery(row):
        # A pre-transition prefix already went out at its approved price.
        # Grant/owner/scope checks above still apply to every continuation.
        try:
            delivery_row_cost(owner, row)
        except ValueError:
            return DENIAL_COST_CHANGED
        return None
    # What was approved is the most it may cost: cheaper since (a plan, a move to one) it
    # goes out at the lower price. The X posts a plan no longer holds are priced when the
    # delivery is reserved (``publish_credits.freeze_delivery_price``), against the same most.
    expected = (publish_cost(owner) if settings.get("pricing_version") == 0 else
        publication_price(owner, platform=connection.platform, parts=row.resolved_parts,
                          reply_to=settings.get("pricing_reply_to"))["credits_per_delivery"])
    try:
        if expected > approved_maximum(row):
            return DENIAL_COST_CHANGED
    except ValueError:
        return DENIAL_COST_CHANGED
    return None


def cost_changed_refusal(db: Session, row) -> HTTPException:
    """The refusal of a delivery that now costs more than its user approved."""
    from app.services import publish_failure_codes as failure_codes

    return failure_codes.with_failure_code(
        HTTPException(
            status_code=403,
            detail=denial_error(DENIAL_COST_CHANGED, grant_client_kind(db, getattr(row, "mcp_grant_id", None))),
        ),
        failure_codes.AI_APP_NOT_AUTHORIZED,
    )


def denial_error(denial: str | None, kind: str | None = None) -> str | None:
    """The sentence the row and the user read for a ``DENIAL_*`` code; ``kind``
    (``grant_client_kind``) names a key instead of an AI app."""
    return _ERROR_BY_KIND.get(kind, _ERROR_BY_DENIAL).get(denial)


def mcp_delivery_error(db: Session, row) -> str | None:
    """The sentence for ``mcp_delivery_denial``'s code, or None."""
    denial = mcp_delivery_denial(db, row)
    if denial is None:
        return None
    return denial_error(denial, grant_client_kind(db, delivery_grant(db, row)))


def mcp_delivery_allowed(db: Session, row) -> bool:
    return mcp_delivery_denial(db, row) is None


def require_mcp_delivery(db: Session, row) -> None:
    """Refuse an unfit AI-app delivery with a 403 that carries
    ``ai_app_not_authorized``: OUR OWN refusal — the X grant behind it is
    untouched — so the publisher reads the code and never routes it through
    its platform-auth branch (``tasks/publisher/failures.py``)."""
    from app.services import publish_failure_codes as failure_codes

    error = mcp_delivery_error(db, row)
    if error:
        raise failure_codes.with_failure_code(
            HTTPException(status_code=403, detail=error), failure_codes.AI_APP_NOT_AUTHORIZED
        )
