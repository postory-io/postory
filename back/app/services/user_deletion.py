"""Shared user-data purge used by every path that deletes a user.

A single home for "remove everything that belongs to this user" so the
deletion paths (``auth.delete_user_account`` and any other) can never drift
and leave one of them incomplete.

Two correctness rules baked in here:

- **FK-safe order.** Most child tables cascade from ``users.id`` /
  ``social_connections.id`` at the DB level, but a few FKs were created WITHOUT
  ``ON DELETE CASCADE`` — ``support_tickets`` / ``support_ticket_media`` and
  ``post_media`` (its ``user_id`` FK) — so ``db.delete(user)`` would raise a
  ForeignKey violation if they still reference the user. We delete those
  explicitly first. ``agent_requests`` and ``assistant_requests`` have no FK at
  all, so they never block the delete but would otherwise orphan rows; we sweep
  them here too.
- **Blobs after the commit.** R2 object keys are captured *before* the rows that
  hold them are deleted, and the actual blob deletion runs only *after* the DB
  commit succeeds — a failed transaction must never orphan storage for an account
  that still exists, and a storage hiccup must never undo the account deletion.
  Anything the blob delete leaves behind goes to a retrying task rather than
  being silently lost.
- **Two stores are redacted, not deleted.** ``stripe_events`` is the webhook
  idempotency ledger and dunning evidence (and a financial record), so its rows
  survive with the PII stripped out of the payload. ``email_provider_events`` has
  no user_id at all — it is reached by delivery id and by the recipient email
  hash, the only handle on rows a previous deletion already orphaned.
- **Guest rows go by address.** A guest contact and the guest orders bought under
  the user's address carry no user_id; ``guest_lifecycle/erasure.py`` deletes the
  contact and clears the buyer's identity off the orders, keeping what payment
  reconciliation reads. Every column that holds an address is named in
  ``ADDRESS_COLUMN_ERASURE`` with how erasure reaches it; a test fails on one
  that is not.
- **Erasure reaches outside our database.** Provider OAuth grants are revoked at
  X/Bluesky and at the servers of the connected tools, and the product analytics person profile plus its event history is
  deleted in the US. Both are best-effort and post-commit.

Cancelling a paid subscription is intentionally NOT done here — its failure semantics differ
between the callers (self-delete fails closed; another may log and
continue). ADK-session deletion has to run after this purge commits, so it lives
in :func:`purge_adk_sessions` below and both callers invoke it.
"""

import logging

from sqlalchemy.orm import Session

from app.models.agent_request import AgentRequest
from app.models.assistant_request import AssistantRequest
from app.models.image_generation import ImageGeneration
from app.models.mcp_oauth import McpOAuthGrant
from app.models.media_asset import MediaAsset
from app.models.post import Post
from app.models.post_generation import PostGeneration
from app.models.post_media import PostMedia
from app.models.element import Element
from app.models.skill import Skill
from app.models.social_connection import SocialConnection
from app.models.studio_deletion import StudioDeletion
from app.models.user import User
from app.services import edition_data
from app.services.connector_revoke import enqueue_revoke, snapshot_connection
from app.services.analytics_erasure import delete_person
from app.services.r2_storage import abort_multipart, delete_objects

logger = logging.getLogger(__name__)


#: Every column that holds a plaintext email address, and how account erasure
#: reaches it. ``tests/test_erasure_coverage.py`` walks the mapped models and
#: fails on an address column missing here — a guest store keyed by address,
#: with no user_id, is how kept an erased account's address: decide the
#: new column's erasure here, in ``purge_user_data`` or in
#: ``guest_lifecycle/erasure.py``, then add its row. Handling:
#:
#: - ``user_cascade`` — the row goes with the user: deleted by user_id above or
#:   by an ON DELETE CASCADE from ``users``.
#: - ``guest_erasure`` — ``erase_guest_identity`` deletes or clears it by address.
#: - ``scrubbed`` — the row stays, the address is cleared off it in this module.
#: - ``kept`` — stays on purpose; the note says why.
ADDRESS_COLUMN_ERASURE: dict[tuple[str, str], tuple[str, str]] = {
    ("users", "email"): ("user_cascade", "the account row itself is deleted"),
    ("email_suppression", "email"): (
        "kept",
        "a bounce/complaint suppression stops re-mailing an address that bounced or "
        "complained; it holds no account link",
    ),
    **edition_data.ADDRESS_COLUMN_ERASURE,
}


def purge_user_data(db: Session, user: User) -> None:
    """Delete every DB row and R2 blob owned by ``user``. Commits once.

    Idempotent enough to retry: a second run simply finds nothing to delete.
    """
    user_id = user.id
    # Wait for in-flight gallery reservations and confirms before reading storage identities.
    from app.services.media_library import _lock_library, asset_r2_keys

    _lock_library(db, user_id)
    pending_uploads = db.query(MediaAsset.r2_key, MediaAsset.multipart_id).filter(
        MediaAsset.user_id == user_id, MediaAsset.multipart_id.isnot(None),
    ).all()
    # Capture R2 keys before deleting the rows that hold them.
    r2_keys: list[str] = [
        key for (key,) in db.query(PostMedia.r2_key).filter(PostMedia.user_id == user_id).all()
    ]
    r2_keys += asset_r2_keys(db, user_id)
    # Chat photos (their rows cascade with the user): the final and incoming keys.
    from app.services.chat_attachments.removal import user_photo_keys

    r2_keys += user_photo_keys(db, user_id)
    r2_keys += edition_data.prepare_purge(db, user_id)

    # Same capture-before-delete rule as R2 keys, for the same reason: the OAuth
    # tokens have to be read while the rows still exist, but the provider calls
    # only run after the commit. Deleting the row does not revoke the grant at
    # X/Bluesky, so without this a leaked backup still yields working credentials
    # for an account that no longer exists (/L12).
    revoke_targets = [
        snapshot_connection(c)
        for c in db.query(SocialConnection).filter(SocialConnection.user_id == user_id).all()
    ]
    # The connected tools' grants too; their rows cascade with the user.
    from app.services.tool_connectors import account_revoke

    tool_grants = account_revoke.copy_grants(db, user_id)

    # FK-safe order: the no-cascade FKs (post media) must go before the user row;
    # agent_requests has no FK but is swept to avoid orphans.
    # Image generations first (they cascade with the user anyway): one on a thread
    # part points at its post, its segment and its media, each ON DELETE SET NULL.
    # Deleting post_media first rewrites the generation row in this transaction,
    # and Postgres then re-checks segment_id when DELETE FROM posts nulls post_id —
    # against a segment the same statement has already cascaded away.
    db.query(ImageGeneration).filter(ImageGeneration.user_id == user_id).delete(
        synchronize_session=False
    )
    # What AI apps and the API asked for, in the user's words; its receipts cascade with it.
    db.query(PostGeneration).filter(PostGeneration.user_id == user_id).delete(synchronize_session=False)
    db.query(PostMedia).filter(PostMedia.user_id == user_id).delete(synchronize_session=False)
    db.query(Post).filter(Post.user_id == user_id).delete(synchronize_session=False)
    db.query(SocialConnection).filter(SocialConnection.user_id == user_id).delete(
        synchronize_session=False
    )
    db.query(Element).filter(Element.user_id == user_id).delete(synchronize_session=False)
    db.query(Skill).filter(Skill.user_id == user_id).delete(synchronize_session=False)
    # MCP grants: which AI apps could reach this account, and with what. The FK
    # cascades, so this delete is not what makes `db.delete(user)` succeed — it
    # is explicit because this is exactly the kind of row a person asking for
    # erasure means, and being explicit is how the rest of this function treats
    # rows that matter. Each grant cascades its own refresh-token chain
    # (mcp_oauth_refresh_tokens.grant_id) with it.
    db.query(McpOAuthGrant).filter(McpOAuthGrant.user_id == user_id).delete(
        synchronize_session=False
    )
    db.query(AgentRequest).filter(AgentRequest.user_id == user_id).delete(
        synchronize_session=False
    )
    db.query(StudioDeletion).filter(StudioDeletion.user_id == user_id).delete(
        synchronize_session=False
    )
    # assistant_requests.user_id is a bare UUID column with no FK either, so nothing
    # cascaded it: the post-assistant usage history — timestamps, model, and a
    # free-text provider ``error_message`` that can echo the user's prompt —
    # outlived the account.
    db.query(AssistantRequest).filter(AssistantRequest.user_id == user_id).delete(
        synchronize_session=False
    )
    edition_data.purge(db, user)
    db.delete(user)
    db.commit()

    # Provider revocation AFTER the commit, retried for a day by its task:
    # a provider that errors or is down must never fail an account deletion
    # the user already asked for, nor cost the revoke. The sealed snapshot carries
    # all it needs; a broker that refuses it gets one attempt here, never a raise.
    for target in revoke_targets:
        enqueue_revoke(target)
    for grant in tool_grants:
        account_revoke.enqueue_revoke(grant)

    # Art.17 does not stop at our own database. Product analytics holds an identified
    # person profile plus the full event history, in the US. No-ops unless the
    # scoped personal key is configured.
    delete_person(str(user_id))

    # Best-effort blob cleanup AFTER the commit — never let storage state undo the
    # account deletion, and never delete blobs for an account that's still around.
    # "Best-effort" used to mean "silently lost": S3 answers 200 with a per-key
    # Errors[] array, the bucket is world-readable and the object URLs have been
    # shared, so a survivor stays fetchable forever. Anything left over is handed
    # to a retrying task that re-derives the keys from the user id.
    failures = 0
    for key, upload_id in pending_uploads:
        try:
            abort_multipart(key, upload_id)
        except Exception:
            failures += 1
            logger.error(
                "Failed to abort a multipart upload during account erasure",
                exc_info=True,
                extra={"failure_kind": "user_purge_multipart_cleanup", "user_id": str(user_id)},
            )
    r2_keys += _chat_incoming_keys(user_id)
    if r2_keys:
        leftover: list[str] = []
        try:
            leftover = delete_objects(r2_keys)
        except Exception:
            leftover = list(r2_keys)
            logger.error(
                "Failed to delete R2 objects during user purge",
                exc_info=True,
                extra={"failure_kind": "user_purge_r2_cleanup", "user_id": str(user_id)},
            )
        failures += len(leftover or [])
    if failures:
        # Count only — the keys embed the user id and this logger ships to Analytics.
        logger.error(
            "R2 objects survived a user purge — the prefix purge retries them",
            extra={
                "failure_kind": "user_purge_r2_leftovers",
                "user_id": str(user_id),
                "leftover_count": str(failures),
            },
        )
    # Always, not only after a failure: the rows name only what they name, and an
    # object no row names (a crash between a storage write and its commit, older
    # code's leftovers) would otherwise stay public. The task lists the user's whole
    # prefixes and deletes what is there; an erasure that left nothing costs it
    # three LIST calls.
    try:
        from app.tasks.user_purge import retry_user_media_purge

        retry_user_media_purge.delay(str(user_id))
    except Exception:
        logger.error(
            "Failed to schedule the R2 prefix purge",
            exc_info=True,
            extra={"failure_kind": "user_purge_r2_retry_dispatch", "user_id": str(user_id)},
        )


def _chat_incoming_keys(user_id) -> list[str]:
    """What the browser PUT under the shared ``chat-incoming/{user_id}/`` prefix and no
    row names any more (a refused confirm, a replayed PUT). Listed after the commit (no
    transaction across a storage call); a failure leaves them to the hourly incoming
    sweep, which deletes everything there by age. Never raises."""
    from app.services.chat_attachments.uploads import INCOMING_PREFIX
    from app.services.r2_storage import list_keys

    try:
        return list_keys(f"{INCOMING_PREFIX}{user_id}/")
    except Exception:
        logger.error(
            "Could not list chat incoming objects during user purge",
            exc_info=True,
            extra={"failure_kind": "user_purge_chat_incoming_list", "user_id": str(user_id)},
        )
        return []


async def purge_adk_sessions(user_id) -> None:
    """Delete the user's ADK chat transcripts. Never raises.

    Runs only after ``purge_user_data`` has committed, so the ``users`` row is
    already gone: a raised exception here would 500 a deletion that already
    happened, and the user could never retry it because they can no longer log
    in — leaving full chat transcripts orphaned in ``events`` forever. Failures
    go to a retrying task instead.
    """
    from app.services.adk_session import delete_all_user_sessions

    try:
        await delete_all_user_sessions(user_id)
    except Exception:
        logger.error(
            "Failed to delete ADK sessions during user purge — scheduling retry",
            exc_info=True,
            extra={"failure_kind": "user_purge_adk_cleanup", "user_id": str(user_id)},
        )
        try:
            from app.tasks.user_purge import retry_adk_session_purge

            retry_adk_session_purge.delay(str(user_id))
        except Exception:
            logger.error(
                "Failed to schedule the ADK purge retry",
                exc_info=True,
                extra={
                    "failure_kind": "user_purge_adk_retry_dispatch",
                    "user_id": str(user_id),
                },
            )
