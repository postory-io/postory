"""Account-security notices: a letter to the owner when something changes their sign-in.

These are transactional (never gated on notification preferences, no unsubscribe link) and fail
open — a mail outage must not roll back a change that has already been committed.
"""

from __future__ import annotations

import html as html_module
import logging

from app.config import settings
from app.services.email import (
    build_multipart_message,
    send_mail,
    should_send_email,
)
from app.services.lifecycle_emails.render import render_transactional_email

logger = logging.getLogger(__name__)

PASSWORD_CHANGED = "security_password_changed"

_SUBJECTS = {
    PASSWORD_CHANGED: "Your Postory password was changed",
}


# --- the notices (tx family) ---------------------------
# Each takes (escaped name, escaped ctx); transactional/body.html.j2 lays them
# out. No "Hi {name}," greeting and no "— The Postory team" line (tx letters
# open on the headline); the filler cut per notice is named, to the 60-word
# budget.


def _password_changed_parts(name: str, ctx: dict) -> dict:
    return {
        "tx_headline": "Your password was changed",
        "tx_paragraphs": [
            "Other sessions using the old password were signed out.",
            "<strong>If this wasn't you</strong>, reset your password now and "
            "reply to this email.",
        ],
    }


_PARTS_FNS = {
    PASSWORD_CHANGED: _password_changed_parts,
}

def preview_html(
    notice_type: str,
    *,
    name: str,
    ctx: dict,
) -> str | None:
    """Full HTML for one security notice, or None for an unknown type.

    ``send_security_notice`` renders through this too, so a preview and the
    delivered email can never drift.
    """
    parts_fn = _PARTS_FNS.get(notice_type)
    if not parts_fn:
        return None
    safe_ctx = {
        key: html_module.escape(str(value))
        for key, value in (ctx or {}).items()
        if value is not None
    }
    safe_name = html_module.escape(name or "")
    return render_transactional_email(
        "transactional/body.html.j2",
        subject=_SUBJECTS[notice_type],
        context=parts_fn(safe_name, safe_ctx),
    )


async def send_security_notice(
    email: str,
    name: str,
    notice_type: str,
    *,
    ctx: dict | None = None,
    user_id=None,
) -> bool:
    """Send an account-security notice. Returns True on success. Never raises."""
    if not should_send_email(email):
        return False

    if notice_type not in _PARTS_FNS:
        logger.error("Unknown security notice type: %s", notice_type)
        return False

    subject = _SUBJECTS[notice_type]
    try:
        html_content = preview_html(notice_type, name=name, ctx=ctx or {})
        revision_preview = preview_html(notice_type, name="Alex", ctx={})
        from app.services.transactional_email_tracking import (
            begin_transactional_tracking,
            finish_transactional_tracking,
        )

        tracking = begin_transactional_tracking(
            user_id=user_id,
            email=email,
            email_type=notice_type,
            subject=subject,
            source="app.services.security_emails.send_security_notice",
            preview_html=revision_preview,
            template="transactional/body.html.j2",
        )
        message = build_multipart_message(
            subject=subject,
            recipients=[email],
            html_content=html_content,
            reply_to=settings.reply_to,
            headers=tracking.headers if tracking else None,
        )
        try:
            await send_mail(message)
        except Exception:
            finish_transactional_tracking(tracking, sent=False)
            raise
        finish_transactional_tracking(tracking, sent=True)
        logger.info("Sent %s security notice to user %s", notice_type, user_id)
        return True
    except Exception:
        # Fail open: the change is already committed, and a mail outage
        # must not turn into a 500.
        # No recipient in the message: logger.error ships it to product analytics
        # (US), where it is neither consented to nor reachable by our erasure
        # call. user_id is what makes it both.
        logger.error(
            "Failed to send %s security notice",
            notice_type,
            exc_info=True,
            extra={
                "failure_kind": "security_notice_send_failed",
                "user_id": str(user_id) if user_id else None,
            },
        )
        return False
