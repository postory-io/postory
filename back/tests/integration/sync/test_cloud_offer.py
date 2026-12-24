"""What Postory Cloud offers a copy that is not linked: the networks the copy has no app for, greyed in Channels,
named by the connect refusal of the chat, MCP and the API; and the link POSTORY_CLOUD_KEY sets, which no one
makes by hand."""

import json

import httpx
import pytest

from app.config import settings
from app.services import cloud_accounts
from app.services.cloud_link import offer
from app.services.networks.catalog import networks_catalog
from tests.support.cloud_home import home  # noqa: F401  (fixture import)
from tests.support.concurrency import RACE_MARKS
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = RACE_MARKS

SOMEONE = type("User", (), {"id": "00000000-0000-0000-0000-000000000001", "is_admin": False})()


@pytest.fixture(autouse=True)
def own_apps(monkeypatch, fake_redis):  # noqa: F811
    """A copy with keys for no network but Bluesky's and Mastodon's own, and no link yet."""
    from app.services.networks import registry

    monkeypatch.setitem(settings.__dict__, "own_network_apps", True)
    for provider in registry.PROVIDERS.values():
        for name in provider.app_settings:
            monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "postory_cloud_key", None)
    monkeypatch.setattr(cloud_accounts, "offered", lambda user: frozenset())
    offer.forget()
    yield
    offer.forget()


def cloud_says(monkeypatch, answer):
    """The cloud's ``GET /api/copy/offer``: a body, a status, or an exception it raises."""
    asked = []

    def reply(request):
        asked.append(str(request.url))
        if isinstance(answer, Exception):
            raise answer
        status, body = answer if isinstance(answer, tuple) else (200, answer)
        return httpx.Response(status, json=body)

    monkeypatch.setattr("app.services.cloud_link.client.http_client",
                        lambda **kw: httpx.Client(transport=httpx.MockTransport(reply), **kw))
    return asked


OFFER = {"offered": True, "networks": ["x", "threads", "bluesky", "linkedin", "instagram", "youtube"], "trial_days": 7}


def test_the_networks_with_no_app_here_are_offered_through_the_cloud(monkeypatch):
    asked = cloud_says(monkeypatch, OFFER)
    offer.refresh()
    offer.refresh()  # within the hour: not asked again
    assert asked == [f"{settings.postory_cloud_url.rstrip('/')}/api/copy/offer"]
    offer.forget()

    found = networks_catalog(SOMEONE)["cloud_offer"]
    assert found["networks"][:2] == ["x", "threads"] and "bluesky" not in found["networks"]
    assert found["trial_days"] == 7 and found["settings_url"].endswith("/settings/cloud")
    assert "x" not in {n["platform"] for n in networks_catalog(SOMEONE)["networks"]}
    # The frozen contract (no user) has none.
    assert "cloud_offer" not in networks_catalog()


@pytest.mark.parametrize("answer", [
    {"offered": False, "networks": [], "trial_days": None},
    (503, {"detail": "down"}),
    httpx.ConnectError("no route"),
    (200, ["not", "an", "offer"]),
])
def test_a_cloud_that_takes_no_copies_or_cannot_be_read_offers_nothing(monkeypatch, answer):
    cloud_says(monkeypatch, answer)
    offer.refresh()
    offer.forget()
    assert offer.for_user(SOMEONE) is None and "cloud_offer" not in networks_catalog(SOMEONE)


@pytest.mark.parametrize("word", ["off", "OFF", "false", "0", "no"])
def test_postory_telemetry_off_never_asks_the_cloud(monkeypatch, word):
    """"off sends nothing": not the weekly ping, and not this hourly read either (a reviewer of v1.7.0 saw it go on)."""
    asked = cloud_says(monkeypatch, OFFER)
    offer.refresh()  # read while it was on
    monkeypatch.setattr(settings, "postory_telemetry", word)
    offer.refresh()
    offer.forget()
    assert len(asked) == 1
    assert offer.for_user(SOMEONE) is None  # the answer read before is dropped, not shown for hours


def test_a_linked_user_and_a_server_linked_by_its_key_get_no_offer(monkeypatch):
    cloud_says(monkeypatch, OFFER)
    offer.refresh()
    offer.forget()
    assert offer.for_user(SOMEONE) is not None
    monkeypatch.setattr(settings, "postory_cloud_key", "pst_server")
    assert offer.for_user(SOMEONE) is None
    monkeypatch.setattr(settings, "postory_cloud_key", None)
    monkeypatch.setattr(cloud_accounts, "offered", lambda user: frozenset({"x"}))
    assert offer.for_user(SOMEONE) is None


def test_asked_to_connect_one_the_chat_mcp_and_api_point_to_postory_cloud(monkeypatch):
    from app.mcp.errors import Denied
    from app.mcp.tools_accounts import _require_connectable

    cloud_says(monkeypatch, OFFER)
    offer.refresh()
    offer.forget()
    with pytest.raises(Denied) as no:
        _require_connectable(SOMEONE, "x")
    assert no.value.code == "network_not_available"
    assert "Postory Cloud" in no.value.message and "7-day free trial" in no.value.message
    assert no.value.fields["settings_url"].endswith("/settings/cloud")
    # TikTok is not in the cloud's offer: the plain refusal.
    with pytest.raises(Denied) as no:
        _require_connectable(SOMEONE, "tiktok")
    assert "Postory Cloud" not in no.value.message and "settings_url" not in no.value.fields


def test_the_chat_is_told_which_networks_go_through_postory_cloud(monkeypatch):
    from app.agents.graph.agent_v2.prompt import closed_networks_line
    from app.services.networks.registry import acting_for

    cloud_says(monkeypatch, OFFER)
    offer.refresh()
    offer.forget()
    with acting_for(SOMEONE):
        line = closed_networks_line()
    through = line.split("only through Postory Cloud: ")[1]
    assert through.startswith("X, Threads") and "/settings/cloud" in through
    assert "TikTok" in line.split("only through")[0]


def test_while_the_server_has_a_key_no_one_links_by_hand(home, monkeypatch):  # noqa: F811
    from app.services.cloud_link import link as links
    from app.services.coded_http_error import CodedHTTPException

    links.disconnect(home.db, home.user)
    monkeypatch.setattr(settings, "postory_cloud_key", "pst_server")
    assert links.view(home.db, home.user)["key_in_settings"] is True
    with pytest.raises(CodedHTTPException) as no:
        links.connect(home.db, home.user, "pst_key")
    assert no.value.status_code == 409 and no.value.code == links.FROM_SETTINGS
    assert links.get(home.db, home.user.id) is None
    # The key itself still links.
    links.connect(home.db, home.user, "pst_server", from_env=True)
    assert links.get(home.db, home.user.id).from_env
    monkeypatch.setattr(settings, "postory_cloud_key", None)
    assert links.view(home.db, home.user)["key_in_settings"] is False


def test_the_offer_is_kept_as_read(monkeypatch, fake_redis):  # noqa: F811
    cloud_says(monkeypatch, {**OFFER, "trial_days": True, "networks": ["x", 3]})
    offer.refresh()
    from app.services.task_redis import get_redis

    assert json.loads(get_redis().get(offer.KEY)) == {"networks": ["x"], "trial_days": None}
