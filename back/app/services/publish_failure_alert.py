"""Alert the user when a publish attempt fails terminally.

Until now ``publisher.py`` only fired a product analytics ``post_published`` event on
failure, so a failed scheduled post was completely silent — the user found out
by noticing the post never went live. The ``post_failed`` notification type was
already wired end-to-end (icon, label and posts-list CTA in ``telegram_send``); it
just had no producer.

Channel policy: Telegram when the user has it connected, email otherwise. The
in-app bell row is always written — it's the dedup anchor (one row per
scheduled post / per post+connection), so a Celery redelivery can't double-alert.
An empty balance is one cause for every post it holds: only its first failure is
emailed (``_already_emailed_for_credits``); the rows and Telegram stay per post.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.notification import Notification
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services import notifications
from app.services import publish_failure_codes as codes
from app.services.telegram_channel import telegram_channel_open
from app.utils.posts_list_url import posts_list_post_path

logger = logging.getLogger(__name__)

ALERT_KEY = "publish_failed"

#: One out-of-credits letter per empty balance: a failure within this long of an
#: earlier one, with no credits added since, sends no second email.
CREDITS_EMAIL_QUIET_FOR = timedelta(days=7)
_PLATFORM_LABEL = {
    "x": "X",
    "twitter": "X",
    "threads": "Threads",
    "linkedin": "LinkedIn",
    "bluesky": "Bluesky",
}


def handle_prefix_of(platform: Optional[str]) -> str:
    """The network's handle prefix ("@"; "" for a Facebook Page or a LinkedIn
    member, named bare): the registry's ``handle_prefix``, "@" off it. Sent
    with the row so the bell's title takes it too."""
    from app.services.networks.registry import PROVIDERS

    provider = PROVIDERS.get(platform or "")
    return provider.handle_prefix if provider is not None else "@"


def platform_label(platform: Optional[str]) -> str:
    """Display name for a platform slug, for any user-facing text.

    "reconnect your x account" once reached users through the alert copy. One
    mapping for every surface.
    """
    from app.services.networks.registry import PROVIDERS

    slug = (platform or "").lower()
    provider = PROVIDERS.get(slug)
    return (
        _PLATFORM_LABEL.get(slug)
        or (provider.network_name if provider is not None else None)
        or slug.title()
        or "your account"
    )


#: One home of the wording: ``publish_failure_codes.MEDIA_REASON_TEXT``, which
#: MCP's ``public_delivery_error`` reads too.
_MEDIA_REASON_COPY = codes.MEDIA_REASON_TEXT


#: The reasons that name the account or the platform, never the post: true of a comment as they stand.
_SAME_FOR_A_COMMENT = frozenset({
    codes.AUTH, codes.X_REAUTH_REQUIRED, codes.REPLY_PERMISSION, codes.CONNECTION_MISSING,
    codes.ACCOUNT_RESTRICTED, codes.RETRIES_EXHAUSTED,
})


def _comment_reason(failure_code: Optional[str], label: str) -> str:
    """Why a comment added to a live post did not go out: nothing here may read as the post's failure."""
    if failure_code == codes.CLIENT_ERROR:
        return f"{label} rejected this comment. Check its text."
    if failure_code == codes.RATE_LIMITED:
        return f"{label}'s posting limit was reached. Wait a while before you add it again."
    if failure_code in (codes.AI_APP_NOT_AUTHORIZED, codes.AI_APP_REVOKED):
        return "The AI app that added this comment may no longer publish."
    if failure_code == codes.CHANNEL_PAUSED:
        return "This channel was paused when the comment was due."
    if failure_code == codes.OUTCOME_UNCONFIRMED:
        return f"{label} didn't confirm whether the comment went out. Check the post there before you add it again."
    return "The comment didn't go out."


def alert_reason(
    failure_code: Optional[str],
    platform: Optional[str],
    *,
    published_part_count: int = 0,
    part_count: int = 0,
    media_reason: Optional[str] = None,
    comment: bool = False,
) -> str:
    """The fixed sentence a failure alert gives as its reason, from the code.

    The bell row, Telegram and the email read this, never the row's
    ``last_error`` or the exception text: those carry the platform's own words,
    response bodies or our stack's prose (signal 7fbed5). The raw
    text stays in the row and the logs. None of these channels knows the user's
    language yet, so the copy is English, worded like the web app's
    ``publishFailureMessage``. A client error whose media the platform refused
    for a known reason (``media_reason``, from the platform's fixed code) says
    why — worded like the front's notificationCopy.
    """
    label = platform_label(platform)
    if comment and failure_code not in _SAME_FOR_A_COMMENT:
        return _comment_reason(failure_code, label)
    if failure_code == codes.CLIENT_ERROR and media_reason in _MEDIA_REASON_COPY:
        reason = _MEDIA_REASON_COPY[media_reason]
    elif failure_code == codes.AUTH:
        reason = f"{label} stopped accepting posts from Postory for this account."
    elif failure_code == codes.X_REAUTH_REQUIRED:
        reason = "X sign-in was upgraded to a more secure version."
    elif failure_code == codes.REPLY_PERMISSION:
        reason = "Postory has no permission to post thread replies for this account."
    elif failure_code == codes.CONNECTION_MISSING:
        reason = "This account is no longer connected to Postory."
    elif failure_code == codes.ACCOUNT_RESTRICTED:
        reason = (
            f"{label} isn't letting this account post right now. Reconnecting "
            "won't help, so check the account on the platform."
        )
    elif failure_code == codes.CLIENT_ERROR:
        reason = f"{label} rejected this post. Check its text and media."
    elif failure_code == codes.RATE_LIMITED:
        reason = f"{label}'s posting limit was reached. Wait a while before republishing."
    elif failure_code == codes.RETRIES_EXHAUSTED:
        reason = f"{label} didn't respond after several tries."
    elif failure_code in (codes.INTERNAL_ERROR, codes.REAPED, codes.DISPATCH_FAILED):
        reason = "Publishing stopped on our side."
    elif failure_code in (codes.AI_APP_NOT_AUTHORIZED, codes.AI_APP_REVOKED):
        reason = (
            "The AI app that sent this post may no longer publish. Approve it "
            "again in Postory."
        )
    elif failure_code == codes.REPLY_PACED:
        reason = "This reply was held back to keep replies paced."
    elif failure_code == codes.CREDITS_EXHAUSTED:
        reason = "Not enough credits to publish. Buy credits, then publish this post again."
    elif failure_code == codes.PLAN_NEEDED:
        reason = "This post needs a plan. Start one in Billing, then publish it again."
    elif failure_code == codes.CHANNEL_PAUSED:
        reason = "This channel was paused when the post was due. Bring the channel back, then publish this post again."
    elif failure_code == codes.UNSUPPORTED_PLATFORM:
        reason = "Postory can't publish to this platform."
    elif failure_code == codes.MEDIA_UNAVAILABLE:
        reason = (
            "An image or video on this post was removed before it went out. "
            "Re-attach it and publish again."
        )
    elif failure_code == codes.OUTCOME_UNCONFIRMED:
        reason = f"{label} didn't confirm whether the post went out. Check the account before you publish it again."
    elif failure_code == codes.CANCELLED:
        reason = "You cancelled this post before its upload started, so nothing was posted."
    elif failure_code in codes.CLOUD_TEXT:
        reason = codes.CLOUD_TEXT[failure_code]
    else:
        reason = "The post didn't go out."
    if published_part_count > 0 and part_count > 1 and not comment:
        reason += f" {published_part_count} of {part_count} parts were published."
    return reason


def _deliver_email(db: Session, user: User, prefs, context: dict) -> bool:
    """Send the publish_failed campaign. Split out so tests can capture the
    channel decision without reaching SendGrid."""
    from app.services.lifecycle_emails.registry import CAMPAIGNS_BY_KEY
    from app.services.lifecycle_emails.sender import deliver_campaign_sync

    return deliver_campaign_sync(db, user, prefs, CAMPAIGNS_BY_KEY[ALERT_KEY], context)


def _email_fallback(db: Session, user_id, context: dict) -> None:
    """Send the alert by email when Telegram can't reach this user.

    ``notifications.upsert`` has already fanned out to Telegram; email is the
    fallback so a user who never opens the bell isn't left with only a badge.
    Shared by every alert in this module so the channel policy is written once.
    """
    prefs = (
        db.query(EmailNotificationPreferences)
        .filter(EmailNotificationPreferences.user_id == user_id)
        .first()
    )
    if telegram_channel_open(db, user_id, prefs):
        return
    if prefs is None:
        return
    user = db.query(User).filter(User.id == user_id).first()
    if user is None or not user.is_email_verified or user.status != "active":
        return
    _deliver_email(db, user, prefs, context)


def _already_emailed_for_credits(db: Session, user_id, dedup_key: str) -> bool:
    """Whether an earlier out-of-credits failure already told this user: a bell
    row of it in the last ``CREDITS_EMAIL_QUIET_FOR`` and no credits added since
    the newest one. A reader with no Telegram got 5 letters in 3 days for 5 queued
    posts on one empty balance.

    Read BEFORE the failure's own row is written, under a per-user lock that row's
    commit (``notifications.upsert``) releases: posts due at the same minute fail
    in parallel workers, and each reading after its own insert would find the
    other's row, so neither would send.
    """
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"credits-exhausted-alert:{user_id}"},
    )
    params = Notification.data["i18n"]["params"]
    last = (
        db.query(Notification.created_at)
        .filter(
            Notification.user_id == user_id,
            Notification.type == "post_failed",
            Notification.dedup_key != dedup_key,
            params["failure_code"].astext.in_(codes.UNPAID),
            Notification.created_at >= datetime.now(timezone.utc) - CREDITS_EMAIL_QUIET_FOR,
        )
        .order_by(Notification.created_at.desc())
        .limit(1)
        .scalar()
    )
    if last is None:
        return False
    from app.services.plan_limits.extra_credits import topped_up_since

    return not topped_up_since(db, user_id, last)


def _post_cta_path(db: Session, user_id, post_id) -> str:
    """Where the user has to go to act on this post.

    No ``status=`` in the link. The tab used to be baked in at failure time, so
    an archived or session post pointed at the Drafts tab that cannot list it,
    and a post the user later unscheduled/republished pointed at the tab it had
    left — bell, Telegram and email all landing on a list without the post and a
    focus that silently did nothing. The posts page resolves the tab from the id
    instead. A Studio-only post (``session_shadow``, or no Post row at all) has
    no posts-page home, so it goes to the start page, where its chat is in the
    panel.
    """
    post_status = (
        db.query(Post.status)
        .filter(Post.id == post_id, Post.user_id == user_id)
        .scalar()
        if post_id
        else None
    )
    if post_status in {"draft", "scheduled", "archived"}:
        return posts_list_post_path(post_id)
    return "/app"


def _reply_target(db: Session, user_id, post_id) -> Optional[str]:
    """Whom the post answers when it is a reply (its ``reply_to_platform_post_id``
    is set): the author's name ("" when it was not kept); None for a post."""
    if not post_id:
        return None
    row = (
        db.query(Post.reply_to_platform_post_id, Post.reply_to_author_username)
        .filter(Post.id == post_id, Post.user_id == user_id)
        .first()
    )
    if row is None or not row.reply_to_platform_post_id:
        return None
    return str(row.reply_to_author_username or "")


def notify_publish_failure(
    db: Session,
    *,
    user_id,
    post_id,
    connection: Optional[SocialConnection],
    platform: Optional[str],
    failure_code: Optional[str],
    dedup_key: str,
    is_auth_error: bool = False,
    is_scheduled: bool = True,
    published_part_count: int = 0,
    part_count: int = 0,
    cta_override: Optional[str] = None,
    cta_label: Optional[str] = None,
    media_reason: Optional[str] = None,
    delivery=None,
) -> None:
    """Best-effort terminal-failure alert. Never raises — the publish outcome
    has already been committed by the caller and must not be undone by a
    notification hiccup.

    The reason is worded from ``failure_code`` (``alert_reason``) — the raw
    error never reaches the user.

    ``is_scheduled`` is False for a direct "Publish now": the email otherwise
    told the user we tried to publish their *scheduled* post when nothing was
    scheduled. ``cta_override`` replaces the deep link for a failure whose fix
    is somewhere else entirely (out of credits → the credits page), and
    ``cta_label`` names its button — an override without one sent the user to
    the credits page under an "Open failed post" button.

    ``delivery``: the failed row. When its post had already gone out, what failed is the
    comment added to it (``publish/added_comment``): the row says so, told once per comment,
    and no letter goes, for the letter's words are of a post that did not go out.

    Out of credits, the email goes only for the first failure on that empty
    balance (``_already_emailed_for_credits``); every other code, each post's.
    """
    try:
        from app.services.publish import added_comment

        platform = (platform or getattr(connection, "platform", None) or "").lower()
        label = platform_label(platform)
        comment_key = added_comment.alert_key(delivery)
        comment = comment_key is not None
        dedup_key = comment_key or dedup_key
        from app.services.networks.registry import shareable_handle

        # A YouTube channel is never named in the row or the letter (privacy §14k).
        handle = shareable_handle(platform, getattr(connection, "platform_username", None))
        reason = alert_reason(
            failure_code,
            platform,
            published_part_count=published_part_count,
            part_count=part_count,
            media_reason=media_reason,
            comment=comment,
        )

        prefix = handle_prefix_of(platform)
        # A reply (the post answers someone: ``reply_to_platform_post_id``, a
        # structured fact) is named one, to whom it answered.
        reply_to = _reply_target(db, user_id, post_id)
        if comment:
            title = (
                f"Your comment under a post on {prefix}{str(handle).lstrip('@')} ({label}) wasn't sent"
                if handle
                else f"Your comment under a post on {label} wasn't sent"
            )
        elif reply_to is not None:
            title = (
                f"Your reply to {prefix}{reply_to.lstrip('@')} on {label} didn't send"
                if reply_to
                else f"Your reply on {label} didn't send"
            )
        elif handle:
            title = f"Your post to {prefix}{str(handle).lstrip('@')} ({label}) didn't publish"
        else:
            title = f"Your post to {label} didn't publish"
        if comment:
            body = f"{reason} " + (
                "The post itself is live. Reconnect the account, then add the comment again."
                if is_auth_error
                else "The post itself is live. You can add the comment again from its menu."
            )
        elif cta_override:
            # An override means the fix is somewhere else and the reason already
            # names it ("Buy credits, then publish this post again."). Appending
            # "fix it and republish" made the body contradict its own button.
            body = reason
        elif is_auth_error:
            body = f"{reason} Reconnect the account and try again."
        else:
            body = f"{reason} The post is still saved — fix it and republish."
        post_path = _post_cta_path(db, user_id, post_id)
        # An auth failure is fixed on /accounts, but the user still has to get
        # back to the post afterwards — nothing led them there, so the row also
        # carries the post link as a second action.
        cta_path = cta_override or ("/accounts" if is_auth_error else post_path)
        data = {
            "post_id": str(post_id) if post_id else None,
            "platform": platform or None,
            "error": reason,
            "is_auth_error": is_auth_error,
            "social_connection_id": (
                str(connection.id) if connection is not None else None
            ),
            "social_connection_platform": platform or None,
            "social_connection_username": handle,
            "cta": cta_path,
        }
        if cta_path != post_path:
            data["secondary_cta"] = post_path
        data["i18n"] = notifications.i18n(
            "post_failed",
            platform=label if platform else None,
            handle=str(handle).lstrip("@") if handle else None,
            handle_prefix=prefix,
            failure_code=failure_code,
            # Only when the platform named why (rows without one stay as before).
            **({"media_reason": media_reason} if media_reason else {}),
            published_part_count=published_part_count,
            part_count=part_count,
            **(
                {"comment": True}
                if comment
                else {"reply": True, "reply_to": reply_to.lstrip("@") or None}
                if reply_to is not None
                else {}
            ),
            fix=(
                "elsewhere" if cta_override else "reconnect" if is_auth_error else "republish"
            ),
        )

        email_told = (
            failure_code in codes.UNPAID
            and _already_emailed_for_credits(db, user_id, dedup_key)
        )
        notif = notifications.upsert(
            db,
            user_id,
            type="post_failed",
            dedup_key=dedup_key,
            title=title,
            body=body,
            data=data,
        )
        # upsert() returns None on the ON CONFLICT path — already alerted.
        if notif is None or email_told or comment:
            return

        _email_fallback(
            db,
            user_id,
            {
                "platform_label": label,
                "handle": str(handle).lstrip("@") if handle else None,
                "handle_prefix": prefix,
                "reason": reason,
                "is_auth_error": is_auth_error,
                "is_scheduled": is_scheduled,
                # Same rule as the bell body above: an override's fix is not in
                # the post, so the letter drops "Open it, fix what's flagged".
                "fix_elsewhere": bool(cta_override),
                "cta_url": cta_path,
                "cta_label": cta_label or (
                    "Reconnect account"
                    if is_auth_error
                    else "Open failed post"
                ),
            },
        )
    except Exception:
        db.rollback()
        logger.error(
            "Failed to send publish-failure alert (user=%s post=%s)",
            user_id,
            post_id,
            exc_info=True,
            extra={"failure_kind": "publish_failure_alert_failed"},
        )


def notify_dead_connection_deliveries(
    db: Session,
    *,
    user_id,
    connection: SocialConnection,
    count: int,
    day: Optional[str] = None,
) -> None:
    """One alert per account per day for deliveries the scheduler refused.

    The scheduler used to claim every due row on a connection whose token was
    already known dead: each one hit the connector gate, failed as auth, and
    produced its own bell row + Telegram/email. Five queued posts on a revoked
    account meant five separate failure alerts over five days. The rows are now
    failed in one pass before the claim and announced once — same channel policy
    as ``notify_publish_failure``, deduped on the connection and the UTC day so a
    later batch on the same day doesn't re-alert.
    """
    try:
        platform = (getattr(connection, "platform", None) or "").lower()
        label = platform_label(platform)
        from app.services.networks.registry import shareable_handle

        raw_handle = shareable_handle(platform, getattr(connection, "platform_username", None))
        handle = str(raw_handle).lstrip("@") if raw_handle else None
        day = day or datetime.now(timezone.utc).strftime("%Y-%m-%d")

        prefix = handle_prefix_of(platform)
        title = (
            f"{prefix}{handle} needs reconnecting" if handle else f"{label} needs reconnecting"
        )
        body = f"{count} scheduled post(s) can't publish until you reconnect."
        notif = notifications.upsert(
            db,
            user_id,
            type="post_failed",
            dedup_key=f"connection_dead_deliveries:{connection.id}:{day}",
            title=title,
            body=body,
            data={
                "platform": platform or None,
                "is_auth_error": True,
                "social_connection_id": str(connection.id),
                "social_connection_platform": platform or None,
                "social_connection_username": raw_handle,
                "held_delivery_count": count,
                "cta": "/accounts",
                "i18n": notifications.i18n(
                    "post_failed_dead_connection",
                    platform=label if platform else None,
                    handle=handle,
                    handle_prefix=prefix,
                    count=count,
                ),
            },
        )
        if notif is None:
            return

        _email_fallback(
            db,
            user_id,
            {
                "platform_label": label,
                "handle": handle,
                "reason": body,
                "is_auth_error": True,
                "is_scheduled": True,
                "cta_url": "/accounts",
                "cta_label": "Reconnect account",
            },
        )
    except Exception:
        db.rollback()
        logger.error(
            "Failed to send dead-connection delivery alert (user=%s connection=%s)",
            user_id,
            getattr(connection, "id", None),
            exc_info=True,
            extra={"failure_kind": "publish_failure_alert_failed"},
        )
