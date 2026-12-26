"""Email service for sending verification and password reset emails."""

import asyncio
import html
import logging
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlencode

from aiosmtplib.errors import (
    SMTPDataError,
    SMTPException,
    SMTPHeloError,
    SMTPNotSupported,
    SMTPRecipientsRefused,
    SMTPSenderRefused,
)
from fastapi_mail import (
    ConnectionConfig,
    FastMail,
    MessageSchema,
    MessageType,
    MultipartSubtypeEnum,
)
from fastapi_mail.errors import ConnectionErrors

from app import theme
from app.config import settings
from app.services.internal_test_users import (
    ADMIN_ALERT_EMAIL,
    DEV_EMAIL_ALLOWLIST,
    canonical_test_email,
)

logger = logging.getLogger(__name__)

# DEV_EMAIL_ALLOWLIST (the edition's own addresses): in non-production environments, only these
# recipients receive real emails. Everything else is silently dropped so local dev / staging
# traffic doesn't email real users.


def _is_non_production() -> bool:
    env = (settings.environment or "").lower()
    return env in ("development", "dev", "local", "test", "testing")


def _canonical_email(addr: str) -> str:
    """Canonicalize an email for the dev allowlist check.

    Strips Gmail plus-addressing (``foo+bar@gmail.com`` -> ``foo@gmail.com``)
    so e2e tests can register unique addresses (``jane.roe.example+e2e-123``)
    that still resolve to an allowlisted inbox. Dev-only; the stored user email
    is never mutated.
    """
    return canonical_test_email(addr)


# Allowlist compared in canonical form so plus-addressed variants match.
_CANONICAL_ALLOWLIST = {_canonical_email(a) for a in DEV_EMAIL_ALLOWLIST}


def should_send_email(recipient: str) -> bool:
    """Return True if the email may actually be sent to this recipient.

    In production, all recipients pass. In dev/local/test, only the
    DEV_EMAIL_ALLOWLIST is allowed — this keeps Celery onboarding/lifecycle
    scans from spamming real users when running locally. Gmail plus-addressing
    is normalized before the check so e2e tests can use unique addresses.
    An installation with no mail server sends nothing.
    """
    if not settings.sends_letters:
        return False
    if not _is_non_production():
        return True
    allowed = _canonical_email(recipient) in _CANONICAL_ALLOWLIST
    if not allowed:
        logger.info(
            "Skipping email to %s in %s environment (not in dev allowlist)",
            recipient,
            settings.environment,
        )
    return allowed


def get_logo_html() -> str:
    """Reusable Postory logo block for email templates (table-based)."""
    logo_url = f"{settings.frontend_url}{theme.LOGO_URL_PATH}"
    return (
        '<table role="presentation" cellpadding="0" cellspacing="0"><tr>'
        f'<td><img src="{logo_url}" alt="P" width="20" height="30" style="vertical-align:middle;"></td>'
        f'<td class="email-wordmark" style="padding-left:0;font-family:Georgia,serif;font-size:22px;font-weight:700;color:{theme.LIGHT["foreground"]};vertical-align:middle;">ostory</td>'
        "</tr></table>"
    )


def build_multipart_message(
    *,
    subject: str,
    recipients: list[str],
    html_content: str,
    reply_to: list[str] | None = None,
    headers: dict[str, str] | None = None,
    attachments: list | None = None,
) -> MessageSchema:
    """Build a text-first multipart/alternative message from shared HTML.

    ``attachments`` passes through to fastapi-mail's ``MessageSchema`` — each
    entry an ``UploadFile``, a readable path, or a ``{"file": ..., "mime_type":
    ..., "mime_subtype": ...}`` dict. See ``pdf_attachment`` for raw bytes.
    """
    # Local import avoids a module cycle: lifecycle rendering uses get_logo_html.
    from app.services.lifecycle_emails.render import html_to_text

    return MessageSchema(
        subject=subject,
        recipients=recipients,
        body=html_to_text(html_content),
        alternative_body=html_content,
        subtype=MessageType.plain,
        multipart_subtype=MultipartSubtypeEnum.alternative,
        reply_to=reply_to if reply_to is not None else [],
        headers=headers,
        attachments=attachments if attachments is not None else [],
    )


def pdf_attachment(filename: str, content: bytes):
    """Wrap raw PDF bytes in the shape fastapi-mail accepts as an attachment."""
    from io import BytesIO

    from fastapi import UploadFile
    from starlette.datastructures import Headers

    upload = UploadFile(
        filename=filename,
        file=BytesIO(content),
        headers=Headers({"content-type": "application/pdf"}),
    )
    return {"file": upload, "mime_type": "application", "mime_subtype": "pdf"}


def _get_mail_config() -> ConnectionConfig:
    """Get FastAPI-Mail connection configuration."""
    return ConnectionConfig(
        MAIL_USERNAME=settings.mail_username or "",
        MAIL_PASSWORD=settings.mail_password or "",
        MAIL_FROM=settings.mail_from or settings.mail_username or "noreply@example.com",
        MAIL_PORT=settings.mail_port,
        MAIL_SERVER=settings.mail_server,
        MAIL_FROM_NAME=settings.mail_from_name,
        MAIL_STARTTLS=settings.mail_starttls,
        MAIL_SSL_TLS=settings.mail_ssl_tls,
        USE_CREDENTIALS=settings.mail_use_credentials,
        VALIDATE_CERTS=True,
    )


# A short retry covers transient SMTP/DNS failures on inline sends.
MAIL_SEND_ATTEMPTS = 3
MAIL_RETRY_DELAYS = (1.0, 3.0)

#: Raised only when the server took no letter: no connection or sign-in, or its refusal by code.
_NOT_TAKEN = (
    ConnectionErrors, SMTPHeloError, SMTPNotSupported, SMTPSenderRefused, SMTPRecipientsRefused, SMTPDataError,
)


class MailOutcomeUnknown(Exception):
    """No attempt was confirmed, and one of them may have reached the server: a new send may be a second copy."""


def _not_taken(exc: BaseException | None) -> bool:
    """Whether the server surely did not take the letter. A lost connection or a timeout never says
    so: it can come after the whole letter was sent. Closing the connection can fail over a refusal,
    so the errors before this one are read too."""
    while exc is not None:
        if isinstance(exc, _NOT_TAKEN):
            return True
        exc = exc.__context__
    return False


def _snapshot_attachments(message) -> list:
    """Bytes of each validated ``(UploadFile, meta)`` attachment, read once.

    fastapi-mail's ``attach_file`` closes every attachment's file after reading
    it, so a retry must hand it fresh streams.
    """
    snapshot = []
    for upload, meta in getattr(message, "attachments", None) or []:
        upload.file.seek(0)
        snapshot.append((upload.file.read(), upload.filename, upload.headers, meta))
    return snapshot


def _fresh_attachments(snapshot: list) -> list:
    from io import BytesIO

    from fastapi import UploadFile

    return [
        (UploadFile(file=BytesIO(data), filename=filename, headers=headers), meta)
        for data, filename, headers, meta in snapshot
    ]


async def send_mail(message) -> None:
    """Send one message, retrying transient SMTP/DNS failures. Raises on give-up:
    :class:`MailOutcomeUnknown` when any attempt may have reached the server, else its error."""
    fm = FastMail(_get_mail_config())
    attachments = _snapshot_attachments(message)
    unknown = False
    for attempt in range(1, MAIL_SEND_ATTEMPTS + 1):
        if attachments and attempt > 1:
            message.attachments = _fresh_attachments(attachments)
        try:
            await fm.send_message(message)
            return
        except (ConnectionErrors, SMTPException, OSError, asyncio.TimeoutError) as exc:
            unknown = unknown or not _not_taken(exc)
            if attempt == MAIL_SEND_ATTEMPTS:
                if unknown:
                    raise MailOutcomeUnknown("the mail server may have taken the letter") from exc
                raise
            logger.warning(
                "SMTP send attempt %s/%s failed (%s); retrying",
                attempt,
                MAIL_SEND_ATTEMPTS,
                exc,
            )
            await asyncio.sleep(MAIL_RETRY_DELAYS[attempt - 1])


async def send_verification_email(
    email: str,
    token: str,
    next_path: Optional[str] = None,
    *,
    user_id=None,
) -> bool:
    """
    Send email verification link to user.

    Args:
        email: User's email address
        token: Email verification token

    Returns False when the letter did not go out (failed, or this server sends none to that address): a caller
    that can tell the user does.
    """
    if not should_send_email(email):
        return False
    # The token goes in the FRAGMENT, never the query string. A
    # fragment is not transmitted to the server, so the credential stays out of
    # the nginx access log, Cloudflare's edge log, and product analytics' `$current_url`.
    # `next` is a destination path rather than a credential and stays a normal
    # query param, so server-side redirect handling keeps working.
    query = urlencode({"next": next_path}) if next_path else ""
    verification_link = (
        f"{settings.frontend_url}/verify-email"
        f"{'?' + query if query else ''}"
        f"#{urlencode({'token': token})}"
    )

    from app.services.lifecycle_emails.render import render_transactional_email

    subject = "Verify your Postory email"
    from app.services.transactional_email_tracking import (
        begin_auth_tracking,
        finish_transactional_tracking,
    )

    tracking = begin_auth_tracking(
        user_id=user_id,
        email=email,
        email_type="verification",
        subject=subject,
        template="transactional/verification.html.j2",
        preheader="Confirm your email address to activate your account.",
        sample_url=f"{settings.frontend_url}/verify-email#token=sample-token",
        cta_label="Verify email",
    )
    # Rendering and building belong inside the try: the account is already
    # committed, so a template raise outside it failed the signup with a 500 and
    # the retry then answered "Email already registered"; and a raise after
    # `begin_` left the tracking fact permanently queued (sent_at, no outcome).
    try:
        html_content = render_transactional_email(
            "transactional/verification.html.j2",
            subject=subject,
            context={
                "preheader": "Confirm your email address to activate your account.",
                "cta_url": verification_link,
                "cta_label": "Verify email",
            },
        )
        message = build_multipart_message(
            subject=subject,
            recipients=[email],
            html_content=html_content,
            reply_to=settings.reply_to,
            headers=tracking.headers if tracking else None,
        )
        await send_mail(message)
        finish_transactional_tracking(tracking, sent=True)
        return True
    except Exception:
        finish_transactional_tracking(tracking, sent=False)
        # Never raise — a mail outage must not block registration. logger.error
        # routes to product analytics Error Tracking, so the failure is actually visible
        # instead of vanishing into container stdout.
        # The recipient stays OUT of the message: product analytics is a third-party store
        # with no consent gate on this path, and an address that lands there is
        # not reachable by `delete_person`. user_id keys the event
        # to the account instead.
        logger.error(
            "Failed to send verification email",
            exc_info=True,
            extra={
                "failure_kind": "verification_email_failed",
                "user_id": str(user_id) if user_id else None,
            },
        )
        return False
    except BaseException:
        # A CancelledError on shutdown isn't an "email failure" to swallow, but the
        # fact still has to be terminalized before it propagates.
        finish_transactional_tracking(tracking, sent=False)
        raise


async def send_password_reset_email(
    email: str, token: str, *, user_id=None
) -> None:
    """
    Send password reset link to user.

    Args:
        email: User's email address
        token: Password reset token
    """
    if not should_send_email(email):
        return
    # Fragment, not query string — see send_verification_email. A
    # reset token is a full account takeover for the hour it lives, and it used
    # to be written verbatim into three separate request logs.
    reset_link = f"{settings.frontend_url}/reset-password#{urlencode({'token': token})}"

    from app.services.lifecycle_emails.render import render_transactional_email

    subject = "Reset your Postory password"
    html_content = render_transactional_email(
        "transactional/password_reset.html.j2",
        subject=subject,
        context={
            "preheader": "Use this secure link within one hour.",
            "cta_url": reset_link,
            "cta_label": "Reset password",
        },
    )
    from app.services.transactional_email_tracking import (
        begin_auth_tracking,
        finish_transactional_tracking,
    )

    tracking = begin_auth_tracking(
        user_id=user_id,
        email=email,
        email_type="password_reset",
        subject=subject,
        template="transactional/password_reset.html.j2",
        preheader="Use this secure link within one hour.",
        sample_url=f"{settings.frontend_url}/reset-password#token=sample-token",
        cta_label="Reset password",
    )
    # Build inside the try — see send_verification_email above.
    try:
        message = build_multipart_message(
            subject=subject,
            recipients=[email],
            html_content=html_content,
            reply_to=settings.reply_to,
            headers=tracking.headers if tracking else None,
        )
        await send_mail(message)
        finish_transactional_tracking(tracking, sent=True)
    except Exception:
        finish_transactional_tracking(tracking, sent=False)
        # Never raise — see send_verification_email above.
        logger.error(
            "Failed to send password reset email",
            exc_info=True,
            extra={
                "failure_kind": "password_reset_email_failed",
                "user_id": str(user_id) if user_id else None,
            },
        )
    except BaseException:
        finish_transactional_tracking(tracking, sent=False)
        raise


async def send_backup_failed_email(
    *,
    reason: str,
    filename: str | None = None,
) -> bool:
    """Notify the admin that an auto-backup run failed.

    Bypasses the dev allowlist intentionally: backup failures must be
    actionable everywhere `enable_auto_backups` is on (which is only prod
    today, but staging could enable it later).
    """
    env = (settings.environment or "unknown").lower()
    when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    safe_reason = html.escape(reason or "(no reason given)")
    safe_filename = html.escape(filename) if filename else "—"
    logo = get_logo_html()
    html_content = f"""
    <html>
    <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
        {logo}
        <hr style="border: none; border-top: 1px solid #eee; margin: 16px 0;">
        <h2 style="color: #e05d44;">Auto-backup failed</h2>
        <p>The scheduled database backup did not complete successfully.</p>
        <table style="border-collapse: collapse; max-width: 600px;">
            <tr><td style="padding:8px;border-bottom:1px solid #eee;font-weight:bold;width:140px;">Environment</td>
                <td style="padding:8px;border-bottom:1px solid #eee;">{html.escape(env)}</td></tr>
            <tr><td style="padding:8px;border-bottom:1px solid #eee;font-weight:bold;">Time (UTC)</td>
                <td style="padding:8px;border-bottom:1px solid #eee;">{when}</td></tr>
            <tr><td style="padding:8px;border-bottom:1px solid #eee;font-weight:bold;">Filename</td>
                <td style="padding:8px;border-bottom:1px solid #eee;">{safe_filename}</td></tr>
            <tr><td style="padding:8px;border-bottom:1px solid #eee;font-weight:bold;vertical-align:top;">Reason</td>
                <td style="padding:8px;border-bottom:1px solid #eee;"><pre style="white-space:pre-wrap;margin:0;font-family:Menlo,Consolas,monospace;font-size:12px;">{safe_reason}</pre></td></tr>
        </table>
        <p style="margin-top:20px;color:#555;">Check the error tracker and the Celery logs for the full traceback.</p>
    </body>
    </html>
    """

    msg = MessageSchema(
        subject=f"[Postory {env}] Auto-backup failed",
        recipients=[ADMIN_ALERT_EMAIL],
        body=html_content,
        subtype=MessageType.html,
    )

    try:
        await send_mail(msg)
        return True
    except Exception:
        logger.error("Failed to send backup-failed alert email", exc_info=True)
        return False
