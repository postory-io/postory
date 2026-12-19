"""Jinja2 rendering for lifecycle emails.

Standalone Environment (not fastapi-mail's built-in template support) so we
render to a string and keep full control of MessageSchema headers.
"""

import hashlib
import hmac
import html as html_module
import re
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape

import app as app_package
from app import theme
from app.config import settings
from app.services.email import get_logo_html
from app.services.lifecycle_emails.campaign import CATEGORY_PRODUCT_ALERTS
from app.services.lifecycle_emails.formatting import letter_date, library_size
from app.services.lifecycle_emails.external_hosts import EXTERNAL_CTA_HOSTS

#: Every folder a letter's template may stand in: an overlay's first, then the core's.
TEMPLATE_DIRS = tuple(Path(root) / "templates" / "email" for root in app_package.__path__)

#: The one letter design (v3, "branded card", picked 2026-09-27;
#: every letter). Its name is not a switch: it is the
#: ``design`` a campaign revision's snapshot and fingerprint carry
#: (``email_content_revisions``) and what the admin preview reports.
EMAIL_DESIGN = "v3"

CATEGORY_LABELS = {
    "onboarding": "onboarding & tips",
    "digest": "reports & digests",
    "alerts": "account alerts",
    "product_alerts": "publishing & account alerts",
    "retention": "account reminders",
    "news": "news & announcements",
}


@lru_cache(maxsize=None)
def _get_env() -> Environment:
    """The Jinja environment every letter renders through.

    ``theme`` / ``theme_dark`` are the app palette (``app.theme``, generated
    from globals.css): a letter paints with them and carries no colour literal.
    """
    env = Environment(
        loader=FileSystemLoader([str(d) for d in TEMPLATE_DIRS]),
        autoescape=select_autoescape(["html", "j2"]),
    )
    env.globals["theme"] = theme.LIGHT
    env.globals["theme_dark"] = theme.DARK
    # The macros (``c.hero``) see globals only, never a letter's context.
    env.globals["frontend_url"] = settings.frontend_url
    env.filters["library_size"] = library_size
    env.filters["letter_date"] = letter_date
    return env


def _with_utm(path: str, campaign_key: str) -> str:
    """``path`` with the letter's utm query, inserted before any ``#fragment``.

    A query after the ``#`` is part of the fragment, which the browser never
    sends, so analytics would see no utm at all. A path with no
    fragment comes out byte-identical to the old concatenation — attribution
    rows and ``email_analytics/purchases.py`` read this exact format.
    """
    base, hash_mark, fragment = path.partition("#")
    sep = "&" if "?" in base else "?"
    return (
        f"{base}{sep}"
        f"utm_source=email&utm_medium=lifecycle&utm_campaign={quote(campaign_key)}"
        f"{hash_mark}{fragment}"
    )


def build_cta_url(path: str, campaign_key: str) -> str:
    """Frontend URL with attribution params for a campaign CTA."""
    return f"{settings.frontend_url}{_with_utm(path, campaign_key)}"


def absolute_cta_url(value: str, campaign_key: str) -> str:
    """An UNTRACKED letter's link, made clickable.

    Callers hand ``send_campaign_email`` bare paths (``/accounts``,
    ``/profile-audit/<id>``) because the tracked branch resolves them through
    ``tracked_cta_url``. When ``_begin_delivery`` yields no tracking token the
    path would reach the letter as a relative href that opens nothing, so a
    value starting with a single ``/`` gets the frontend origin, plus the utm
    query only when it carries none (``tracked_cta_url``'s rule, so it is never
    doubled). Anything else — an absolute frontend URL, an allowlisted payment
    URL, ``""`` — is returned as is.
    """
    if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
        return value
    if "utm_source=" in value:
        return f"{settings.frontend_url}{value}"
    return build_cta_url(value, campaign_key)




def external_cta_allowed(url: str) -> bool:
    """True only for `https://<allowlisted host>/...` with no userinfo or port."""
    value = (url or "").strip()
    if not value.lower().startswith("https://"):
        return False
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc:
        return False
    if "@" in parsed.netloc or "\\" in parsed.netloc:
        return False
    return parsed.hostname in EXTERNAL_CTA_HOSTS and parsed.netloc.lower() == (
        parsed.hostname
    )


def click_signature(token: str, destination: str) -> str:
    """A short HMAC of a click link's token and its ``to``.

    Mail security scanners (Microsoft's) fetch the link
    seconds after delivery with the ``to`` value letter-scrambled; a human's
    browser never alters it. The redirect counts a click only when ``s``
    matches the ``to`` it receives (``track_email_click``).
    """
    message = f"email-click|{token}|{destination}".encode()
    key = settings.jwt_secret_key.encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:16]


def _click_query(token: str, destination: str) -> str:
    return urlencode({"to": destination, "s": click_signature(token, destination)})


def tracked_cta_url(token: str, destination: str, campaign_key: str) -> str:
    """Wrap a frontend CTA in Postory's first-party click redirect.

    An allowlisted external URL (see ``EXTERNAL_CTA_HOSTS``) is passed through
    untouched — no utm params are added to a payment URL — and the redirect
    forwards to it verbatim.
    """
    value = (destination or "").strip()
    if external_cta_allowed(value):
        query = _click_query(token, value)
        return f"{settings.frontend_url.rstrip('/')}/api/email/c/{token}?{query}"
    if value.startswith("/") and not value.startswith("//"):
        local_path = value
    else:
        parsed = urlsplit(value)
        frontend = urlsplit(settings.frontend_url)
        if parsed.netloc != frontend.netloc or parsed.scheme != frontend.scheme:
            local_path = "/app"
        else:
            local_path = parsed.path or "/app"
            if parsed.query:
                local_path += f"?{parsed.query}"
            if parsed.fragment:
                local_path += f"#{parsed.fragment}"

    if "utm_source=" not in local_path:
        local_path = _with_utm(local_path, campaign_key)
    query = _click_query(token, local_path)
    return f"{settings.frontend_url.rstrip('/')}/api/email/c/{token}?{query}"


def unsubscribe_url(token: str, category: str) -> str:
    return f"{settings.frontend_url}/api/unsubscribe?token={token}&type={category}"


def offers_unsubscribe_all(category: str, message_class: str = "product") -> bool:
    """Whether this letter's footer may show "Unsubscribe from all".

    Keyed on the message class first, the category second, because those answer
    different questions and only the first one is about being promotional.

    A `message_class="marketing"` letter always offers it. `?type=all` runs
    `disable_all_marketing`, and `sender._marketing_allowed` makes every
    promotional letter honour that opt-out whatever its category — so the link
    does exactly what it says even on the one marketing letter filed under
    `product_alerts`. Hiding it there would hide a control that works.

    Everything else in `product_alerts` may not. `MARKETING_FIELDS` no longer
    contains `product_alerts_enabled` — that stream carries results the user
    asked for and faults on their own account, so a bulk marketing opt-out must
    not mute it. Offering the link on a *product* letter would confirm "You've
    been unsubscribed" and then keep delivering the very letter it was clicked
    from, which is a worse lie than the one the exclusion was added to stop.
    Those letters keep the per-category footer link (`?type=product_alerts`),
    the settings toggle and the RFC 8058 List-Unsubscribe header, all of which
    do exactly what they say.

    The default is the conservative half of that pair on purpose: a caller that
    forgets to declare a message class can only ever omit the link from a
    `product_alerts` letter, never manufacture one that lies.
    """
    if message_class == "marketing":
        return True
    return category != CATEGORY_PRODUCT_ALERTS


# Chunks that carry no reading value once tags are gone.
_DROP_BLOCKS = re.compile(
    r"<(head|style|script|title)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL
)
# The hidden preheader span duplicates the subject line; in a text part it
# would just look like the email says everything twice.
_PREHEADER = re.compile(
    r"<span[^>]*display:none[^>]*>.*?</span>", re.IGNORECASE | re.DOTALL
)
_LINK = re.compile(r'<a\b[^>]*href=["\'](.*?)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
_BLOCK_END = re.compile(
    r"</(p|div|tr|table|h1|h2|h3|h4|li|blockquote)\s*>", re.IGNORECASE
)
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
# Images carry meaning via alt text — the wordmark is an <img alt="P"> followed
# by the literal "ostory", so dropping it outright would render "ostory".
_IMG = re.compile(r'<img\b[^>]*\balt=["\'](.*?)["\'][^>]*>', re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")
_BLANK_RUN = re.compile(r"\n{3,}")
_TRAILING_WS = re.compile(r"[ \t]+\n")


def html_to_text(html: str) -> str:
    """Derive a readable text/plain twin from rendered email HTML.

    Every email must ship a text part — an HTML-only body is a long-standing
    SpamAssassin signal (MIME_HTML_ONLY). Deriving it here keeps the 24
    campaign templates as the single source of truth rather than making every
    one of them maintain a parallel text version that would drift.

    Links become ``label (url)`` so the unsubscribe and CTA targets survive in
    plain text, which is what a text-only reader actually needs.
    """
    if not html:
        return ""

    text = _DROP_BLOCKS.sub("", html)
    text = _PREHEADER.sub("", text)
    # Keep the destination visible; drop the parens when label == url.
    text = _LINK.sub(
        lambda m: (
            m.group(2).strip()
            if m.group(1).strip() in m.group(2)
            else f"{m.group(2).strip()} ({m.group(1).strip()})"
        ),
        text,
    )
    text = _IMG.sub(lambda m: m.group(1), text)
    text = _BREAK.sub("\n", text)
    text = _BLOCK_END.sub("\n\n", text)
    text = _TAG.sub("", text)
    text = html_module.unescape(text)

    # Collapse the whitespace the table layout leaves behind.
    text = "\n".join(line.strip() for line in text.splitlines())
    text = _TRAILING_WS.sub("\n", text)
    text = _BLANK_RUN.sub("\n\n", text)
    return text.strip()


def render_email(
    template: str,
    *,
    subject: str,
    category: str,
    unsubscribe_token: str,
    context: dict,
    message_class: str = "product",
) -> str:
    """Render a campaign template to a full HTML document.

    ``message_class`` is threaded in rather than derived from ``category``
    because it cannot be: a `product_alerts` letter may be promotional and
    only the campaign knows. It reaches nothing
    but the footer's "Unsubscribe from all" decision — see
    ``offers_unsubscribe_all`` for why that link has to follow the class and not
    the category. Callers that hold a Campaign pass ``campaign.message_class``.
    """
    base_context = {
        "subject": subject,
        "frontend_url": settings.frontend_url,
        "logo_html": get_logo_html(),
        "transactional": False,
        "support_email": settings.support_email,
        "category_label": CATEGORY_LABELS.get(category, category),
        "unsubscribe_url": unsubscribe_url(unsubscribe_token, category),
        # Empty string rather than a dropped key, so the variable stays defined
        # for anything that reads it directly; the footer's `{% if %}` treats
        # it as absent.
        "unsubscribe_all_url": (
            unsubscribe_url(unsubscribe_token, "all")
            if offers_unsubscribe_all(category, message_class)
            else ""
        ),
        "settings_url": f"{settings.frontend_url}/settings?tab=notifications",
        "preheader": "",
    }
    base_context.update(context)
    return _get_env().get_template(template).render(**base_context)


def render_transactional_email(
    template: str,
    *,
    subject: str,
    context: dict,
) -> str:
    """Render account-critical mail in the shared shell without opt-out links."""
    base_context = {
        "subject": subject,
        "preheader": "",
        "frontend_url": settings.frontend_url,
        "logo_html": get_logo_html(),
        "transactional": True,
        "support_email": settings.support_email,
    }
    base_context.update(context)
    return _get_env().get_template(template).render(**base_context)
