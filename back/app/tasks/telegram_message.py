"""One notification row -> one Telegram message. Pure text, no IO.

Split out of ``telegram_send.py`` when step 9's two AI-app notification types
pushed it over the 500-line cap. The seam is IO: everything here turns fields
into a ``parse_mode=HTML`` string and can be tested with no DB, no Redis and no
Telegram; ``telegram_send.py`` keeps the Celery task, the preference checks and
the API call.

The load-bearing property is unchanged and lives here: **every user- or
platform-controlled string is ``html_escape``d before it lands in the HTML**.
Telegram answers 400 on malformed HTML, so an unescaped ``<`` does not render
wrong — it kills the notification and burns five retries.

``telegram_send`` re-exports every name below, because that is where the tests
and the rest of the codebase read them from.
"""

from __future__ import annotations

import re
from typing import Any, Optional
from urllib.parse import urlparse

from app.config import settings
from app.services import telegram as tg
from app.services.networks.registry import PROVIDERS, shareable_handle
from app.tasks import telegram_sale as sale
from app.utils.posts_list_url import posts_list_path


#: Types Telegram never carries: an operator's money alert goes by email
#: (``tasks/admin_alerts``) and stays in the in-app bell.
NOT_PUSHED = frozenset({"admin_billing_alert"})

# Visual prefix per notification type. Keeps the Telegram message scannable in
# a chat list where only the first ~30 chars preview.
_TYPE_ICON = {
    "post_published": "✅",
    "post_failed": "⚠️",
    "scheduled_reminder": "🔔",
    "auto_run_issue": "⚠️",
    "feed_draft": "📰",
    "feed_paused": "⏸️",
    "repeat_paused": "⏸️",
    "mcp_publish": "🤖",
    "mcp_schedule_skipped": "⚠️",
    "mcp_approval_pending": "⏳",
    "webhook_turned_off": "⚠️",
    **sale.ICON,
}
_TYPE_LABEL = {
    "post_published": "Post published",
    "post_failed": "Post failed",
    "scheduled_reminder": "Reminder",
    "auto_run_issue": "Scheduled check problem",
    "feed_draft": "Draft from a feed",
    "feed_paused": "Feeds paused",
    "repeat_paused": "Repeat paused",
    # "AI app" everywhere, never the client's own name: the name comes from the
    # app's DCR registration (attacker-controlled), so the header says what kind
    # of thing did this and the row's own title says which one.
    "mcp_publish": "AI app published",
    "mcp_schedule_skipped": "AI app post not published",
    # Same rule as the two above: the header says what KIND of thing is asking,
    # the row's own title names the app.
    "mcp_approval_pending": "AI app needs your approval",
    "webhook_turned_off": "Webhook turned off",
    **sale.LABEL,
}
#: The same headers when a ``pst_`` key did it (``data.client_kind``): it is no
#: AI app, and the row's own title names which key.
_KEY_TYPE_LABEL = {
    "api_key": {
        "mcp_publish": "Published with an API key",
        "mcp_schedule_skipped": "API-key post not published",
        "mcp_approval_pending": "API key needs your approval",
    },
}

# Notification type → the in-app path the CTA button opens. Every type in
# ``back/contracts/notification_types.json`` needs an entry: a missing one is
# invisible, because it silently falls through to the /calendar default instead
# of erroring. New type ⇒ add it to all three dicts.
#
# The twelve subscription-era ``billing_*`` types were dropped from all three
# dicts: nothing has produced one since the pay-as-you-go
# sunset, and their paths pointed at /settings/subscription, a route that no
# longer exists. Historical rows still render — the in-app bell keeps its cases
# in front/src/components/notifications/NotificationItem.tsx — but a Telegram
# mirror only ever runs at send time, so there was nothing left to mirror.
#: The posts list (the Calendar page's list mode) — where a post's row lands.
_POSTS_LIST = posts_list_path()

_TYPE_CTA_PATH = {
    "scheduled_reminder": "/calendar",
    "post_published": _POSTS_LIST,
    "post_failed": _POSTS_LIST,
    # Fallback only — every auto_run row writes a per-row data["cta"] deep link.
    "auto_run_issue": "/accounts",
    # Fallbacks only — feed rows store data["cta"]: the draft, or the fix
    # (buy credits / the Feeds tab).
    "feed_draft": _POSTS_LIST,
    "feed_paused": "/settings/feeds",
    # Fallback only — every row stores a data["cta"]: the draft the series waits on.
    "repeat_paused": _POSTS_LIST,
    # Fallbacks only - both MCP rows store a per-row data["cta"] pointing at the
    # post (the list focused on it, utils/posts_list_url). Same-origin by design: the X permalink
    # travels in data["external_url"] and renders as a separate link.
    "mcp_publish": _POSTS_LIST,
    "mcp_schedule_skipped": _POSTS_LIST,
    # Fallback only — every row stores a data["cta"] carrying its own proposal
    # (/ai-apps/approve?proposal=<id>). Ten minutes after the row was written
    # that link is dead, so the fallback is the page that lists what is left.
    "mcp_approval_pending": "/ai-apps",
    # Fallback only — the row stores the same path as data["cta"].
    "webhook_turned_off": "/settings/webhooks",
    **sale.CTA_PATH,
}
_DEFAULT_CTA_PATH = "/calendar"

# A stored ``data["cta"]`` is accepted only as a same-origin path: one leading
# slash, then characters legal in a path/query. That excludes a scheme, a
# protocol-relative "//host", a backslash, control characters and the quote that
# would break out of the href attribute — so a bad or tampered row can point the
# button at another page of ours, never off-origin.
_CTA_PATH_RE = re.compile(r"^/[A-Za-z0-9/_\-.~%?&=+,:@#]*$")
_CTA_PATH_MAX = 300

# The only off-origin link a notification may render: the permalink of a post an
# AI app published, on X, Threads or Bluesky. An exact host -> platform-label map
# (the label names the link: "View on Threads →"), mirrored in
# ``front/src/components/notifications/notificationVariant.tsx``
# (``EXTERNAL_URL_PLATFORMS``) and ``app/services/publish/notify.py``
# (``PERMALINK_PLATFORMS``); ``test_external_url_host_maps_mirror`` holds them equal.
_EXTERNAL_URL_PLATFORMS: dict[str, str] = {
    "x.com": "X",
    "www.x.com": "X",
    "twitter.com": "X",
    "www.twitter.com": "X",
    "threads.com": "Threads",
    "www.threads.com": "Threads",
    "threads.net": "Threads",
    "www.threads.net": "Threads",
    "bsky.app": "Bluesky",
    "linkedin.com": "LinkedIn",
    "www.linkedin.com": "LinkedIn",
}
_EXTERNAL_URL_MAX = 300

# Platform id → user-facing label, as the UI writes it.
_PLATFORM_LABEL = {
    "x": "X",
    "twitter": "X",
    "threads": "Threads",
    "bluesky": "Bluesky",
    "linkedin": "LinkedIn",
    "instagram": "Instagram",
    "facebook": "Facebook",
}

# Platform id → profile-URL template, expects a single `{handle}` placeholder
# (already stripped of any leading "@"). Used to make the social-account line
# in the Telegram message tappable so the user can jump straight to their
# profile.
_PLATFORM_PROFILE_URL = {
    "x": "https://x.com/{handle}",
    "twitter": "https://x.com/{handle}",
    "threads": "https://www.threads.com/@{handle}",
    "instagram": "https://www.instagram.com/{handle}",
    "facebook": "https://www.facebook.com/{handle}",
}


def _platform_label(platform: Optional[str]) -> Optional[str]:
    """The UI's label, else the registry's ``network_name`` (a network added
    there is never shown as its lowercase id), else the id itself."""
    if not platform:
        return None
    key = platform.lower()
    provider = PROVIDERS.get(key)
    return _PLATFORM_LABEL.get(key) or (provider.network_name if provider else platform)


def _platform_profile_url(platform: Optional[str], handle: str) -> Optional[str]:
    if not platform or not handle:
        return None
    template = _PLATFORM_PROFILE_URL.get(platform.lower())
    if not template:
        return None
    return template.format(handle=handle)


def _format_account_line(
    platform: Optional[str], username: Optional[str]
) -> Optional[str]:
    """Return the "@username (Platform)" line for the social account, or None
    when neither field is available. The handle is wrapped in an anchor tag
    that links to the public profile when we know the platform's URL pattern."""
    pretty_platform = _platform_label(platform)
    handle = (username or "").lstrip("@").strip()
    handle_html = tg.html_escape(handle) if handle else ""
    if handle:
        url = _platform_profile_url(platform, handle)
        if url:
            handle_html = f'<a href="{tg.html_escape(url)}">@{handle_html}</a>'
        else:
            handle_html = f"@{handle_html}"

    if handle and pretty_platform:
        return f"{handle_html} ({tg.html_escape(pretty_platform)})"
    if handle:
        return handle_html
    if pretty_platform:
        return tg.html_escape(pretty_platform)
    return None


def _stored_cta_path(value: Any) -> Optional[str]:
    """The row's own CTA path, or None when it isn't a safe same-origin path.

    Producers persist a deep link when they have one (``post_failed`` points at
    the exact post, or at /accounts when the token died), which a per-type map
    can't express. But ``data`` is stored JSON and lands in an href, so it is
    validated as a path here rather than trusted as a URL."""
    if not isinstance(value, str):
        return None
    path = value.strip()
    if len(path) > _CTA_PATH_MAX or path.startswith("//"):
        return None
    return path if _CTA_PATH_RE.match(path) else None


def _cta_path(notif_type: str, data: Optional[dict[str, Any]]) -> str:
    """Row-specific path when the producer stored one, else the type's route."""
    return _stored_cta_path((data or {}).get("cta")) or _TYPE_CTA_PATH.get(
        notif_type, _DEFAULT_CTA_PATH
    )


def _stored_external_url(value: Any) -> Optional[str]:
    """A stored ``data["external_url"]``, or None unless it is a post permalink
    on one of ``_EXTERNAL_URL_PLATFORMS``' hosts.

    The one place a notification may link off-origin: an AI-app publish row
    carries the sent post's permalink so the user can see what went out in
    their name. ``_stored_cta_path`` exists because ``data`` is stored JSON that
    lands in an href, and that reasoning does not weaken for a second link - so
    this accepts https only, on an exact listed host only, never a host that
    merely ends in one (``notx.com``, ``x.com.evil.tld``,
    ``threads.com.evil.io``). Anything else renders no link at all rather than
    a link somewhere unknown.

    Mirrored by ``notificationVariant.tsx`` (``externalLink``) and produced by
    ``services/publish/notify.permalink_platform`` - three copies of one host
    map, because each of the three is the last check before a user can tap it.
    """
    if not isinstance(value, str):
        return None
    url = value.strip()
    if len(url) > _EXTERNAL_URL_MAX or not url.startswith("https://"):
        return None
    try:
        parsed = urlparse(url)
    except Exception:  # noqa: BLE001
        return None
    if parsed.scheme != "https":
        return None
    if (parsed.hostname or "").lower() not in _EXTERNAL_URL_PLATFORMS:
        return None
    return url


def _external_url_label(url: str) -> str:
    """The platform a ``_stored_external_url`` lands on ("X", "Threads")."""
    return _EXTERNAL_URL_PLATFORMS[(urlparse(url).hostname or "").lower()]


def _escaped_excerpt(value: Any, budget: int) -> str:
    """Bound escaped HTML without cutting an entity in half."""
    if not isinstance(value, str):
        return ""
    out, size = [], 0
    for char in value:
        escaped = tg.html_escape(char)
        if size + len(escaped) > budget - 1:
            return "".join(out) + "…"
        out.append(escaped)
        size += len(escaped)
    return "".join(out)


def _format_message(
    title: str,
    body: Optional[str],
    notif_type: str,
    data: Optional[dict[str, Any]] = None,
    account_label: Optional[str] = None,
) -> str:
    """Build the HTML message body. Always escape user-supplied content.

    ``account_label`` is shown above the header when the recipient chat is
    linked to more than one Postory account, so the reader can tell which
    Postory account the message belongs to (we use the email there).
    """
    icon = _TYPE_ICON.get(notif_type, "🔔")
    label = _TYPE_LABEL.get(notif_type)
    key_labels = _KEY_TYPE_LABEL.get((data or {}).get("client_kind"))
    if key_labels:
        label = key_labels.get(notif_type, label)
    reply = (data or {}).get("reply_context") if notif_type == "mcp_publish" else None
    if not isinstance(reply, dict):
        reply = None
    if reply is not None:
        label = {"api_key": "Replied with an API key"}.get(
            (data or {}).get("client_kind"), "AI app replied"
        )
    if (
        notif_type == "auto_run_issue"
        and (data or {}).get("kind") == "connection_auth"
    ):
        label = "Account connection problem"
    label = sale.label_for(notif_type, data) or label

    header = f"{icon} <b>{tg.html_escape(label)}</b>" if label else (
        f"{icon} <b>{tg.html_escape(title) or 'Notification'}</b>"
    )

    if reply is not None:
        author = _escaped_excerpt(reply.get("author"), 180)
        target = f"To @{author.lstrip('@')}" if author else "Comment"
        comment = _escaped_excerpt(reply.get("comment"), 600) or "Original comment unavailable."
        text = _escaped_excerpt(reply.get("text"), 1200) or "Published text unavailable."
        rendered_body = f"<b>{target}</b>\n{comment}\n\n<b>Your reply</b>\n{text}"
        client = _escaped_excerpt((data or {}).get("client_name"), 120)
        if client:
            rendered_body = f"Via {client}\n\n{rendered_body}"
    else:
        body_lines: list[str] = []
        # If we have a label header, surface the title as a sub-bold line.
        if label and title:
            body_lines.append(f"<b>{tg.html_escape(title)}</b>")
        if body:
            body_lines.append(tg.html_escape(body))
        rendered_body = "\n".join(body_lines)

    # CTA footer — the destination comes from the row's own `cta` when it has one
    # and from _TYPE_CTA_PATH otherwise; /calendar is only the last resort.
    # A dev or worktree stack can message a real chat: its rows are not in production,
    # so it names itself and never links there. Plain text, because Telegram
    # silently text-ifies http://localhost links.
    base = (settings.frontend_url or "").rstrip("/")
    local = "localhost" in base or "127.0.0.1" in base
    # Escaped like every other value: a deep link carries `&` between query
    # params, which Telegram's HTML parser rejects unescaped.
    cta_url = tg.html_escape(f"{base or settings.public_origin()}{_cta_path(notif_type, data)}")
    if not local:
        cta = f'<a href="{cta_url}">Open in Postory →</a>'
    elif settings.public_origin() != base:
        cta = f"🧪 Local test stack, not {urlparse(settings.public_origin()).hostname}: {cta_url}"
    else:  # an installation of its own that answers on this computer alone
        cta = f"Open in Postory: {cta_url}"
    # Secondary link, never the primary one: the button stays same-origin, and
    # this appears only when the row carries a validated post permalink, and
    # names the platform its host belongs to.
    external = _stored_external_url((data or {}).get("external_url"))
    if external:
        label = _external_url_label(external)
        view = f'<a href="{tg.html_escape(external)}">View on {label} →</a>'
        cta = f"{cta}\n{view}"

    # Social account this notification is about (e.g. "@janet (Threads)").
    # A ``limited_use`` network's handle never renders, whatever the row holds
    # (privacy §14k: this message outlives Disconnect).
    platform = (data or {}).get("social_connection_platform")
    username = shareable_handle(platform, (data or {}).get("social_connection_username"))
    social_line = _format_account_line(
        str(platform or "")[:20] if reply is not None else platform,
        str(username or "")[:80] if reply is not None else username,
    )

    lines: list[str] = []
    if account_label:
        # Multi-Postory-account chat: surface which Postory login it's for.
        account_html = _escaped_excerpt(account_label, 200) if reply is not None else tg.html_escape(account_label)
        lines.append(f"👤 <i>{account_html}</i>")
    if social_line:
        lines.append(f"🔗 {social_line}")
    lines.append(header)
    lines.append("")
    lines.append(rendered_body)
    lines.append("")
    lines.append(cta)
    return "\n".join(lines)
