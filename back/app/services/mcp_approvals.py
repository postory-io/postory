"""Human decisions on immutable delivery previews. Never an MCP tool.

Normal API authentication rejects purpose-confined MCP tokens before this runs.
Owner binding here is unconditional, including admins. The Redis CAS is the
single approval state transition; granting permission cannot update a preview.
"""
from fastapi import HTTPException

from app.mcp import confirm_store, telemetry_lifecycle as lifecycle
from app.mcp.errors import McpFailure
from app.mcp.gates import require_publisher
from app.mcp.publish_ops import post_and_target, reconfirm
from app.services.publish.mcp_authorization import grant_allowed
from app.services.mcp_client_names import identity_fields
from app.services.publish.notify import client_identity_for_grant, client_name_for_grant


def _reconfirm(db, caller, user, entry: dict) -> None:
    """One delivery still matches what the user is looking at, or raises."""
    from uuid import UUID

    post, target = post_and_target(
        db, caller, user, UUID(entry["post_id"]), UUID(entry["connection_id"])
    )
    reconfirm(db, user, post, target, entry)


def _load(db, user, proposal_id):
    from types import SimpleNamespace
    from uuid import UUID

    loaded = confirm_store.load_proposal(proposal_id)
    if loaded is None:
        return None, {"state": "expired"}
    payload = loaded[2]
    if payload.get("user_id") != str(user.id):
        raise HTTPException(status_code=404, detail="Post not found")
    body = {key: payload.get(key) for key in ("state", "expires_at", "preview", "cost")}
    # Which app is asking. Computed only AFTER the owner check above — it is a
    # DB read keyed by the proposal's own grant, and a foreign proposal must
    # answer 404 without anything about it being looked up. The helper caps the
    # self-declared name at 60 characters and never raises.
    grant_id = payload.get("grant_id")
    try:
        grant_uuid = UUID(grant_id) if grant_id else None
    except (AttributeError, TypeError, ValueError):  # a payload we did not write
        grant_uuid = None
    body["client_name"] = client_name_for_grant(db, grant_uuid)
    # The kind and bare name too: a ``pst_`` key is no AI app, and the
    # page words its prefix per locale (as ``notify_mcp_publish``'s row does).
    body.update(identity_fields(client_identity_for_grant(db, grant_uuid)))
    # A reply batch (`answer_replies`) carries one preview per reply; the page
    # lists them under one decision. The only batch left.
    bulk = payload.get("kind") == confirm_store.KIND_REPLIES
    if bulk:
        body["items"] = [entry.get("preview") for entry in payload.get("items") or []]
        # Forwarded EXPLICITLY. `body` above is an allowlist, so a field added
        # to `McpApprovalResponse` alone never reaches the browser — the page
        # would render every reply as a publish-now delivery and the sentence
        # that says the rest follow a minute apart would silently never appear.
        body["spacing_seconds"] = payload.get("spacing_seconds")
    # Unlimited balances from older plans are infinity internally; HTTP JSON
    # represents them as null, never a non-standard Infinity number.
    from math import isfinite
    if isinstance(body.get("cost"), dict):
        body["cost"] = {key: None if isinstance(value, float) and not isfinite(value) else value
                        for key, value in body["cost"].items()}
    if not grant_allowed(
        db, user_id=user.id, grant_id=payload.get("grant_id"),
        token_version=payload.get("grant_token_version"),
    ):
        return None, {**body, "state": "revoked"}
    if body["state"] != "pending":
        return loaded, body
    caller = SimpleNamespace(user_id=user.id, grant_id=UUID(payload["grant_id"]))
    try:
        require_publisher(db, caller)
        # Every item of a batch is re-checked: one changed draft changes what
        # the single Approve would approve.
        for entry in (payload.get("items") or []) if bulk else [payload]:
            _reconfirm(db, caller, user, entry)
    except (McpFailure, HTTPException, ValueError, KeyError):
        return None, {**body, "state": "changed"}
    return loaded, body


def _settle_notification(db, user, proposal_id, state) -> None:
    """Clear the "an AI app is waiting" bell row once it stops being true.

    Approved, denied, or opened dead (expired / consumed / revoked / changed):
    in every one of those the row points at a decision nobody can make any more.
    Strictly AFTER ``_load`` — a proposal that is not this user's raises 404
    there and nothing here ever runs for it. Never raises.
    """
    if state == "pending":
        return
    from app.services.publish.approval_notify import mark_approval_seen

    mark_approval_seen(db, user_id=user.id, proposal_id=proposal_id)


def get_approval(db, user, proposal_id):
    loaded, body = _load(db, user, proposal_id)
    _settle_notification(db, user, proposal_id, body.get("state"))
    lifecycle.approval_seen(user_id=user.id, state=body.get("state"), payload=_payload(loaded))
    return body


def decide_approval(db, user, proposal_id, *, allow):
    loaded, body = _decide(db, user, proposal_id, allow=allow)
    _settle_notification(db, user, proposal_id, body.get("state"))
    lifecycle.approval_seen(
        user_id=user.id, state=body.get("state"), payload=_payload(loaded), allow=allow
    )
    return body


def list_pending(db, user) -> dict:
    """Everything of this user's that is still waiting on them, no post text.

    The AI-apps page polls this. The per-user index (``confirm_store``) only
    supplies CANDIDATE ids: each one is re-loaded through ``_load``, which is
    the same owner check, grant check and re-confirmation the approval page
    itself runs — so an index entry can never surface someone else's proposal,
    a revoked grant's, or one whose draft moved under it.
    """
    from app.services.publish.approval_notify import describe

    items = []
    for proposal_id in confirm_store.pending_proposal_ids(user.id):
        try:
            loaded, body = _load(db, user, proposal_id)
        except HTTPException:
            continue
        if loaded is None or body.get("state") != "pending":
            continue
        items.append({
            "proposal_id": proposal_id,
            "client_name": body.get("client_name"),
            "client_kind": body.get("client_kind"),
            "client_label": body.get("client_label"),
            **describe(loaded[2]),
        })
    return {"items": items}


def _payload(loaded):
    return loaded[2] if loaded is not None else None


def _decide(db, user, proposal_id, *, allow):
    loaded, body = _load(db, user, proposal_id)
    if loaded is None or body["state"] != "pending":
        return loaded, body
    if confirm_store.decide(loaded, allow=allow):
        return loaded, {**body, "state": "approved" if allow else "denied"}
    # Concurrent decision/consumption or TTL expiry: report the winning state.
    return _load(db, user, proposal_id)
