"""One letter: the first time an AI app ever publishes for a user.

Plan §11. The in-app notification fires on *every* AI-app delivery — that is the
visibility control the publish handshake rests on. This is the one-time version
of the same fact delivered to a mailbox, because the first publish is the moment
the user finds out what connecting an app actually authorised: the bell only
works if they are in Postory, and an app that starts posting the day after it
was connected is exactly the case where they are not.

Treated as transactional, like ``services/security_emails.py``: it reports
activity on the account (with the link that stops it), it is sent once ever, and
it carries no opt-out link because muting it would leave the user with no
channel that tells them an app is posting in their name. Only a hard bounce
blocks it.

Enqueued by ``services/publish/notify.py`` from inside a hard-time-limited
Celery publish task, so the SMTP round trip happens here and a mail outage can
never fail a post that is already live.
"""

from __future__ import annotations

import hashlib
import html as html_module
import logging

from celery import shared_task
from sqlalchemy import func, select

from app.config import settings
from app.database import SessionLocal
from app.models.email_log import EmailLog, log_email_sent
from app.models.email_suppression import is_suppressed
from app.models.user import User
from app.services.email import (
    build_multipart_message,
    send_mail,
    should_send_email,
)
from app.services.lifecycle_emails.render import render_transactional_email

logger = logging.getLogger(__name__)

#: The EmailLog key. One row per user, ever — the ledger IS the dedup.
EMAIL_TYPE = "mcp_first_publish"
SUBJECT = "An AI app just published for you"
PREHEADER = "The first post a connected AI app published through your account."
TEMPLATE = "transactional/first_agent_publish.html.j2"
#: Where the letter sends the user: the screen that lists connected apps, can
#: disconnect one and holds the global "pause AI access" switch.
CTA_PATH = "/ai-apps"
CTA_LABEL = "Review app access"
_FALLBACK_CLIENT = "A connected AI app"
#: The fixed recipient-free sample. One source for both the content-revision
#: preview stored at send time and the catalog preview, so the two show
#: the same letter.
SAMPLE_CLIENT_NAME = "Claude"
SAMPLE_HANDLE = "janedoe"


def _account_label(handle: str | None) -> str:
    return f"@{handle.lstrip('@')}" if handle else "your account"


def _context(*, client_name: str | None, handle: str | None) -> dict:
    """The template context. Third-party strings are escaped: ``client_name``
    comes from the app's own DCR registration, so it is attacker-controlled text
    landing in HTML."""
    return {
        "preheader": PREHEADER,
        "client_name": html_module.escape((client_name or _FALLBACK_CLIENT)[:60]),
        "account_label": html_module.escape(_account_label(handle)),
        "cta_url": f"{settings.frontend_url}{CTA_PATH}",
        "cta_label": CTA_LABEL,
    }


def sample_context() -> dict:
    """A recipient-free stand-in for the catalog preview
    (``email_catalog/transactional.py``), built by the same code a real send
    uses."""
    return _context(client_name=SAMPLE_CLIENT_NAME, handle=SAMPLE_HANDLE)


def _render(*, client_name: str | None, handle: str | None) -> str:
    return render_transactional_email(
        TEMPLATE,
        subject=SUBJECT,
        context=_context(client_name=client_name, handle=handle),
    )


def _already_sent(db, user_id) -> bool:
    return (
        db.query(EmailLog.id)
        .filter(EmailLog.user_id == user_id, EmailLog.email_type == EMAIL_TYPE)
        .first()
        is not None
    )


def _delivery_lock(db, user_id) -> None:
    """Serialise two workers that finished a first publish at the same instant.

    Transaction-scoped and keyed on this letter, so it never blocks an unrelated
    write to the user row (the ``billing_emails`` pattern).
    """
    identity = f"{EMAIL_TYPE}:{user_id}"
    lock_id = int.from_bytes(
        hashlib.blake2b(identity.encode(), digest_size=8).digest(),
        byteorder="big",
        signed=True,
    )
    db.execute(select(func.pg_advisory_xact_lock(lock_id)))


def _send_sync(
    *,
    email: str,
    user_id,
    client_name: str | None,
    handle: str | None,
) -> bool:
    """Render + SMTP in a fresh event loop (Celery's sync context)."""
    import asyncio
    from app.services.llm.litellm_clients import close_throwaway_loop

    html_content = _render(client_name=client_name, handle=handle)
    from app.services.transactional_email_tracking import (
        begin_transactional_tracking,
        finish_transactional_tracking,
    )

    tracking = begin_transactional_tracking(
        user_id=user_id,
        email=email,
        email_type=EMAIL_TYPE,
        subject=SUBJECT,
        source="app.tasks.mcp_emails.send_first_agent_publish_email",
        # The revision preview is the copy, not this user's data: a fixed
        # sample keeps one content revision for everyone instead of one per
        # recipient.
        preview_html=_render(client_name=SAMPLE_CLIENT_NAME, handle=SAMPLE_HANDLE),
        template=TEMPLATE,
        preheader=PREHEADER,
    )
    message = build_multipart_message(
        subject=SUBJECT,
        recipients=[email],
        html_content=html_content,
        reply_to=settings.reply_to,
        headers=tracking.headers if tracking else None,
    )
    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(send_mail(message))
    except Exception:
        finish_transactional_tracking(tracking, sent=False)
        raise
    finally:
        close_throwaway_loop(loop)
    finish_transactional_tracking(tracking, sent=True)
    return True


@shared_task(
    name="app.tasks.mcp_emails.send_first_agent_publish_email",
    ignore_result=True,
    autoretry_for=(Exception,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def send_first_agent_publish_email(
    user_id: str,
    client_name: str | None = None,
    handle: str | None = None,
) -> bool:
    """Send the first-AI-app-publish notice. Idempotent per user.

    Returns False for every reason not to send (unknown user, hard-bounced or
    dev-blocked address, already sent) and only raises on a delivery failure, so
    Celery's retries cover SMTP and nothing else.
    """
    with SessionLocal() as db:
        user = db.query(User).filter(User.id == user_id).first()
        if user is None:
            logger.warning(
                "First-AI-app-publish email skipped — no user %s", user_id
            )
            return False
        # An account may work unconfirmed (User.admitted_unconfirmed): its address may be somebody else's.
        if not user.is_email_verified or not should_send_email(user.email):
            return False
        # Transactional: a spam complaint or a marketing opt-out must not mute
        # the one letter that says an app is posting in the user's name. A hard
        # bounce still blocks it — there is no mailbox to reach.
        if is_suppressed(db, user.email, transactional=True):
            return False
        if _already_sent(db, user.id):
            return False
        _delivery_lock(db, user.id)
        # Re-read under the lock: the loser of a race must not send a second
        # copy of a "first publish" letter.
        if _already_sent(db, user.id):
            return False
        _send_sync(
            email=user.email,
            user_id=user.id,
            client_name=client_name,
            handle=handle,
        )
        log_email_sent(db, user.id, EMAIL_TYPE)
        db.commit()
        return True
