"""The account's interface language: chosen by the user, returned with the profile."""

import re

from app.locales import INTERFACE_LOCALES, SERVER_LINES
from tests.factories import auth_headers, make_user


def test_the_chosen_language_is_saved_and_returned(client, db):
    user = make_user(db, is_email_verified=True)
    headers = auth_headers(user)
    assert client.get("/api/auth/me", headers=headers).json()["locale"] is None

    saved = client.put("/api/auth/profile", json={"locale": "de"}, headers=headers)

    assert saved.status_code == 200
    assert saved.json()["locale"] == "de"
    assert client.get("/api/auth/me", headers=headers).json()["locale"] == "de"


def test_a_language_we_do_not_have_is_refused_and_a_name_change_keeps_the_saved_one(client, db):
    user = make_user(db, is_email_verified=True, locale="es")
    headers = auth_headers(user)

    assert client.put("/api/auth/profile", json={"locale": "sv"}, headers=headers).status_code == 422
    assert client.put("/api/auth/profile", json={"name": "Ada"}, headers=headers).json()["locale"] == "es"


def test_every_interface_language_has_the_servers_lines():
    assert set(SERVER_LINES) == set(INTERFACE_LOCALES)
    for code, lines in SERVER_LINES.items():
        assert lines.keys() == SERVER_LINES["en"].keys(), code
        for key, line in lines.items():
            assert set(re.findall(r"{\w+}", line)) == set(re.findall(r"{\w+}", SERVER_LINES["en"][key])), f"{code} {key}"
