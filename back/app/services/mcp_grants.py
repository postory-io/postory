"""Settings → MCP: read and change what a connected AI app may do.

This is the user-facing half of the grant row that ``app/mcp/`` enforces. Two
things make it worth its own module rather than a few queries in the route:

1. **Every mutation is recorded.** Narrowing a connector's scopes or
   disconnecting it is a security action on the account, so it writes an
   ``mcp_audit_events`` row next to the rows the tools themselves write — the
   trail has to read as one story ("this app could publish, then on the 3rd it
   couldn't, then it was disconnected"), not as tool calls with a silent gap.
   ``audit.record`` writes the row only; each mutation also sends its own named
   Product analytics event (``mcp/telemetry_lifecycle.py``), never a tool-call event.
2. **A live-looking grant is not always live.** ``token_version`` is the user's
   version at consent time; a logout-everywhere, password reset or ban bumps the
   user and kills every grant without writing to a single grant row (see
   ``mcp/auth.py``). So the list reports ``status`` computed against the user's
   current version — a row that still has ``revoked_at IS NULL`` but a stale
   version is shown as revoked, because that is what the MCP surface does with
   it.

3. **A user may narrow a grant, never widen it past the DCR registration.**
   Every MCP call intersects the live grant with a ceiling taken from the
   client's registration (``mcp/auth.verify_postory_token``), so a scope
   written here applies to the connector's NEXT CALL in either direction — no
   re-consent, no waiting for its access token to expire. That is the point —
   and it means the bound is the client's registered ``scope`` read through
   ``scopes.connection_request``, not ``MCP_SCOPES``: what the app asked for,
   widened only by the rows the consent page offers alongside it.

The mutations take the request's ``Session`` (unlike ``mcp/grant_store.py``,
whose callers are the async OAuth provider and open their own) and **commit it
themselves**: ``api/deps.get_db`` yields and closes without committing, so a
bare ``flush`` would be rolled back at teardown while the audit row — written
through its own ``SessionLocal`` — survived, leaving the trail claiming a change
that never landed.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import NamedTuple, Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.mcp import audit, telemetry_lifecycle
from app.mcp.client_family import client_family
from app.mcp.scopes import (
    BASE_SCOPE,
    MCP_SCOPES,
    PREREQUISITES,
    REQUIRED_SCOPES,
    SCOPE_DATA,
    SCOPE_DRAFTS,
    SCOPE_IMPORT,
    SCOPE_PUBLISH,
    connection_request,
    drop_unmet,
)
from app.models.mcp_oauth import McpOAuthClient, McpOAuthGrant
from app.models.user import User

logger = logging.getLogger(__name__)

#: What the Settings list calls a grant. ``revoked`` covers both the explicit
#: revoke and the token_version mismatch described in the module docstring.
STATUS_ACTIVE = "active"
STATUS_REVOKED = "revoked"


def _not_found() -> HTTPException:
    # Reuses an existing server string on purpose (see
    # tests/unit/contract/test_server_strings.py): a grant the caller cannot see
    # and one that does not exist must be indistinguishable anyway.
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connection not found")


def normalize_scopes(scopes: list[str]) -> list[str]:
    """The scope list a PATCH may store, or raise ``ValueError``.

    Ordered by ``MCP_SCOPES`` so two requests that tick the same boxes produce
    the same row, deduplicated, and always containing the base scope — a grant
    without it is one the SDK's bearer middleware would reject on the next call,
    which is a broken connection rather than a narrow one. Unknown scopes are
    refused instead of dropped: silently storing less than the caller asked for
    is how a "permission saved" toast ends up lying.
    """
    requested = set(scopes)
    unknown = requested - set(MCP_SCOPES)
    if unknown:
        raise ValueError(f"Unknown scope: {', '.join(sorted(unknown))}")
    if BASE_SCOPE not in requested:
        raise ValueError(f"scopes must include {BASE_SCOPE}")
    return [scope for scope in MCP_SCOPES if scope in requested]


def _legacy_unmet(scope: str, before: list[str], wanted: list[str]) -> bool:
    """Whether an unmet scope is one this PATCH must NOT take away.

    ``drop_unmet`` is right for a pair of boxes the user controls (import needs
    data): unticking one unticks the other. It is wrong for the one pair whose
    prerequisite is a ``REQUIRED_SCOPES`` row — a grant made before
    "Postory drafts" became always-on holds publish without drafts, the user
    cannot re-tick drafts here (it is a reconnect), and dropping publish would
    also cancel that grant's queued deliveries
    (``publish/mcp_authorization.mcp_delivery_error`` needs read + publish, not
    drafts) as a side effect of unticking an unrelated box. So a scope the grant
    ALREADY held, whose only missing prerequisite is always-on, is kept exactly
    as it was; the card shows its "needs drafts" note.
    """
    missing = [req for req in PREREQUISITES.get(scope, ()) if req not in wanted]
    return (
        bool(missing)
        and scope in before
        and all(req in REQUIRED_SCOPES for req in missing)
    )


class _ClientFacts(NamedTuple):
    """What the DCR registration says about one client."""

    name: Optional[str]
    #: The scopes it registered for. ``None`` when the client row is gone —
    #: clients are swept independently of grants, so this is normal and must not
    #: be read as "registered for nothing".
    registered_scopes: Optional[list[str]]
    #: The app family the list groups by (``mcp/client_family``).
    family: str = "other"


def _client_facts(db: Session, client_ids: list[str]) -> dict[str, _ClientFacts]:
    """One query for the whole page, from the DCR registration blob."""
    if not client_ids:
        return {}
    rows = (
        db.query(McpOAuthClient.client_id, McpOAuthClient.client_data)
        .filter(McpOAuthClient.client_id.in_(client_ids))
        .all()
    )
    out: dict[str, _ClientFacts] = {}
    for client_id, client_data in rows:
        data = client_data if isinstance(client_data, dict) else {}
        name = data.get("client_name")
        scope = data.get("scope")
        out[client_id] = _ClientFacts(
            name=str(name)[:200] if name else None,
            # RFC 7591: a space-delimited string. `.split()` on any whitespace
            # is deliberately forgiving of a client that used tabs or newlines.
            # Read the way the OAuth provider reads it (`get_client`), so a
            # registration made before `postory:data` existed still offers it.
            registered_scopes=connection_request(str(scope).split()) if scope else None,
            family=client_family(data),
        )
    return out


def grantable_scopes(
    grant: McpOAuthGrant, facts: Optional[_ClientFacts]
) -> list[str]:
    """What this grant may be set to, in ``MCP_SCOPES`` order.

    The ceiling is the client's REGISTRATION, not the product's scope list: a
    grant's scopes decide what every call may do, so widening past what the app
    asked for would hand it authority it never requested and the user never saw
    at consent. ``connection_request`` is what "asked for" means — it adds the
    rows the consent page offers alongside a request, so an app registered for
    ``postory:read`` alone is still offered the publish and archive rows
    (``scopes.OFFER_WITH``), which is the box that was missing for every
    claude.ai connector registered.

    With the client row swept away there is no registration to read, so the only
    safe ceiling is what the grant already holds — narrowing stays possible,
    widening does not. ``BASE_SCOPE`` is always in the set: it is a prerequisite
    of the connection (``oauth_provider``) and every stored scope list must
    contain it, so leaving it out would make the row impossible to PATCH at all.

    ``SCOPE_DRAFTS`` is not a Settings choice in either direction: it stays in
    the set exactly when the grant already holds it (so a PATCH may keep it and
    ``update_grant_scopes`` refuses dropping it), and a grant made before drafts
    became always-on cannot gain a write permission from a checkbox — that is
    a reconnect, with the consent page in front of the user.
    """
    ceiling = set(
        facts.registered_scopes
        if facts is not None and facts.registered_scopes is not None
        else (grant.scopes or [])
    )
    ceiling.add(BASE_SCOPE)
    ceiling.discard(SCOPE_DRAFTS)
    if SCOPE_DRAFTS in (grant.scopes or []):
        ceiling.add(SCOPE_DRAFTS)
    return [scope for scope in MCP_SCOPES if scope in ceiling]


def x_handles(db: Session, user_id: UUID) -> list[str]:
    """The user's X, Threads and Bluesky handles, in connect order, for "which
    accounts can it reach" (the name predates, when drafts and
    publishing reached Threads and Bluesky; the field keeps it as a contract).

    A grant is per USER, never per account: every MCP read and write resolves
    the caller's connections on each call (``x_import_mcp.owned_connections``,
    the same walk and order), so an app reaches every account connected now
    and any connected later. Display only — nothing here limits a grant.

    A connection with no stored username is left out rather than shown as an
    id: the consent copy (``mcp.connect.reach``) ends in "and any … account
    you connect later", which still covers it. LinkedIn's "username" is the
    member's name.
    """
    from app.models.user import User
    from app.services.networks.registry import publish_platforms
    from app.services.x_import_mcp import owned_connections

    # The networks this user's apps publish to (a preview one for an admin or reviewer).
    platforms = set(publish_platforms(db.get(User, user_id)))
    return [
        conn.platform_username
        for conn in owned_connections(db, user_id)
        if conn.platform in platforms and conn.platform_username
    ]


def x_handles_for_user(user_id: UUID) -> list[str]:
    """``x_handles`` on its own short-lived session, for the async consent
    route, which has no request ``Session`` and runs this in a worker thread."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        return x_handles(db, user_id)
    finally:
        db.close()


def _row(
    grant: McpOAuthGrant,
    facts: Optional[_ClientFacts],
    user_version: int,
    *,
    handles: list[str],
    cancelled_schedules: int = 0,
    queued_schedules: int = 0,
    credentials_status: str = "active",
    older: Optional[bool] = None,
) -> dict:
    live = grant.revoked_at is None and (grant.token_version or 0) == user_version
    return {
        #: The user's X, Threads and Bluesky handles. Same list on every row — a
        #: grant reaches all of the user's accounts (``x_handles``) — carried per row so the PATCH
        #: and DELETE responses the card swaps in keep it.
        "x_handles": list(handles),
        #: How many queued deliveries this call unqueued. A read cancels
        #: nothing, so it is 0 everywhere except the revoke and the
        #: publish-scope drop that did the cancelling — the caller is told the
        #: number because the user has to be.
        "cancelled_schedules": cancelled_schedules,
        #: How many queued deliveries a publish-scope drop or a disconnect
        #: would cancel NOW (``publish/mcp_cancel.queued_counts``, the cancel's
        #: own filters), so the card names the number before it confirms.
        "queued_schedules": queued_schedules,
        "id": str(grant.id),
        "client_id": grant.client_id,
        "client_name": facts.name if facts else None,
        "app_family": facts.family if facts else "other",
        #: Superseded and idle (``services/mcp_grant_groups``); the list only.
        "older": older,
        #: The current vocabulary only: a scope stored before a product left the
        #: catalog is not shown, so the card's next PATCH (which re-sends the
        #: list) is never refused as ``Unknown scope``.
        "scopes": [scope for scope in (grant.scopes or []) if scope in MCP_SCOPES],
        #: What a PATCH on this row may contain — the UI offers a box only for
        #: these, because a box that can only 422 is worse than no box.
        "grantable_scopes": grantable_scopes(grant, facts),
        #: When the owner paused THIS app on its own (``services/mcp_grant_pause``).
        #: None = running. Independent of ``status``: a paused grant is still
        #: ``active`` — it holds its scopes and its tokens, and nothing about it
        #: needs reconnecting.
        "paused_at": grant.paused_at,
        "status": STATUS_ACTIVE if live else STATUS_REVOKED,
        "credentials_status": credentials_status if live else "reconnect_required",
        "created_at": grant.created_at,
        "last_used_at": grant.last_used_at,
        "last_used_tool": grant.last_used_tool,
    }


def list_grants(db: Session, user: User) -> list[dict]:
    """The connected AI apps, newest first. API keys are grants too, listed on
    their own tab (``services/api_keys``), never here."""
    grants = (
        db.query(McpOAuthGrant)
        .filter(
            McpOAuthGrant.user_id == user.id,
            McpOAuthGrant.revoked_at.is_(None),
            McpOAuthGrant.kind == "oauth",
        )
        .order_by(McpOAuthGrant.created_at.desc())
        .all()
    )
    facts = _client_facts(db, [g.client_id for g in grants])
    from app.mcp.connection_state import credential_states

    states = credential_states(db, grants)
    version = user.token_version or 0
    handles = x_handles(db, user.id) if grants else []
    from app.services.mcp_grant_groups import older_for

    older = older_for(db, grants)
    from app.services.publish.mcp_cancel import queued_counts

    queued = queued_counts(db, user.id, [g.id for g in grants])
    return [
        _row(g, facts.get(g.client_id), version, handles=handles,
             queued_schedules=queued[g.id],
             credentials_status=states[g.id], older=g.id in older) for g in grants
    ]


def _load_live_grant(db: Session, user: User, grant_id: UUID) -> McpOAuthGrant:
    grant = (
        db.query(McpOAuthGrant)
        .filter(
            McpOAuthGrant.id == grant_id,
            McpOAuthGrant.user_id == user.id,
            McpOAuthGrant.revoked_at.is_(None),
        )
        .first()
    )
    if grant is None:
        raise _not_found()
    return grant


def update_grant_scopes(
    db: Session, user: User, grant_id: UUID, scopes: list[str]
) -> dict:
    """Narrow one connector's permissions, or widen them back up to what it
    registered for.

    Both directions apply to the app's NEXT CALL, and a reduction also reaches
    already-queued MCP deliveries. Every call intersects this row with a
    ceiling taken from the client's DCR registration, never from the token's
    own ``scp`` snapshot (``mcp/auth.verify_postory_token``), so an addition
    needs neither a reconnect nor a token refresh. What may be stored here is
    still capped by that same registration (``grantable_scopes``), which is the
    one thing a checkbox cannot widen.
    """
    grant = _load_live_grant(db, user, grant_id)
    facts = _client_facts(db, [grant.client_id]).get(grant.client_id)
    before = list(grant.scopes or [])
    wanted = normalize_scopes(scopes)
    if SCOPE_DRAFTS in before and SCOPE_DRAFTS not in wanted:
        # The "Postory drafts" row is always on (`mcp/scopes.REQUIRED_SCOPES`):
        # a connection that cannot draft cannot publish either. Disconnecting
        # is the way to take it away.
        raise ValueError(
            "Draft access is always on for a connected app. "
            "Disconnect the app to remove it."
        )
    beyond = [s for s in wanted if s not in grantable_scopes(grant, facts)]
    if beyond:
        raise ValueError(
            f"This app did not ask for: {', '.join(beyond)}. "
            "Reconnect it to grant more."
        )
    # A scope whose prerequisite is not in the same list is DROPPED, not
    # refused: unlike an unknown scope or one past the registration's ceiling
    # (both 422 above), this is a combination the UI can produce by unticking
    # one box, and the honest answer is the row the response carries back —
    # `scopes` is what was stored, and the card re-renders from it. The card
    # unticks the dependent row itself, so this is the backstop for any other
    # caller.
    wanted = [
        scope for scope in wanted
        if scope in drop_unmet(wanted) or _legacy_unmet(scope, before, wanted)
    ]
    grant.scopes = wanted
    # Committed here, not left to the dependency: see the module docstring.
    db.commit()

    # Taking publish away has to reach the work the app already queued. The
    # per-call grant check covers a tool call, but a scheduled row is delivered
    # by our own Celery worker with no token in sight: the publisher re-checks
    # the grant (``schedule.mcp_delivery_allowed``) and skips the row, and this
    # cancels it up front so the user's calendar tells the truth immediately
    # instead of showing a queue that will silently skip.
    cancelled = 0
    if SCOPE_PUBLISH in before and SCOPE_PUBLISH not in wanted:
        from app.services.publish.mcp_cancel import (
            cancel_grant_deliveries, notify_cancelled,
        )

        # `reason="scope_removed"`, not the default "user": the app was NOT
        # disconnected, only its publish permission taken away, and the reason
        # is what the row's `last_error` shows the user
        # (`publish/mcp_cancel.REASONS`).
        result = cancel_grant_deliveries(db, user, grant.id, reason="scope_removed")
        cancelled = result.count
        notify_cancelled(db, grant.id, result.scheduled_ids)

    audit.record(
        user_id=user.id,
        grant_id=grant.id,
        client_id=grant.client_id,
        tool="grant.update_scopes",
        tool_class="SETTINGS",
        status="ok",
        args_summary=audit.summarize(
            scopes_before=len(before),
            scopes_after=len(grant.scopes),
            drafts=SCOPE_DRAFTS in grant.scopes,
            publish=SCOPE_PUBLISH in grant.scopes,
            data=SCOPE_DATA in grant.scopes,
            data_import=SCOPE_IMPORT in grant.scopes,
            cancelled_schedules=cancelled,
        ),
    )
    telemetry_lifecycle.scopes_updated(
        user_id=user.id, client_id=grant.client_id, grant_id=grant.id,
        before=before, after=list(grant.scopes), cancelled_schedules=cancelled,
    )
    from app.mcp.connection_state import credential_states
    from app.services.publish.mcp_cancel import queued_counts

    return _row(
        grant,
        facts,
        user.token_version or 0,
        handles=x_handles(db, user.id),
        cancelled_schedules=cancelled,
        queued_schedules=queued_counts(db, user.id, [grant.id])[grant.id],
        credentials_status=credential_states(db, [grant])[grant.id],
    )


def revoke_grant(db: Session, user: User, grant_id: UUID) -> dict:
    """Disconnect one AI app.

    Kills the whole grant, which is what the user means: the refresh-token
    rotation chain hangs off it (CASCADE), every access token minted under it
    fails its next per-call grant check, and the row stays as history.
    """
    grant = _load_live_grant(db, user, grant_id)
    facts = _client_facts(db, [grant.client_id]).get(grant.client_id)
    from app.mcp.grant_lifecycle import revoke_row, record_revoked

    # Serialize against consent/revoke; use the same atomic queue consequences.
    db.refresh(grant, with_for_update=True)
    transition = revoke_row(db, grant, "user")
    db.commit()
    record_revoked(db, transition)
    cancelled = transition["cancelled_schedules"] if transition else 0
    from app.mcp.connection_state import credential_states

    return _row(
        grant,
        facts,
        user.token_version or 0,
        handles=x_handles(db, user.id),
        cancelled_schedules=cancelled,
        credentials_status=credential_states(db, [grant])[grant.id],
    )


def set_access_paused(db: Session, user: User, paused: bool) -> bool:
    """The global "pause AI access" switch.

    One column on the user. While it is set every connector's tool calls are
    refused, reads included (``mcp/registry``, loaded by ``mcp/auth``), the write
    gate refuses in-process callers (``mcp/gates.require_writer``), and an
    AI-queued delivery whose time comes is skipped
    (``services/publish/mcp_authorization``). Nothing is revoked, so turning it
    off restores access. Returns the new state.
    """
    user.mcp_access_paused_at = datetime.now(timezone.utc) if paused else None
    db.commit()

    audit.record(
        user_id=user.id,
        tool="access.pause" if paused else "access.resume",
        tool_class="SETTINGS",
        status="ok",
        args_summary=audit.summarize(paused=paused),
    )
    telemetry_lifecycle.access_paused_changed(user_id=user.id, paused=paused)
    return user.mcp_access_paused_at is not None


def set_require_browser_approval(db: Session, user: User, required: bool) -> bool:
    """"Manually approve publishing & scheduling in Postory".

    On: ``preflight_publish`` returns an approval page for every delivery. Off:
    the agent asks in its chat. Only future preflights read it at mint time;
    a chat-approved token still unspent when this turns on is refused at
    consume (``mcp/publish_ops.verify_token``). Returns the new state.
    """
    user.mcp_require_browser_approval = bool(required)
    db.commit()

    audit.record(
        user_id=user.id,
        tool="approval.browser" if required else "approval.chat",
        tool_class="SETTINGS",
        status="ok",
        args_summary=audit.summarize(require_browser_approval=bool(required)),
    )
    telemetry_lifecycle.approval_mode_changed(
        user_id=user.id, require_browser_approval=bool(required)
    )
    return bool(user.mcp_require_browser_approval)
