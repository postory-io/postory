"""An installation that brings its own network apps offers the networks it holds keys for, to all its users."""
from types import SimpleNamespace

import pytest

from app.agents.shared import networks as agent_networks
from app.config import settings
from app.mcp.accounts import require_network_open
from app.mcp.errors import Denied
from app.services.networks import registry
from app.services.networks.catalog import networks_catalog

USER, ADMIN = SimpleNamespace(is_admin=False), SimpleNamespace(is_admin=True)


@pytest.fixture(autouse=True)
def own_apps(monkeypatch):
    monkeypatch.setitem(settings.__dict__, "own_network_apps", True)
    for provider in registry.PROVIDERS.values():
        for name in provider.app_settings:
            monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "tiktok_use_sandbox", False)


def _offered(user):
    return {n["platform"] for n in networks_catalog(user)["networks"]}


def test_with_no_keys_only_the_networks_that_need_none_are_offered():
    assert _offered(USER) == _offered(ADMIN) == {"bluesky", "mastodon"}
    assert "linkedin" not in registry.publish_platforms(USER)
    with pytest.raises(Denied):
        require_network_open("x")


def test_a_network_opens_to_everyone_with_both_its_keys_approved_for_us_or_not(monkeypatch):
    monkeypatch.setattr(settings, "tiktok_client_key", "k")
    assert "tiktok" not in _offered(ADMIN)
    monkeypatch.setattr(settings, "tiktok_client_secret", "s")
    monkeypatch.setattr(settings, "postory_telegram_bot_token", "1:t")
    assert _offered(USER) == {"bluesky", "mastodon", "tiktok", "telegram"}
    assert {p.platform for p in agent_networks.providers()} == _offered(USER)
    [tiktok] = [n for n in networks_catalog(USER)["networks"] if n["platform"] == "tiktok"]
    assert tiktok["release"] == "public"
