"""Telling the user an AI app is WAITING for them — before anything happens.

``notify.py`` announces what an AI app already did. This module is the other
half of that contract, and it exists because "approve in the browser"
(``users.mcp_require_browser_approval``) had a silent hole: ``preflight_publish``
minted a proposal and handed the agent an ``approval_url``, and if the user had
walked away from the chat, nothing in Postory ever said so. The proposal expired
in ten minutes and the post they asked for was never published.

One type, ``mcp_approval_pending``, mirrored to Telegram like every other
notification and deliberately **not** emailed: it is worth an interrupt for ten
minutes and worthless after that, which is the wrong shape for a letter.

Three rules the code below is built around:

* **Never the post text.** The bell and the Telegram mirror are not preview
  surfaces — the preview lives behind the login, on the approval page. The row
  carries what (a publish now / N replies), which account, and the link;
  nothing an agent wrote. Schedules and delivery batches no longer ask;
  rows of those kinds already stored still render
  (the front's ``notificationCopy`` keeps them).
* **One row per waiting thing, never one per preflight.** Agents re-run
  ``preflight_publish`` while they wait, and each run mints a fresh proposal. An
  unread row with the same ``dedup_key`` is updated in place — new link, new
  expiry, no second Telegram message. A row the user has already READ means the
  previous proposal is settled, so a new one is a genuinely new interrupt: that
  row is cleared and re-inserted, which does ping.
* **Never raises.** A notification failure must never fail a preflight the user
  is waiting on. Every entry point here swallows and logs.

``mark_approval_seen`` is the other end: the row stops being actionable the
moment the proposal is approved, denied, or opened dead (``mcp_approvals``).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.services.publish.notify import client_identity_for_grant, client_name_for_grant

logger = logging.getLogger(__name__)

#: New in ``contracts/notification_types.json``; registered in the three dicts
#: of ``app/tasks/telegram_message.py`` and rendered by the bell.
TYPE_APPROVAL_PENDING = "mcp_approval_pending"

#: Same path the agent was handed, so the bell, the Telegram button and the
#: agent's own link all land on one page. Same-origin, as every stored ``cta``
#: must be (``telegram_send._stored_cta_path``).
_APPROVAL_CTA = "/ai-apps/approve?proposal={proposal_id}"

#: One delivery is one post to one account: a second account, or a second post,
#: is a separate thing waiting and gets its own row.
_DELIVERY_KEY = "approval:{post_id}:{connection_id}"
#: One `answer_replies` batch (`mcp/reply_publish_ops.py`), per app: a batch
#: approves as one decision, so an agent that re-previews it replaces its own
#: row rather than stacking rows.
_REPLIES_KEY = "approval:replies:{grant_id}"


def dedup_key_for(record: dict) -> str:
    """The key that decides "same waiting thing" for a minted proposal."""
    if record.get("kind") == "replies":
        # Without this branch a reply record — which carries no `post_id` and
        # no `connection_id` — fell through to `approval:None:None`, so every
        # reply batch of every app deduped against every other.
        return _REPLIES_KEY.format(grant_id=record.get("grant_id"))
    return _DELIVERY_KEY.format(
        post_id=record.get("post_id"), connection_id=record.get("connection_id")
    )


def describe(record: dict) -> dict:
    """The third-party-safe summary of a proposal: no post text, ever.

    One reader for two surfaces — the notification below and
    ``GET /api/mcp/approvals`` — so the bell and the AI-apps page can never
    disagree about what a proposal is.
    """
    if record.get("kind") == "replies":
        # `replies` reads as `bulk` on the wire on purpose: it is one decision
        # over N previews, which is exactly what `McpPendingApproval.kind`'s
        # `bulk` means — so the bell, the AI-apps list and the approval page
        # need no new literal between them.
        entries = list(record.get("items") or [])
        kind = "bulk"
    else:
        entries = [record]
        kind = "publish"
    from app.mcp.default_account import label_for

    handle, account_label = None, None
    for entry in entries:
        account = ((entry or {}).get("preview") or {}).get("account") or {}
        account_label = account_label or label_for(
            account.get("platform"), account.get("handle"), account.get("display_name"))
        if account.get("handle"):
            handle = str(account["handle"])[:60]
            break
    return {
        "kind": kind,
        "count": len(entries),
        # The bell's: it adds the network's own prefix.
        "account_handle": handle,
        # The AI-apps page's: "@handle · X", "My Server · Discord".
        "account_label": account_label,
        "expires_at": record.get("expires_at"),
    }


def _account_platform(record: dict) -> Optional[str]:
    """The target account's platform (``x`` | ``threads`` | ``bluesky`` | ``linkedin``), from
    the same preview entry ``describe`` reads the handle from; None when the
    proposal carries none (minted before previews sent it)."""
    entries = list(record.get("items") or []) if record.get("kind") == "replies" else [record]
    for entry in entries:
        account = ((entry or {}).get("preview") or {}).get("account") or {}
        if account.get("handle"):
            platform = account.get("platform")
            from app.services.networks.registry import PROVIDERS

            return platform if platform in PROVIDERS else None
    return None


def _title(client_name: Optional[str]) -> str:
    return (
        f"{client_name} is waiting for your approval"
        if client_name
        else "An AI app is waiting for your approval"
    )


def _body(summary: dict, *, replies: bool = False, prefix: str = "@") -> str:
    who = f"{prefix}{summary['account_handle']}" if summary.get("account_handle") else "your account"
    if replies:
        # `describe()` flattened the raw `replies` kind to the wire `bulk`
        # (and must keep doing so), so the body is the ONLY place the user
        # can be told these two waiting things apart — a delivery batch and a
        # reply batch read byte-identically on the bell otherwise. Three
        # things differ from the bulk copy: replies, not posts; `from` the
        # user's account, not `to` it (a reply goes out from them, at someone
        # else's post); and nothing is *scheduled* — the first is sent on
        # approval and the rest are queued a spacing apart
        # (`mcp/reply_publish_ops.SPACING_NOTE`, the same fact said to the
        # agent).
        #
        # Both sentences are written out whole, never assembled from a `noun`
        # and a `cadence` variable: `tests/unit/contract/test_server_strings.py`
        # AST-scans the literals, so a body built from pieces registers as
        # "{} {}" and stops being frozen copy (`backend-change.md` step 7).
        if summary["count"] == 1:
            return (
                f"Waiting to send 1 reply from {who}. "
                "Nothing is sent until you approve it in Postory; then it goes out right away."
            )
        return (
            f"Waiting to send {summary['count']} replies from {who}. "
            "Nothing is sent until you approve it in Postory; then the first goes out "
            "right away and the rest follow about a minute apart."
        )
    return (
        f"Waiting to publish a post to {who} now. "
        "Nothing is published until you approve it in Postory."
    )


def notify_approval_pending(db: Session, *, proposal_id: str, record: dict) -> None:
    """"Claude is waiting for your approval" — one row per waiting thing.

    Called straight after ``confirm_store.mint_proposal`` at both mint sites
    (``mcp/publish_ops`` and ``mcp/reply_plan_ops``). Never raises.
    """
    try:
        from uuid import UUID

        from app.models.notification import Notification
        from app.mcp.confirm_store import CONFIRM_TTL_SECONDS, KIND_REPLIES
        from app.services import notifications

        user_id = UUID(str(record["user_id"]))
        grant_id = record.get("grant_id")
        try:
            grant_uuid = UUID(str(grant_id)) if grant_id else None
        except (TypeError, ValueError):  # a payload we did not write
            grant_uuid = None
        from app.services.mcp_client_names import identity_fields

        # ``client_kind`` / ``client_label`` beside the English ``client_name``,
        # so the web words a key's name per locale (``notify_mcp_publish``).
        identity = identity_fields(client_identity_for_grant(db, grant_uuid))
        client_name = client_name_for_grant(db, grant_uuid)  # the same cached read
        summary = describe(record)
        # The record handed to us is the one BEFORE ``mint_proposal`` stamped
        # its expiry on the stored copy, so the TTL is read from the store.
        expires_at = summary.get("expires_at") or (
            datetime.now(timezone.utc) + timedelta(seconds=CONFIRM_TTL_SECONDS)
        ).isoformat()
        title = _title(client_name)
        # The RAW kind, not `summary["kind"]`: `describe()` flattens `replies`
        # to `bulk` for the wire on purpose (see its comment), so the body is
        # read from the record the caller still holds.
        # The account's handle prefix ("" for a Page or a LinkedIn member), as
        # ``post_failed`` sends it.
        from app.services.publish_failure_alert import handle_prefix_of

        platform = _account_platform(record)
        prefix = handle_prefix_of(platform)
        from app.services.networks.registry import limited_use

        if limited_use(platform):  # a YouTube channel is never named in the row (§14k)
            summary = {**summary, "account_handle": None}
        body = _body(summary, replies=record.get("kind") == KIND_REPLIES, prefix=prefix)
        data = {
            "cta": _APPROVAL_CTA.format(proposal_id=proposal_id),
            "proposal_id": str(proposal_id),
            "client_name": client_name,
            **identity,
            "kind": summary["kind"],
            "count": summary["count"],
            "expires_at": expires_at,
            # Renders the "🔗 @handle (X)" line in the Telegram mirror
            # (``telegram_message._format_account_line``). The user's own
            # handle and its account's platform — never anything the agent
            # wrote; a Bluesky handle must not link to x.com.
            "social_connection_platform": platform,
            "social_connection_username": summary.get("account_handle"),
            "i18n": notifications.i18n(
                TYPE_APPROVAL_PENDING,
                client_name=client_name,
                kind=(
                    "replies" if record.get("kind") == KIND_REPLIES else summary["kind"]
                ),
                count=summary["count"],
                handle=summary.get("account_handle"),
                handle_prefix=prefix,
                **identity,
            ),
        }
        key = dedup_key_for(record)
        existing = (
            db.query(Notification)
            .filter(
                Notification.user_id == user_id,
                Notification.type == TYPE_APPROVAL_PENDING,
                Notification.dedup_key == key,
            )
            .first()
        )
        if existing is not None and existing.read_at is None:
            # Still on their bell, unread: the same waiting thing with a newer
            # proposal behind it. Update the link and the expiry in place — a
            # second Telegram message for a ping they have not acted on yet is
            # exactly the noise this branch exists to prevent.
            existing.title, existing.body, existing.data = title, body, data
            db.commit()
            return
        if existing is not None:
            # Read: the previous proposal is settled (``mark_approval_seen``),
            # so this is a new interrupt. Clearing re-arms ``upsert``'s
            # ON CONFLICT DO NOTHING, which is also what fans out to Telegram.
            notifications.clear_notification(
                db, user_id, type=TYPE_APPROVAL_PENDING, dedup_key=key
            )
        notifications.upsert(
            db,
            user_id,
            type=TYPE_APPROVAL_PENDING,
            dedup_key=key,
            title=title,
            body=body,
            data=data,
        )
    except Exception:  # noqa: BLE001 — the proposal is already minted
        db.rollback()
        logger.error(
            "Failed to notify the user of a pending AI-app approval (proposal=%s)",
            proposal_id,
            exc_info=True,
        )


def mark_approval_seen(db: Session, *, user_id, proposal_id: str) -> int:
    """Mark the waiting row read once the proposal can no longer be acted on.

    Approved, denied, or opened after it died: whichever it is, the bell entry
    is now a lie. Returns how many rows were marked. Never raises — this runs
    inside the approval request itself.
    """
    try:
        from app.models.notification import Notification
        from app.services import notifications

        ids = [
            row.id
            for row in db.query(Notification.id)
            .filter(
                Notification.user_id == user_id,
                Notification.type == TYPE_APPROVAL_PENDING,
                Notification.read_at.is_(None),
                Notification.data["proposal_id"].astext == str(proposal_id),
            )
            .all()
        ]
        if not ids:
            return 0
        return notifications.mark_read(db, user_id, ids)
    except Exception:  # noqa: BLE001 — the decision itself already landed
        db.rollback()
        logger.error(
            "Failed to clear the pending-approval notification (proposal=%s)",
            proposal_id,
            exc_info=True,
        )
        return 0
