"""Telling the user what an AI app just did on their account.

Every MCP publish notifies. That is one of the controls the whole publish
handshake rests on ("prompt injection via archive content"): the caps,
the preflight preview and the confirmation token make a runaway publish hard,
and this makes it *visible* — so a user who never asked for that post finds out
from Postory within seconds rather than from someone replying to it.

Two types, both new to ``contracts/notification_types.json``:

* ``mcp_publish`` — a delivery an AI app asked for went out;
* ``mcp_schedule_skipped`` — a delivery an AI app queued did NOT go out because
  the app was disconnected (or AI access paused) before its time came.

**The CTA stays same-origin.** Both renderers accept a stored ``cta`` only as a
path (``telegram_send._stored_cta_path`` / ``NotificationItem.safePath``), which
is an anti-phishing boundary, not a formality. So the button goes to
the posts list focused on the post (``utils/posts_list_url``) and the sent post's permalink travels in
``data.external_url``, which each renderer shows as a secondary "View on X /
Threads / Bluesky" link only after checking it is https on that platform's own
host.

Called from the two terminal-success paths (``publisher/settlement.py`` and
``publisher/scheduled.py``), from the scheduled worker's grant check, and from
a grant revoke or publish-scope removal that cancels queued rows first
(``mcp_cancel.notify_cancelled``, same dedup key as the worker). Never
raises: a notification failure must never turn a live post into a failed one.
"""

from __future__ import annotations

import logging
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.utils.posts_list_url import posts_list_post_path

logger = logging.getLogger(__name__)

TYPE_PUBLISHED = "mcp_publish"
TYPE_SCHEDULE_SKIPPED = "mcp_schedule_skipped"

#: Where the CTA lands. The post, not the platform — see the module docstring.

#: Hosts an ``external_url`` may point at, and the platform each one is. One
#: exact host map, mirrored in ``tasks/telegram_message.py``
#: (``_EXTERNAL_URL_PLATFORMS``) and ``notificationVariant.tsx``
#: (``EXTERNAL_URL_PLATFORMS``); ``test_external_url_host_maps_mirror`` holds the
#: three equal. The publishers' own permalinks land here: X's tweet URL,
#: Threads' media ``permalink`` (threads.com, formerly threads.net) and the
#: bsky.app link ``bluesky.core.post_url`` builds from the record's at:// uri.
PERMALINK_PLATFORMS: dict[str, str] = {
    "x.com": "x",
    "www.x.com": "x",
    "twitter.com": "x",
    "www.twitter.com": "x",
    "threads.com": "threads",
    "www.threads.com": "threads",
    "threads.net": "threads",
    "www.threads.net": "threads",
    "bsky.app": "bluesky",
    "linkedin.com": "linkedin",
    "www.linkedin.com": "linkedin",
}


def client_identity_for_grant(db: Session, grant_id: Optional[UUID]):
    """Who is behind the grant (``mcp_client_names.ClientIdentity``), or None.

    One resolver for every surface (``services/mcp_client_names``): an AI app
    by its DCR client's own name, a ``pst_`` key by its kind and
    the key's name. Third-party text, capped there and never used as anything
    but a display string. Never raises — a name is a nicety, never a failure.
    """
    try:
        from app.services.mcp_client_names import client_identity_for_grant as resolve

        return resolve(db, grant_id)
    except Exception:  # noqa: BLE001
        logger.debug("Could not resolve MCP client name", exc_info=True)
        return None


def client_name_for_grant(db: Session, grant_id: Optional[UUID]) -> Optional[str]:
    """The one English string: "Claude", or "API key · n8n"."""
    identity = client_identity_for_grant(db, grant_id)
    return identity.name if identity else None


def connection_platform(db: Session, connection_id) -> Optional[str]:
    """The platform of the account a delivery went to; None when there is none."""
    if connection_id is None:
        return None
    from app.models.social_connection import SocialConnection

    return (
        db.query(SocialConnection.platform)
        .filter(SocialConnection.id == connection_id)
        .scalar()
    )


def handle_prefix_for_connection(db: Session, connection_id) -> str:
    """The handle prefix of the account a delivery went to ("@"; "" for a
    Facebook Page or a LinkedIn member, named bare): the registry's, by the
    connection's platform; "@" when there is none. Sent with the row as
    ``post_failed`` does, so the title and the bell agree."""
    from app.services.publish_failure_alert import handle_prefix_of

    return handle_prefix_of(connection_platform(db, connection_id))


def account_of(db: Session, connection_id, handle: Optional[str]):
    """``(handle, prefix, who, platform)`` for a row about the account a delivery went
    to. A ``limited_use`` network (YouTube) is never named: no handle, and ``who``
    says "your YouTube channel" (privacy §14k — Disconnect does not clear the bell)."""
    from app.services.networks.registry import own_account_words, shareable_handle
    from app.services.publish_failure_alert import handle_prefix_of

    platform = connection_platform(db, connection_id)
    handle = shareable_handle(platform, handle)
    prefix = handle_prefix_of(platform)
    who = f"{prefix}{handle}" if handle else (own_account_words(platform) or "your account")
    return handle, prefix, who, platform


def permalink_platform(url: Optional[str]) -> Optional[str]:
    """The platform (``x``/``threads``/``bluesky``) of an https permalink on one
    of ``PERMALINK_PLATFORMS``' exact hosts, else None. The producer's own check.

    Both renderers validate again — this only keeps a nonsense value out of the
    row in the first place, so a stored ``external_url`` is one the UI will
    actually show.
    """
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    from urllib.parse import urlparse

    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return None
    return PERMALINK_PLATFORMS.get(host)


def notify_mcp_publish(
    db: Session,
    *,
    user_id: UUID,
    post_id,
    dedup_key,
    grant_id: Optional[UUID],
    handle: Optional[str],
    permalink: Optional[str],
    connection_id: Optional[UUID] = None,
    resolved_parts: Optional[list] = None,
) -> None:
    """"An AI app published to @handle" — one row per delivery. Never raises.

    A ``pst_`` key is no AI app: its row says so in the title and
    names the key ("API key · n8n"). ``client_kind`` / ``client_label`` ride in
    ``data`` and the i18n params so the web words the prefix per locale;
    ``client_name`` stays the English string Telegram and the letter read."""
    if grant_id is None:
        return
    try:
        from app.services import notifications
        from app.services.mcp_client_names import identity_fields

        identity = client_identity_for_grant(db, grant_id)
        client_name = client_name_for_grant(db, grant_id)  # the same cached read
        kind = identity.kind if identity else None
        handle, prefix, who, platform = account_of(db, connection_id, handle)
        from app.services.networks.registry import limited_use

        if limited_use(platform):
            permalink = None  # no video link in the row (privacy §14k)
        data = {
            "cta": posts_list_post_path(post_id),
            "post_id": str(post_id),
            "client_name": client_name,
            **identity_fields(identity),
        }
        if permalink_platform(permalink):
            data["external_url"] = permalink
        reply_context = _reply_context(
            db, user_id=user_id, post_id=post_id, connection_id=connection_id,
            resolved_parts=resolved_parts,
        )
        if reply_context is not None:
            data["reply_context"] = reply_context
            data["social_connection_id"] = str(connection_id)
        data["i18n"] = notifications.i18n(
            TYPE_PUBLISHED, handle=handle or None, handle_prefix=prefix,
            client_name=client_name, **identity_fields(identity),
        )
        if kind == "api_key":
            title = f"Published to {who} with an API key"
        else:
            title = f"An AI app published to {who}"
        body = (
            f"{client_name} published this post through Postory."
            if client_name
            else "A connected AI app published this post through Postory."
        )
        notifications.upsert(
            db,
            user_id,
            type=TYPE_PUBLISHED,
            dedup_key=str(dedup_key),
            title=title,
            body=body,
            data=data,
        )
        _maybe_first_publish_email(
            db, user_id, client_name=client_name, handle=handle
        )
    except Exception:  # noqa: BLE001 — the post is already live
        db.rollback()
        logger.error(
            "Failed to notify the user of an AI-app publish (user=%s post=%s)",
            user_id,
            post_id,
            exc_info=True,
        )


def _reply_context(db, *, user_id, post_id, connection_id, resolved_parts):
    """Account-bound target context plus the delivery's frozen, published copy.

    Post.content may have been edited after approval; it is never evidence of
    what was sent. Target snapshots survive received-reply retention; older
    drafts can fall back to the same owner's received row on this account.
    """
    if connection_id is None:
        return None
    from app.models.post import Post
    from app.models.x_received_reply import XReceivedReply

    post = db.query(
        Post.reply_to_platform_post_id, Post.reply_to_author_username,
        Post.reply_to_text,
    ).filter(
        Post.id == post_id, Post.user_id == user_id,
        Post.social_connection_id == connection_id,
    ).first()
    if post is None or not post.reply_to_platform_post_id:
        return None
    author, comment = post.reply_to_author_username, post.reply_to_text
    if not author or not comment:
        target = db.query(
            XReceivedReply.author_username, XReceivedReply.text,
        ).filter(
            XReceivedReply.user_id == user_id,
            XReceivedReply.social_connection_id == connection_id,
            XReceivedReply.platform_post_id == post.reply_to_platform_post_id,
        ).first()
        if target is not None:
            author, comment = author or target.author_username, comment or target.text
    text = "\n\n".join(
        part["text"] for part in (resolved_parts or [])
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )

    def excerpt(value, limit):
        value = value if isinstance(value, str) else ""
        return value if len(value) <= limit else value[:limit - 1] + "…"

    return {
        "author": excerpt(author, 100), "comment": excerpt(comment, 300),
        "text": excerpt(text, 1200),
    }


def notify_mcp_schedule_skipped(
    db: Session,
    *,
    user_id: UUID,
    post_id,
    dedup_key,
    grant_id: Optional[UUID],
    handle: Optional[str],
    paused: bool = False,
    connection_id: Optional[UUID] = None,
) -> None:
    """A queued AI-app delivery that was not sent. Never raises.

    ``paused``: the owner's "pause AI access" was the reason, not a revoke — the
    app still has its permissions, so the body must not say otherwise. Nor may
    it name the account: since Wave 4 a pause can be ONE app's own
    (``mcp_authorization.grant_denial`` answers ``"paused"`` for either), and
    "your Postory account was paused" is false for a user whose other apps kept
    publishing."""
    try:
        from app.services import notifications
        from app.services.mcp_client_names import identity_fields

        identity = client_identity_for_grant(db, grant_id)
        client_name = client_name_for_grant(db, grant_id)  # the same cached read
        # A ``pst_`` key is no AI app (as ``notify_mcp_publish``):
        # the English words name it, and the kind rides to the web's words.
        # Whole sentences, never pieces: ``test_server_strings`` freezes them.
        kind = identity.kind if identity else None
        handle, prefix, who, _ = account_of(db, connection_id, handle)
        if kind == "api_key":
            title = f"A scheduled API-key post to {who} was not published"
            body = (
                "API access was paused when it was due. "
                "Open the post to publish or reschedule it yourself."
                if paused
                else "The API key that queued it no longer has permission to publish. "
                "Open the post to publish or reschedule it yourself."
            )
        else:
            title = f"A scheduled AI-app post to {who} was not published"
            body = (
                "AI access was paused when it was due. "
                "Open the post to publish or reschedule it yourself."
                if paused
                else "The AI app that queued it no longer has permission to publish. "
                "Open the post to publish or reschedule it yourself."
            )
        notifications.upsert(
            db,
            user_id,
            type=TYPE_SCHEDULE_SKIPPED,
            dedup_key=str(dedup_key),
            title=title,
            body=body,
            data={
                "cta": posts_list_post_path(post_id),
                "post_id": str(post_id),
                "client_name": client_name,
                **identity_fields(identity),
                "i18n": notifications.i18n(
                    TYPE_SCHEDULE_SKIPPED, handle=handle or None, handle_prefix=prefix,
                    paused=bool(paused),
                    **identity_fields(identity),
                ),
            },
        )
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.error(
            "Failed to notify the user of a skipped AI-app schedule (user=%s)",
            user_id,
            exc_info=True,
        )


def _first_publish_email_logged(db: Session, user_id: UUID) -> bool:
    """Whether the one-time notice is already in this user's email ledger."""
    from app.models.email_log import EmailLog
    from app.tasks.mcp_emails import EMAIL_TYPE

    return (
        db.query(EmailLog.id)
        .filter(EmailLog.user_id == user_id, EmailLog.email_type == EMAIL_TYPE)
        .first()
        is not None
    )


def _maybe_first_publish_email(
    db: Session,
    user_id: UUID,
    *,
    client_name: Optional[str],
    handle: Optional[str],
) -> None:
    """One email, the first time an AI app ever publishes for this user.

    Enqueued on EVERY successful AI-app delivery; the TASK decides whether it
    sends. Counting deliveries here and enqueueing only on exactly one was a
    race that lost the letter altogether: settlement commits a delivery's
    success before this runs, so two first deliveries settling together both
    counted 2 and both returned — and every later delivery failed the same
    ``!= 1`` test, so the user was never told an AI app had published for them.

    The task's dedup is atomic where that count was not: a transaction-scoped
    advisory lock keyed on this letter, an ``EmailLog`` re-read under it, then
    the log row and the commit that releases the lock (``tasks/mcp_emails``).
    The loser of a race sends nothing, so "enqueue always" cannot become a
    per-delivery email — this is a security notice, not marketing.

    The ledger read below is a cost filter, never the guard: it keeps the steady
    state at one indexed query per delivery instead of a Celery task per
    delivery, and the worst a stale answer can do is enqueue a task that
    dedupes itself.

    Enqueued, never sent inline: this runs inside a Celery publish task that is
    hard-time-limited, and SMTP is slow.
    """
    try:
        if _first_publish_email_logged(db, user_id):
            return
        from app.tasks.mcp_emails import send_first_agent_publish_email

        send_first_agent_publish_email.delay(
            str(user_id), client_name=client_name, handle=handle
        )
    except Exception:  # noqa: BLE001
        logger.error(
            "Could not enqueue the first-AI-app-publish email (user=%s)",
            user_id,
            exc_info=True,
        )
