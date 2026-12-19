"""A copy's weekly ping (tasks/copy_ping.py): what it sends, once a week, never with POSTORY_TELEMETRY=off or in the
cloud, and a failure that waits a day in silence."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app import edition
from app.config import settings
from app.models.sync import CloudLink
from app.tasks import copy_ping
from tests.factories import make_user

pytestmark = pytest.mark.db

URL = "https://cloud.example.test/api/copy/ping"


class _Redis:
    def __init__(self):
        self.ttl = {}

    def exists(self, key):
        return key in self.ttl

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.ttl:
            return False
        self.ttl[key] = ex
        return True


@pytest.fixture()
def copy(monkeypatch):
    """An open copy whose ping is on, with its own Redis."""
    redis = _Redis()
    monkeypatch.setattr(edition, "CLOUD", False)
    monkeypatch.setattr(settings, "postory_telemetry", "on")
    monkeypatch.setattr(settings, "postory_cloud_url", "https://cloud.example.test/")
    monkeypatch.setattr(settings, "app_version", "1.4.0")
    monkeypatch.setattr("app.services.task_redis.get_redis", lambda: redis)
    return redis


@pytest.mark.parametrize("count, bucket", [(0, "0"), (1, "1"), (2, "2-5"), (5, "2-5"), (6, "6-20"), (20, "6-20"),
                                           (21, "21+"), (5000, "21+")])
def test_the_count_of_accounts_goes_out_only_as_a_bucket(count, bucket):
    assert copy_ping.users_bucket(count) == bucket


def test_a_copy_sends_its_five_fields_once_a_week(copy, mock_http, db):
    users = [make_user(db) for _ in range(3)]
    db.add(CloudLink(user_id=users[0].id, url="https://cloud.example.test", key="pst_x", state={}))
    db.commit()
    route = mock_http.post(URL).mock(return_value=httpx.Response(204))

    assert copy_ping.ping() is True
    assert copy_ping.ping() is False  # the week is not up
    assert route.call_count == 1
    sent = json.loads(route.calls[0].request.content)
    assert sent == {"install_id": copy_ping.install_id(), "version": "1.4.0", "edition": "open", "linked": True,
                    "users_bucket": "2-5"}
    assert len(sent["install_id"]) == 32 and settings.jwt_secret_key not in sent["install_id"]
    assert copy.ttl[copy_ping.SENT_KEY] == copy_ping.WEEK


@pytest.mark.parametrize("word", ["off", "OFF", " false ", "0", "no"])
def test_postory_telemetry_off_sends_nothing(copy, mock_http, monkeypatch, word):
    monkeypatch.setattr(settings, "postory_telemetry", word)
    route = mock_http.post(URL).mock(return_value=httpx.Response(204))
    assert copy_ping.ping() is False
    assert route.call_count == 0 and copy.ttl == {}


def test_the_cloud_never_pings_itself(copy, mock_http, monkeypatch):
    monkeypatch.setattr(edition, "CLOUD", True)
    route = mock_http.post(URL).mock(return_value=httpx.Response(204))
    assert copy_ping.ping() is False
    assert route.call_count == 0


@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), httpx.Response(503)])
def test_a_failed_ping_is_a_warning_and_waits_a_day(copy, mock_http, caplog, answer):
    route = mock_http.post(URL)
    route.mock(side_effect=answer) if isinstance(answer, Exception) else route.mock(return_value=answer)
    with caplog.at_level(logging.WARNING, logger="app.tasks.copy_ping"):
        assert copy_ping.ping() is False
    assert "weekly ping" in caplog.text
    assert copy.ttl[copy_ping.SENT_KEY] == copy_ping.AFTER_FAILURE
    assert copy_ping.ping() is False and route.call_count == 1
