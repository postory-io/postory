"""Every user-facing URL the MCP server hands out (``app/mcp/links.py``).

The base comes from settings, so each case asserts the suffix and that the
composed URL still starts at the configured frontend — that is what a wrong
``rstrip`` or a stray slash breaks.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.config import settings
from app.mcp.errors import Denied, McpFailure, error_body
from app.mcp.links import (
    accounts_url,
    ai_apps_url,
    api_keys_url,
    begin_call,
    billing_url,
    buy_url,
    buy_url_for_codes,
    draft_url,
    pricing_link_for,
    pricing_url,
)
from app.mcp.reconnect import reconnect_url
from app.services.plan_limits import LimitExceeded


def _base() -> str:
    return settings.frontend_url.rstrip("/")


def test_accounts_url_is_the_accounts_page():
    assert accounts_url() == f"{_base()}/accounts"


def test_api_keys_url_opens_its_settings_section():
    assert api_keys_url() == f"{_base()}/settings/api-keys"


def test_draft_url_focuses_the_post():
    assert draft_url("abc-123") == f"{_base()}/calendar?view=list&focus=abc-123"


def test_billing_url_is_the_route_that_exists():
    # /billing alone is not a route — the page lives at /settings/billing.
    assert billing_url() == f"{_base()}/settings/billing"


def test_pricing_url_is_the_public_pricing_page():
    assert pricing_url() == f"{_base()}/pricing"




# --------------------------------------------------------------------------- #
# ChatGPT purchase links are suppressed (/pricing can start checkout)
# --------------------------------------------------------------------------- #
def _registration(*uris, name="Some app"):
    return {"client_id": "c", "client_name": name, "redirect_uris": list(uris)}


@pytest.mark.parametrize(
    "uris",
    [
        # What every ChatGPT registration in the dev DB carries.
        ("https://chatgpt.com/connector/oauth/Mru4MnurP_wq",),
        ("https://www.chatgpt.com/cb",),
        ("https://platform.openai.com/cb",),
        # Any one OpenAI host is enough to suppress a purchase link.
        ("https://example.com/cb", "https://chatgpt.com/cb"),
    ],
)
def test_a_chatgpt_registration_suppresses_purchase_links(uris):
    assert pricing_link_for(_registration(*uris)) is True


@pytest.mark.parametrize(
    "registration",
    [
        _registration("https://claude.ai/api/mcp/auth_callback", name="Claude"),
        _registration("http://localhost:55309/callback", name="Claude Code"),
        _registration("http://127.0.0.1:50354/callback/x", name="Codex"),
        _registration("https://grok.com/connectors-oauth-exchange-code/", name="Grok"),
        # The name is self-declared, so it decides nothing.
        _registration("https://evil.example/cb", name="ChatGPT"),
        # A look-alike host is not a subdomain.
        _registration("https://notchatgpt.com/cb"),
        _registration("https://chatgpt.com.evil.example/cb"),
        {"client_id": "c"},
        {"client_id": "c", "redirect_uris": "https://chatgpt.com/cb"},
    ],
)
def test_every_other_registration_keeps_billing(registration):
    assert pricing_link_for(registration) is False


def test_a_swept_registration_suppresses_purchase_links():
    """No row to read — it could be ChatGPT, so no purchase link is safe."""
    assert pricing_link_for(None) is True


def test_reconnect_url_is_the_accounts_url():
    assert reconnect_url() == accounts_url()


# --------------------------------------------------------------------------- #
# The remedy every refusal the user can clear carries (`errors.remedy_for`)
# --------------------------------------------------------------------------- #
def _limit(code: str) -> LimitExceeded:
    return LimitExceeded(
        code=code, metric="credits", current=1, limit=0, plan="free",
        upgrade_message="You've run out.",
    )


def test_another_limit_carries_no_billing_link():
    assert "buy_url" not in error_body(_limit("publishing_limit"))


def test_a_suspended_connection_says_how_to_reactivate_it():
    body = error_body(_limit("connection_suspended"))
    assert body["connect_url"] == accounts_url()
    assert "disconnect another channel" in body["hint"]
    assert accounts_url() in body["hint"]


def test_a_raise_site_hint_wins_over_the_generic_remedy():
    body = error_body(
        McpFailure("no", code="connection_suspended", hint="Do this instead.")
    )
    assert body["hint"] == "Do this instead."
    assert body["connect_url"] == accounts_url()


def _missing(held: set[str], wanted: str) -> str:
    from app.mcp.registry import require_scope

    with pytest.raises(Denied) as raised:
        require_scope(SimpleNamespace(scopes=frozenset(held), key_kind=None), wanted)
    return raised.value.message


def test_refusal_navigation_uses_current_page_names():
    """AI-app permissions stay on MCP; Settings has its own API-key section.

    Refusals must not send someone through the former Settings → MCP page.
    """
    from app.mcp.gates import ACCESS_PAUSED_MESSAGE
    from app.mcp.scopes import SCOPE_DATA, SCOPE_PUBLISH

    messages = (
        ACCESS_PAUSED_MESSAGE,
        _missing(set(), SCOPE_PUBLISH),
        _missing({"postory:read", "postory:drafts"}, SCOPE_DATA),
    )
    for message in messages:
        assert "Settings → MCP" not in message
        assert "Postory under AI apps" not in message


def test_a_switchable_permission_sends_the_user_to_the_page_with_the_switch():
    """An OPTIONAL row is a checkbox the user can tick, and ticking it reaches
    the app on its next refresh — so the refusal names the row and the page."""
    from app.mcp.scopes import SCOPE_DATA, label

    message = _missing({"postory:read", "postory:drafts"}, SCOPE_DATA)

    assert f'"{label(SCOPE_DATA)}"' in message
    assert "Postory under Settings → AI agents" in message


def test_an_always_on_permission_does_not_send_the_user_to_a_page_with_no_switch():
    """"Postory drafts" is a checkbox NOWHERE (``mcp_grants.grantable_scopes``
    drops it), so the only way through is re-adding the app in the AI client.

    Naming the Postory AI apps page here would send someone to look for a switch
    that is not on it — which is the same failure as the renamed-page one above,
    one page later. Asserted so the blanket "every refusal names the page" rule
    is not restored over this branch.
    """
    from app.mcp.scopes import SCOPE_DRAFTS, SCOPE_PUBLISH, label

    # Publish needs drafts first (``PREREQUISITES``), so an empty grant refuses
    # on the always-on row, not on the optional one.
    message = _missing(set(), SCOPE_PUBLISH)

    assert f'"{label(SCOPE_DRAFTS)}"' in message
    assert "add it again" in message
    assert "AI apps" not in message


def _refusal_body(held: set[str], wanted: str) -> dict:
    from app.mcp.registry import require_scope

    with pytest.raises(Denied) as raised:
        require_scope(SimpleNamespace(scopes=frozenset(held), key_kind=None), wanted)
    return error_body(raised.value)


def test_a_switchable_scope_refusal_carries_the_page_and_a_one_retry_rule():
    """MCP Wave A B4: ``scope_required`` had no link and no stop
    rule, so an agent retried it. An optional row now carries ``settings_url``
    and a one-retry hint — which also names re-adding the app, because a box
    that is already ticked is a registration that never asked for the scope."""
    from app.mcp.scopes import SCOPE_DATA, SCOPE_PUBLISH

    assert ai_apps_url() == f"{_base()}/ai-apps"
    for held, wanted in (
        ({"postory:read", "postory:drafts"}, SCOPE_DATA),
        ({"postory:read", "postory:drafts"}, SCOPE_PUBLISH),
    ):
        body = _refusal_body(held, wanted)
        assert body["required_scope"] == wanted
        assert body["settings_url"] == ai_apps_url()
        assert "Retry once" in body["hint"]
        assert "if it is already ticked" in body["hint"]
        assert "add it again" in body["hint"]
        assert "do not retry in a loop" in body["hint"]


def test_an_always_on_scope_refusal_has_no_page_and_says_re_add():
    """The always-on rows are a switch nowhere, so no ``settings_url``."""
    from app.mcp.scopes import SCOPE_DRAFTS

    body = _refusal_body({"postory:read"}, SCOPE_DRAFTS)
    assert body["required_scope"] == SCOPE_DRAFTS
    assert "settings_url" not in body
    assert body["hint"].startswith("Tell the user to remove Postory")


def test_publish_with_nothing_held_is_refused_on_its_drafts_prerequisite():
    """``required_for`` walks prerequisites first, so an empty grant asking for
    publish is refused on always-on DRAFTS — never on publish itself, and so
    with no page link. Named for what it covers."""
    from app.mcp.scopes import SCOPE_DRAFTS, SCOPE_PUBLISH

    body = _refusal_body(set(), SCOPE_PUBLISH)
    assert body["required_scope"] == SCOPE_DRAFTS
    assert "settings_url" not in body


class _OneUserDb:
    """Enough of a session for ``require_writer``'s single lookup."""

    def __init__(self, user):
        self._user = user

    def query(self, *_args):
        return self

    def filter(self, *_args):
        return self

    def first(self):
        return self._user


def test_a_blocked_account_points_at_support_and_invents_no_url():
    """No page clears a moderation state, so the remedy is words, not a link."""
    from app.api.deps import BLOCKED_STATUSES
    from app.mcp.gates import require_writer

    blocked = SimpleNamespace(status=sorted(BLOCKED_STATUSES)[0])
    with pytest.raises(Denied) as raised:
        require_writer(_OneUserDb(blocked), SimpleNamespace(user_id=uuid4()))

    body = error_body(raised.value)
    assert body["code"] == "account_blocked"
    assert settings.support_email in body["hint"]
    assert "http" not in body["hint"] and "connect_url" not in body


