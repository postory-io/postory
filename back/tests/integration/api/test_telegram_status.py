"""``GET /api/telegram/status`` says whether this server has a Telegram bot, so a server with none offers none."""

import pytest

from app.config import settings
from tests.factories import auth_headers, make_user


@pytest.mark.parametrize("token, available", [("123:abc", True), (None, False)])
def test_the_status_says_whether_a_bot_is_there(client, db, monkeypatch, token, available):
    monkeypatch.setattr(settings, "postory_telegram_bot_token", token)
    user = make_user(db)
    answer = client.get("/api/telegram/status", headers=auth_headers(user))
    assert answer.status_code == 200
    assert (answer.json()["connected"], answer.json()["available"]) == (False, available)
