"""MCP tool ``update_notification_settings``: which emails and Telegram alerts
the user gets, the four switches of Settings → General → Notifications.
``get_me`` reads them; ``PATCH
/api/v1/me/notifications`` runs the same operation. The SURFACE; the
work is ``notification_ops.py``.

What each switch stops, read from the senders:
* ``setup_guidance_emails`` — the onboarding category's letters (setup tips,
  connection help; ``lifecycle_emails`` CATEGORY_ONBOARDING);
* ``problem_alert_emails`` — the product-alerts category: a post that failed to
  publish, an account to reconnect or ready after connecting, media library space
  and file deletions, an unfinished checkout, payment recovery
  (``publish_failure_alert``, ``connection_auth_alerts``, ``event_registry``,
  ``media_storage_registry``, ``payment_recovery_emails``);
* ``news_emails`` — news and announcements;
* ``telegram_alerts`` — every in-app notification mirrored to the linked Telegram
  chat (``tasks/telegram_send``). A failed post and an account to reconnect go to
  Telegram when it is linked and on, else by email
  (``telegram_channel.telegram_channel_open``).
The in-app bell has no switch.
"""

from __future__ import annotations

from functools import partial
from typing import Optional

import anyio.to_thread

from app.mcp import notification_ops
from app.mcp.auth import resolve_caller
from app.mcp.registry import SCOPE_DRAFTS, ToolClass, mcp_tool


@mcp_tool(
    scope=SCOPE_DRAFTS, tool_class=ToolClass.WRITE, destructive=True, idempotent=True,
    title="Update notification settings",
)
async def update_notification_settings(
    setup_guidance_emails: Optional[bool] = None,
    problem_alert_emails: Optional[bool] = None,
    news_emails: Optional[bool] = None,
    telegram_alerts: Optional[bool] = None,
) -> dict:
    """Turn the user's Postory emails and Telegram alerts on or off (Settings → Notifications), only on their words; only what is sent changes. [$`setup_guidance_emails`: setup tips, connection help. $]`problem_alert_emails`: about their own account: a failed post, an account to reconnect[$ or ready, media library space and deletions, payment problems$]. [$`news_emails`: Postory news.|`setup_guidance_emails` and `news_emails`: this server sends no such letters.$] `telegram_alerts`: every in-app notification also to their linked Telegram; on and linked, a failed post and an account to reconnect go there instead of email. The user links Telegram at `settings_url`. Already so is success. Answers `get_me`'s `notifications` plus `changed`."""
    caller = resolve_caller()
    changes = {
        "setup_guidance_emails": setup_guidance_emails, "problem_alert_emails": problem_alert_emails,
        "news_emails": news_emails, "telegram_alerts": telegram_alerts,
    }
    return await anyio.to_thread.run_sync(partial(notification_ops.update, caller, changes))
