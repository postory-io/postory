"""Settings → AI apps: pause ONE connected app, and resume it.

The third thing a user can do to an app, between the two that already existed:

* **pause AI access** (``mcp_grants.set_access_paused``) stops every app at once
  — one column on the user, nothing revoked;
* **disconnect** (``mcp_grants.revoke_grant``) ends one app for good — the
  refresh chain dies with the grant and coming back is a fresh OAuth consent,
  so the app's setup is gone;
* **this**: stop one app and keep it. ``mcp_oauth_grants.paused_at`` is set, the
  scopes and the token chain are untouched, and resuming is one more PATCH with
  nothing to reconnect.

What a pause does, and where each half lives:

* every tool call is refused with ``app_paused`` before its body runs, reads
  included — ``mcp/registry``, off the snapshot ``mcp/auth`` loads per request,
  so it takes effect on the next call exactly as fast as the account-wide pause;
* an in-process write (approving a publish in the browser) is refused by
  ``mcp/gates.require_writer``;
* a delivery the app already queued is **skipped when its time comes**, not
  cancelled now — ``publish/mcp_authorization.grant_denial`` answers ``paused``
  for this exactly as it does for the account-wide switch, which is why nothing
  in ``tasks/publisher/`` needed a branch. Resuming before the row is due leaves
  it to go out normally.

A revoked grant is not pausable: ``_load_live_grant`` answers the same 404 as a
grant belonging to someone else, which is what every other per-grant route here
does — the two must stay indistinguishable anyway.

Commits its own session, for the reason ``services/mcp_grants`` states: the
audit row is written through its own ``SessionLocal`` and would otherwise
outlive a change that never landed.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.orm import Session

from app.mcp import audit, telemetry_lifecycle
from app.models.user import User
from app.services.mcp_grants import (
    _client_facts,
    _load_live_grant,
    _row,
    x_handles,
)


def set_grant_paused(
    db: Session, user: User, grant_id: UUID, paused: bool
) -> dict:
    """Pause or resume one connected AI app. Returns the grant row the card
    re-renders from, with its new ``paused_at``.

    **Idempotent on the stamp.** Pausing an app that is already paused KEEPS the
    original ``paused_at``: the card renders that stamp as "stopped since", so a
    second PATCH — a double click, a retry, a card that re-rendered from a stale
    row — must not silently move the date the user stopped this app. Resuming an
    app that is already running is the same no-op from the other side.
    """
    grant = _load_live_grant(db, user, grant_id)
    facts = _client_facts(db, [grant.client_id]).get(grant.client_id)
    was_paused = grant.paused_at is not None
    if paused != was_paused:
        grant.paused_at = datetime.now(timezone.utc) if paused else None
        db.commit()

    # Named like the two security actions beside it (``grant.update_scopes``,
    # ``access.pause``) so the Activity tab reads as one story: this app worked,
    # then on the 3rd the owner stopped it, then they let it back in.
    #
    # Recorded (and emitted) on a no-op too, which is what the account-wide
    # switch beside it does — ``mcp_grants.set_access_paused`` has no no-op
    # branch at all. The two controls have to tell the same story in the
    # Activity tab, and ``was_paused`` in the summary is what says whether this
    # call was the one that changed anything.
    audit.record(
        user_id=user.id,
        grant_id=grant.id,
        client_id=grant.client_id,
        tool="grant.pause" if paused else "grant.resume",
        tool_class="SETTINGS",
        status="ok",
        args_summary=audit.summarize(paused=paused, was_paused=was_paused),
    )
    telemetry_lifecycle.app_paused_changed(
        user_id=user.id,
        client_id=grant.client_id,
        grant_id=grant.id,
        paused=paused,
        client_name=facts.name if facts else None,
    )
    from app.mcp.connection_state import credential_states
    from app.services.publish.mcp_cancel import queued_counts

    return _row(
        grant,
        facts,
        user.token_version or 0,
        handles=x_handles(db, user.id),
        queued_schedules=queued_counts(db, user.id, [grant.id])[grant.id],
        credentials_status=credential_states(db, [grant])[grant.id],
    )
