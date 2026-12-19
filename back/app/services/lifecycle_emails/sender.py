"""Renders a letter, sends it over the install's SMTP, and records that it went."""

import asyncio
import logging
from typing import Optional

from sqlalchemy.orm import Session

from app.config import settings
from app.models.email_log import EmailLog, log_email_sent
from app.models.email_notification_preferences import EmailNotificationPreferences
from app.models.email_suppression import is_suppressed
from app.models.user import User
from app.services.email import build_multipart_message, send_mail, should_send_email
from app.services.lifecycle_emails.registry import (
    CAMPAIGNS_BY_KEY,
    CATEGORY_PREF_FIELD,
    Campaign,
)
from app.services.lifecycle_emails.render import render_email

logger = logging.getLogger(__name__)


def _absolute(path: str) -> str:
    local = path.startswith("/") and not path.startswith("//")
    return f"{settings.frontend_url}{path}" if local else path


def _message(user: User, prefs: EmailNotificationPreferences, campaign: Campaign, extra: dict):
    context = {
        "greeting": f"Hi {user.name}," if user.name else "Hi,",
        "preheader": campaign.preheader,
        "cta_url": campaign.cta_path,
        "cta_label": campaign.cta_label,
        # The reader turns a letter off where every other preference is.
        "unsubscribe_url": f"{settings.frontend_url}/settings?tab=notifications",
        **extra,
    }
    context["cta_url"] = _absolute(context["cta_url"] or "/app")
    subject = context.pop("subject", None) or campaign.subject
    html = render_email(
        campaign.template,
        subject=subject,
        category=campaign.category,
        unsubscribe_token=prefs.unsubscribe_token,
        context=context,
    )
    return build_multipart_message(subject=subject, recipients=[user.email], html_content=html)


def deliver_campaign_sync(
    db: Session,
    user: User,
    prefs: EmailNotificationPreferences,
    campaign: Campaign,
    extra_context: Optional[dict] = None,
    **_cloud_only,
) -> bool:
    """Send one letter, unless its reader turned it off. True once the mail server took it;
    never raises. The cloud edition's own keywords (a log key, a trigger, a last check) mean nothing here."""
    return _deliver(db, user, prefs, campaign, extra_context)


def _deliver(
    db: Session,
    user: User,
    prefs: EmailNotificationPreferences,
    campaign: Campaign,
    extra_context: Optional[dict] = None,
    *,
    dedup_key: Optional[str] = None,
) -> bool:
    if not getattr(prefs, CATEGORY_PREF_FIELD[campaign.category], False):
        return False
    if is_suppressed(db, user.email) or not should_send_email(user.email):
        return False
    try:
        asyncio.run(send_mail(_message(user, prefs, campaign, extra_context or {})))
    except Exception:
        logger.error(
            "Failed to send %s email",
            campaign.key,
            exc_info=True,
            extra={"failure_kind": "letter_failed", "campaign_key": campaign.key, "user_id": str(user.id)},
        )
        return False
    log_email_sent(db, user.id, campaign.key, dedup_key=dedup_key)
    db.commit()
    return True


def send_event_campaign_sync(
    db: Session,
    user: User,
    key: str,
    extra_context: Optional[dict] = None,
    *,
    dedup_id: str,
) -> bool:
    """Send the letter about one event, once: ``dedup_id`` names the event."""
    dedup_key = str(dedup_id)[:255]
    prefs = (
        db.query(EmailNotificationPreferences)
        .filter(EmailNotificationPreferences.user_id == user.id)
        .first()
    )
    sent = db.query(EmailLog.id).filter(
        EmailLog.user_id == user.id, EmailLog.email_type == key, EmailLog.dedup_key == dedup_key
    )
    if prefs is None or sent.first() is not None:
        return False
    return _deliver(db, user, prefs, CAMPAIGNS_BY_KEY[key], extra_context, dedup_key=dedup_key)
