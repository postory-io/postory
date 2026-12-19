"""Networks this copy has no app of its own for, offered by the Postory Cloud account it is linked to."""

import pytest

from app.config import settings
from app.services import cloud_accounts
from app.services.cloud_link import link as links
from app.services.networks.catalog import networks_catalog
from app.services.networks.registry import connects_on_cloud, network_available
from tests.support.cloud_home import home  # noqa: F401  (fixture import)
from tests.support.concurrency import RACE_MARKS
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = RACE_MARKS


@pytest.fixture(autouse=True)
def own_apps(monkeypatch):
    monkeypatch.setitem(settings.__dict__, "own_network_apps", True)
    for name in ("threads_app_id", "x_client_id", "pinterest_client_id"):
        monkeypatch.setattr(settings, name, None)
    monkeypatch.setattr(settings, "x_client_secret", "s")
    cloud_accounts._offered.clear()
    yield
    cloud_accounts._offered.clear()


def test_a_linked_copy_offers_the_clouds_networks(home, monkeypatch):  # noqa: F811
    assert network_available(home.user, "threads") and connects_on_cloud(home.user, "threads")
    assert not network_available(home.user, "pinterest") and not network_available(None, "threads")
    rows = {row["platform"]: row for row in networks_catalog(home.user)["networks"]}
    assert rows["threads"]["connect_page"] == f"{settings.postory_cloud_url}/settings/channels"
    assert "pinterest" not in rows and "connect_page" not in rows["bluesky"]

    monkeypatch.setattr(settings, "x_client_id", "mine")
    assert network_available(home.user, "x") and not connects_on_cloud(home.user, "x")

    links.disconnect(home.db, home.user)
    assert not network_available(home.user, "threads")


def test_its_connect_flow_is_not_started_here(home):  # noqa: F811
    from app.api.deps import network_gate
    from app.services.coded_http_error import CodedHTTPException

    with pytest.raises(CodedHTTPException) as no:
        network_gate("threads").dependency(home.user)
    assert no.value.status_code == 409 and settings.postory_cloud_url in no.value.detail


def test_an_agent_is_given_the_clouds_page(home):  # noqa: F811
    from app.mcp.reconnect import reconnect_action

    row = home.connection(home.cloud.main)
    url = reconnect_action(row.platform, account=str(row.id), on_cloud=cloud_accounts.on_cloud(row))["reconnect_url"]
    assert url == f"{settings.postory_cloud_url}/settings/channels?connect=threads&reconnect=1&account={row.id}"
    assert cloud_accounts.manage_url(row) == f"{settings.postory_cloud_url}/settings/channels"
    row.token_status = "expired"
    assert cloud_accounts.manage_url(row) == url
