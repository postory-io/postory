"""Every Postory URL the MCP server hands a user, composed in one place.

A tool that tells the agent something only the user can finish — reconnect an
account, open a draft, buy credits — also hands over the link to the page that
finishes it. Those links were being spelled out at each call site, and one of
them spelled a page that does not exist, so the frontend base, the trailing
slash and the path of each page live here instead.

Our own strings only: nothing here interpolates a handle or anything else a
user or platform supplied (``errors`` module docstring, prompt-injection rule
5). ``post_id`` is ours — a UUID we issued, not user text.

Imports ``settings`` and the stdlib-only ``utils/posts_list_url`` and nothing
else on purpose: ``reconnect`` and the tool
modules import this, so it must stay a leaf.

**The buy link depends on the app asking**. OpenAI's app
rules forbid selling credits inside a ChatGPT app, even through a link to a
checkout. Both Pricing and Billing can start checkout, so a ChatGPT
connection gets no purchase link; every other client keeps Billing. Which one is
decided per call from the DCR registration the grant was made for
(:func:`pricing_link_for`, read by ``auth`` on the snapshot it already loads)
and put in effect by the registry wrapper (:func:`begin_call`); every refusal
then spells it through :func:`buy_url`, never :func:`billing_url` directly.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Iterable, Optional
from urllib.parse import quote, urlsplit
from app.edition_text import SELLS
from app.utils.posts_list_url import posts_list_path, posts_list_post_path

#: The machine code that means "this account is out of credits" — the one
#: refusal a Billing link belongs on (``import_ops.credit_limit``).
CREDIT_LIMIT_CODES = frozenset({"credit_limit", "trial_limit", "plan_limit", "subscription_required"})

#: Hosts a ChatGPT registration's ``redirect_uris`` sit on (dev DB, 2026-09-24:
#: every ChatGPT client registered ``https://chatgpt.com/connector/oauth/…``).
#: A redirect URI is where the authorization code is delivered, so unlike the
#: self-declared ``client_name`` it cannot be claimed by an app that does not
#: control the host. A subdomain counts.
OPENAI_REDIRECT_HOSTS = frozenset({"chatgpt.com", "openai.com"})

#: This call suppresses purchase links for ChatGPT (:func:`begin_call`). Set by the
#: registry wrapper in the awaiting coroutine, so a refusal built in a worker
#: thread reads it too (anyio copies the context in). Outside a tool call it is
#: False: Billing, as before.
_PRICING_LINK: ContextVar[bool] = ContextVar("mcp_pricing_link", default=False)


def _base() -> str:
    from app.config import settings

    return settings.frontend_url.rstrip("/")


def accounts_url() -> str:
    """The Channels page — where a user reconnects a dead token."""
    return f"{_base()}/accounts"


def connect_url(
    network: str, *, reconnect: bool = False, auth_variant: Optional[str] = None,
    account: Optional[str] = None, on_cloud: bool = False,
) -> str:
    """Settings → Channels with that network's connect flow opened
    (``?connect=<tile>``, ``front/src/app/[lang]/settings/channels/page.tsx``).
    ``network`` is a registry platform name the caller already checked.
    ``reconnect`` adds ``&reconnect=1``: the page opens the flow as
    its own Reconnect button does, past the plan's account cap (the account
    is already counted; the callback updates it by its platform id).
    ``auth_variant`` is the row's way in (``instagram_auth_variant``): an
    Instagram row connected by Instagram login opens that tile
    (``instagram_standalone``), not the via-Facebook one.
    ``account`` (a reconnect's connection id) adds ``&account=<id>``: the drawer
    starts on that account — a Mastodon account's own server, where a blank one
    signs in at mastodon.social as another account.
    ``on_cloud``: the same page of Postory Cloud, for a copy whose account is connected there."""
    tile = "instagram_standalone" if (
        network == "instagram" and auth_variant == "instagram_login"
    ) else network
    if on_cloud:
        from app.services.cloud_accounts import channels_page

        page = channels_page()
    else:
        page = channels_url()
    url = f"{page}?connect={tile}"
    if reconnect:
        url += "&reconnect=1" + (f"&account={quote(str(account), safe='')}" if account else "")
    return url


def channels_url() -> str:
    """Settings → Channels — every connected account, where the user connects,
    reconnects and disconnects one. No MCP tool disconnects an account (its data
    goes with it); ``list_accounts`` hands this link
    (``manage_url``)."""
    return f"{_base()}/settings/channels"


def notifications_url() -> str:
    """Settings → General, whose Notifications section holds the email and
    Telegram switches and links Telegram (``get_me``'s ``notifications``,
    ``update_notification_settings``)."""
    return f"{_base()}/settings/general"


def ai_apps_url() -> str:
    """The AI apps page — where a user ticks an optional permission for an app."""
    return f"{_base()}/ai-apps"


def api_keys_url() -> str:
    """Settings → API keys — where a user creates a key or edits what one may do."""
    return f"{_base()}/settings/api-keys"


def approval_url(proposal_id) -> str:
    """The browser-approval page for one pending proposal
    (``/ai-apps/approve?proposal=<id>``, ``McpApprovalScreen``). ``proposal_id``
    is ours — ``confirm_store.mint_proposal``'s ``token_urlsafe(32)`` — and the
    reply card rebuilds its link through here (``widgets/payloads_replies.py``)."""
    return f"{_base()}/ai-apps/approve?proposal={proposal_id}"


def draft_url(post_id) -> str:
    """The posts list (the Calendar page's list mode), on the post's tab and
    focused on it (``utils/posts_list_url``)."""
    return f"{_base()}{posts_list_post_path(post_id)}"


def published_url() -> str:
    """The posts list on its Published tab (``/calendar?view=list&status=published``):
    each sent post's menu edits it on its network or deletes it there, by the
    user's hand (no AI app deletes from a network)."""
    return f"{_base()}{posts_list_path(status='published')}"


def archive_url() -> str:
    """The posts list on its Archive tab (``/calendar?view=list&status=archived``)
    — where a user restores an archived post that never went out or deletes it
    for good, by hand (no AI app deletes permanently). One that
    went out is listed under Published, not here."""
    return f"{_base()}{posts_list_path(status='archived')}"


def studio_url(session_id) -> str:
    """One Studio chat (``/studio/<session id>``) — where a ``generate_post``
    run reads in full (``front/src/app/[lang]/(protected)/studio/[id]``)."""
    return f"{_base()}/studio/{session_id}"


def ai_instructions_url() -> str:
    """Settings → AI instructions — the writer and assistant instructions
    (``get_instructions`` / ``update_instructions`` read and change them)."""
    return f"{_base()}/settings/ai-instructions"


def channel_settings_url(connection_id) -> str:
    """One account's own page (``/accounts/<connection id>``): its writer
    instructions, its writing profile and the switch that fits drafts to it."""
    return f"{_base()}/accounts/{connection_id}"


def account_data_url(connection_id, *, replies: bool = False) -> str:
    """One account's posts, or the replies people left on them (``/accounts/<connection id>/data``,
    ``?tab=received_replies``): the posts and reply cards' "Open posts" / "Open replies"."""
    return f"{_base()}/accounts/{connection_id}/data" + ("?tab=received_replies" if replies else "")


def analytics_url(connection_id=None) -> str:
    """Analytics, on one account when named (``?account=<connection id>``, ``useAnalytics``)."""
    return f"{_base()}/analytics" + (f"?account={connection_id}" if connection_id else "")


def connectors_url() -> str:
    """Settings → Connectors — the user's own outside services (ElevenLabs, Suno …)."""
    return f"{_base()}/settings/connectors"


def skills_url() -> str:
    """Settings → Skills — where a user makes and edits skills (saved instructions;
    ``list_skills`` reads them)."""
    return f"{_base()}/settings/skills"


def elements_url() -> str:
    """Settings → Elements — where a user makes and edits the texts and images
    ``@slug`` stands for (``list_elements`` reads them)."""
    return f"{_base()}/settings/elements"


def billing_url() -> str:
    """The Billing page — where a user buys credits.

    ``/settings/billing``; ``/billing`` alone is not a route.
    """
    return f"{_base()}/settings/billing"


def pricing_url() -> str:
    """The public pricing page (it can start checkout; never sent to ChatGPT)."""
    return f"{_base()}/pricing"


def pricing_link_for(client_data) -> bool:
    """Whether purchase links must be suppressed for this registration.

    OpenAI-hosted redirect URIs identify ChatGPT, not the self-declared name.
    An unavailable registration fails closed because it could be ChatGPT.
    The legacy field name remains in existing grant snapshots and tokens.
    """
    if client_data is None:
        return True
    uris = client_data.get("redirect_uris") if isinstance(client_data, dict) else None
    for uri in uris if isinstance(uris, list) else ():
        try:
            host = (urlsplit(str(uri)).hostname or "").lower()
        except ValueError:
            continue
        if any(host == h or host.endswith(f".{h}") for h in OPENAI_REDIRECT_HOSTS):
            return True
    return False


def begin_call(*, pricing_link: bool) -> None:
    """Put this tool call's buy link in effect (the registry wrapper, per call).

    No reset token, the way ``identity.begin`` has none: every call sets it
    before anything else, so a value left by an earlier call is replaced.
    """
    _PRICING_LINK.set(bool(pricing_link))


def purchase_links_allowed() -> bool:
    """ChatGPT must not receive links that sell digital credits or upgrades; an edition that sells
    nothing gives none to any client."""
    return SELLS and not _PRICING_LINK.get()


def buy_url() -> Optional[str]:
    """Billing for other clients; no purchase URL for ChatGPT."""
    return billing_url() if purchase_links_allowed() else None


def buy_hint() -> str:
    """Our purchase instruction, only on clients whose policy allows it."""
    return "Plans and credits are at buy_url." if purchase_links_allowed() else ""


def trial_open(user) -> bool:
    """Whether ``user`` may still start the free trial (``extra_credits.trial_open``)."""
    from app.services.plan_limits.extra_credits import trial_open as still_open

    return still_open(user)


def credits_way(user, *, short_by: float = 0) -> str:
    """What brings ``user`` credits on the page at ``buy_url``, after "the user": a pack only
    where Billing sells them one (``extra_credits.can_purchase``), the free trial while they have it.
    ``short_by``: the credits one action still needs; a trial that gives fewer is no way to it.
    Was "buys credits" for everyone, which Billing refuses to a trial and to an account with no plan."""
    from app.plans import TRIAL_CREDITS, TRIAL_DAYS
    from app.services.plan_limits.extra_credits import can_purchase

    _allowed, why_not = can_purchase(user)
    if why_not == "trial":
        return "starts their paid plan now"
    if why_not == "payment_due":
        return "pays their last plan invoice"
    if why_not == "payment_processing":
        return "sees their plan's payment, which the bank is still confirming"
    ways = [f"starts the free {TRIAL_DAYS}-day trial"] if short_by <= TRIAL_CREDITS and trial_open(user) else []
    if why_not is None:
        ways.append("buys credits")
    return " or ".join(ways) or "chooses a plan"


def calendar_url() -> str:
    """The calendar in its week view (``/calendar?view=week``) — the "Open
    calendar" link of the scheduled-posts card (``widgets/payloads.py``).
    There is no ``/planner`` route; the week view is ``URL_TO_VIEW["week"]``
    in ``front/src/app/[lang]/(protected)/calendar/_lib/types.ts``."""
    return f"{_base()}/calendar?view=week"


def media_library_url() -> str:
    """The media library page (``/media-library``) — the one place a user
    deletes library files to free room (no MCP tool or API route does)."""
    return f"{_base()}/media-library"




def buy_url_for_codes(codes: Iterable[Optional[str]]) -> dict:
    """``{"buy_url": …}`` when any code is a credit-limit code, else ``{}``."""
    return (
        {"buy_url": buy_url()}
        if purchase_links_allowed() and any(code in CREDIT_LIMIT_CODES for code in codes)
        else {}
    )


__all__ = [
    "CREDIT_LIMIT_CODES",
    "account_data_url",
    "accounts_url",
    "ai_apps_url",
    "analytics_url",
    "approval_url",
    "begin_call",
    "billing_url",
    "elements_url",
    "buy_hint",
    "buy_url",
    "buy_url_for_codes",
    "calendar_url",
    "connect_url",
    "connectors_url",
    "credits_way",
    "draft_url",
    "media_library_url",
    "pricing_link_for",
    "purchase_links_allowed",
    "pricing_url",
    "published_url",
    "skills_url",
    "studio_url",
    "trial_open",
]
