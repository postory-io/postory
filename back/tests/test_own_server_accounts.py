"""An installation on its own server: who makes its first account, and accounts where no letter can be sent."""
from __future__ import annotations

import pytest

from app import accounts
from app.config import settings
from app.services.llm.local_ai_contracts import BRIDGE_PROVIDERS
from app.models.install_owner import InstallOwner
from app.models.user import User
from app.services import owner
from app.utils.security import emailed_token_digest
from tests.factories import auth_headers, make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401 - registers the fixture
from tests.test_auth_google_route import _configure, _fake_idinfo, _post
from tests.test_x_login import _callback, _exchanged, _fake_exchange, _profile

CODE = "setup-code-of-this-server"
PW = "ValidPass1!"


def _set(monkeypatch, name, value):
    """A setting one edition has as a field and the other as a constant of its class."""
    monkeypatch.setitem(settings.__dict__, name, value)


@pytest.fixture
def own_server(monkeypatch, fake_redis):  # noqa: F811
    _set(monkeypatch, "owner_code", CODE)
    monkeypatch.setattr(settings, "registration_enabled", False)


@pytest.fixture
def no_mail(monkeypatch, fake_redis):  # noqa: F811
    _set(monkeypatch, "sends_letters", False)
    monkeypatch.setattr(settings, "mail_from", None)
    monkeypatch.setattr(settings, "mail_username", None)
    monkeypatch.setattr(settings, "registration_enabled", True)

    async def _never(*a, **kw):
        raise AssertionError("a letter was sent")

    for sender in ("send_verification_email", "send_password_reset_email"):
        monkeypatch.setattr(f"app.services.auth.{sender}", _never)


def _register(client, email="me@example.com", **over):
    return client.post("/api/auth/register", json={"email": email, "password": PW, **over})


def _login(client, email="me@example.com", password=PW):
    return client.post("/api/auth/login", data={"username": email, "password": password})


def test_the_first_account_takes_the_setup_code_and_owns_the_server(client, db, own_server):
    assert client.get("/api/auth/registration-status").json() == {
        "registration_enabled": True, "owner_code_required": True}
    for wrong in ({}, {"owner_code": ""}, {"owner_code": "guess"}, {"owner_code": "код"}):
        refused = _register(client, **wrong)
        assert (refused.status_code, refused.json()["code"]) == (403, "owner_code_refused")
    assert db.query(User).count() == 0

    made = _register(client, owner_code=f" {CODE} ")
    assert (made.status_code, made.json()["is_email_verified"], made.json()["is_admin"]) == (201, True, True)
    user = db.query(User).one()
    assert (user.is_email_verified, user.admitted_unconfirmed) == (False, True)
    assert owner.is_owner(db, user.id)
    assert _login(client).status_code == 200

    # The code opens nothing any more, and the server is closed to everyone else as its setting says.
    assert client.get("/api/auth/registration-status").json() == {
        "registration_enabled": False, "owner_code_required": False}
    assert _register(client, email="second@example.com", owner_code=CODE).status_code == 403


def test_deleting_the_owner_does_not_put_the_server_up_for_taking(client, db, own_server):
    _register(client, owner_code=CODE)
    db.query(User).filter(User.email == "me@example.com").delete()
    db.commit()
    assert db.get(InstallOwner, 1).user_id is None
    assert _register(client, email="second@example.com", owner_code=CODE).status_code == 403


@pytest.mark.parametrize("setup_done", [False, True])
def test_google_and_x_make_no_account_where_registration_is_closed(
    client, db, monkeypatch, own_server, setup_done
):
    if setup_done:
        db.add(InstallOwner(id=1))
        db.commit()
    _configure(monkeypatch, registration=False)
    _fake_idinfo(monkeypatch, {"sub": "g1", "email": "new@example.com", "email_verified": True, "name": "N"})
    assert _post(client).status_code == 403
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email="other@example.com")))
    assert _callback(client).status_code == 403
    assert db.query(User).count() == 0


def test_with_no_mail_an_account_works_at_once_with_its_address_unconfirmed(client, db, no_mail):
    assert _register(client).json()["is_email_verified"] is True
    user = db.query(User).one()
    assert (user.is_email_verified, user.is_admitted, user.email_verification_token) == (False, True, None)
    assert _login(client).status_code == 200
    assert client.get("/api/auth/me", headers=auth_headers(user)).json()["is_email_verified"] is True


def test_with_no_mail_a_lost_password_names_the_command_that_sets_a_new_one(client, db, no_mail):
    _register(client)
    refused = client.post("/api/auth/forgot-password", json={"email": "me@example.com"})
    assert (refused.status_code, refused.json()["code"]) == (503, "mail_not_set_up")
    assert "app.accounts reset-password" in refused.json()["detail"]


def test_an_unconfirmed_address_lets_nobody_else_in(client, db, monkeypatch, no_mail):
    _register(client, email="owner@example.com")
    before = db.query(User).one().password_hash
    # Their mail server came later: the account still works, and still no letter may open it.
    _set(monkeypatch, "sends_letters", True)
    monkeypatch.setattr(settings, "mail_from", "hello@example.com")

    assert client.post("/api/auth/forgot-password", json={"email": "owner@example.com"}).status_code == 200
    _configure(monkeypatch)
    _fake_idinfo(monkeypatch, {"sub": "g1", "email": "owner@example.com", "email_verified": True, "name": "N"})
    google = _post(client)
    _fake_exchange(monkeypatch, _exchanged(_profile(confirmed_email="owner@example.com")))
    x = _callback(client)

    assert (google.status_code, x.status_code) == (409, 409)
    db.expire_all()
    user = db.query(User).one()
    assert (user.google_id, user.x_user_id, user.password_reset_token) == (None, None, None)
    assert user.password_hash == before and user.is_email_verified is False
    assert _login(client, "owner@example.com").status_code == 200


def test_the_servers_own_commands(client, db, monkeypatch, own_server, capsys):
    user = make_user(db, email="Me@example.com", is_email_verified=False, email_verification_token="v", password_reset_token="r")
    db.commit()
    accounts.main(["owner", "me@example.com"])
    db.expire_all()
    assert (user.email_verification_token, user.password_reset_token) == (None, None)  # links mailed before open nothing
    accounts.main(["reset-password", "me@example.com"])
    password = capsys.readouterr().out.strip().rsplit(" ", 1)[1]
    db.expire_all()
    assert (user.is_admin, user.is_admitted, user.is_email_verified) == (True, True, False)
    assert owner.is_owner(db, user.id) and not owner.is_awaited(db)
    assert _login(client, password=password).status_code == 200

    accounts.main(["confirm", "me@example.com"])
    db.expire_all()
    assert user.is_email_verified and user.email_verified_at
    with pytest.raises(SystemExit, match="No account uses"):
        accounts.main(["confirm", "nobody@example.com"])


@pytest.mark.parametrize("path", ["forgot-password", "resend-verification"])
def test_an_account_let_in_while_a_letter_is_asked_for_gets_no_link(client, db, monkeypatch, no_mail, path):
    """The ask read the account before the server's owner let it in: the row is read again under its lock."""
    _set(monkeypatch, "sends_letters", True)
    user = make_user(db, email="me@example.com", is_email_verified=False)
    db.commit()

    def let_in_meanwhile(*a):
        db.execute(User.__table__.update().where(User.id == user.id).values(admitted_unconfirmed=True))
        return True

    monkeypatch.setattr("app.services.auth.try_reserve_email_send", let_in_meanwhile)
    client.post(f"/api/auth/{path}", json={"email": "me@example.com"})
    db.expire_all()
    assert (user.email_verification_token, user.password_reset_token) == (None, None)


def test_only_the_owner_may_spend_the_servers_subscriptions(client, db, monkeypatch, own_server):
    """The choice every run reads is stored for nobody else, and goes with the place."""
    _set(monkeypatch, "LOCAL_AI_FOR_OWNER_ALONE", True)
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    first, other = make_user(db, email="me@example.com"), make_user(db, email="other@example.com")
    db.commit()
    accounts.main(["owner", "me@example.com"])
    db.expire_all()
    on = {"agent_preferences": {"local_subscriptions": {"claude": True}}}

    def save(user, body=on):
        return client.put("/api/creator-settings", json=body, headers=auth_headers(user)).status_code

    def offered(user):
        return client.get("/api/auth/me", headers=auth_headers(user)).json()["local_ai_available"]

    assert (save(first), offered(first)) == (200, True)
    assert (save(other), offered(other)) == (403, False)
    assert save(other, {"agent_preferences": {"local_subscriptions": {"claude": False}}}) == 200

    accounts.main(["owner", "other@example.com"])
    db.expire_all()
    assert (first.is_admin, (first.agent_preferences or {}).get("local_subscriptions")) == (False, None)
    assert (save(first), save(other)) == (403, 200)


def test_a_new_owner_takes_the_server_without_the_former_ones_link_or_sign_ins(db, monkeypatch, own_server):
    """The link made from the server's POSTORY_CLOUD_KEY and the subscriptions signed in here were the
    installation's, lent to its owner: the former owner keeps neither."""
    from app.models.sync import CloudLink
    from app.services.cloud_link import client as cloud_client
    from app.services.llm import local_ai

    first, other = make_user(db, email="me@example.com"), make_user(db, email="other@example.com")
    db.commit()
    accounts.main(["owner", "me@example.com"])
    db.add(CloudLink(user_id=first.id, url="https://cloud.example.com", key="k", state={}, sync_content=True,
                     use_ai=True, from_env=True))
    db.commit()
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    asked = []

    class Bridge:  # the bridge itself: the command passes the providers' own checks to reach it
        @staticmethod
        def sign_in(provider, step, code):
            asked.append((provider, step))
            return {"state": "idle"}

    monkeypatch.setattr(local_ai, "provider", lambda: object())
    monkeypatch.setattr(local_ai, "_module", lambda name: Bridge)
    monkeypatch.setattr(local_ai, "forget_status", lambda: None)
    monkeypatch.setattr(cloud_client.Cloud, "call", lambda self, *a, **k: {})
    dropped = []
    monkeypatch.setattr("app.services.ai_access.drop", lambda: dropped.append(True))

    accounts.main(["owner", "other@example.com"])

    db.expire_all()
    assert db.get(CloudLink, first.id) is None
    assert {p for p, step in asked if step == "logout"} == set(BRIDGE_PROVIDERS)  # Ollama has no sign-in
    assert dropped  # the AI pass was the former owner's account's


def test_a_new_owner_after_the_former_deleted_their_account_finds_no_sign_ins_of_theirs(db, monkeypatch, own_server):
    """The row outlives its user; the subscriptions that user signed in here outlive them too, until signed out."""
    from app.services.llm import local_ai

    first, other = make_user(db, email="me@example.com"), make_user(db, email="other@example.com")
    db.commit()
    accounts.main(["owner", "me@example.com"])
    db.delete(first)
    db.commit()
    monkeypatch.setattr("app.services.llm.local_ai_access.bridge_available", lambda: True)
    asked = []

    class Bridge:
        @staticmethod
        def sign_in(provider, step, code):
            asked.append((provider, step))
            return {"state": "idle"}

    monkeypatch.setattr(local_ai, "provider", lambda: object())
    monkeypatch.setattr(local_ai, "_module", lambda name: Bridge)
    monkeypatch.setattr(local_ai, "forget_status", lambda: None)
    monkeypatch.setattr("app.services.ai_access.drop", lambda: None)

    accounts.main(["owner", "other@example.com"])

    assert owner.is_owner(db, other.id)
    assert {p for p, step in asked if step == "logout"} == set(BRIDGE_PROVIDERS)  # Ollama has no sign-in


@pytest.fixture
def mail(monkeypatch, fake_redis):  # noqa: F811
    """A server that sends letters: what each verification letter carried, by address."""
    _set(monkeypatch, "sends_letters", True)
    sent: dict[str, str] = {}

    async def _send(email, token, next_path=None, *, user_id=None):
        sent[email] = token
        return True

    monkeypatch.setattr("app.services.auth.send_verification_email", _send)
    return sent


def _owner(db) -> User:
    """An owner admitted with the address unconfirmed (registered with the setup code, or by the command)."""
    user = make_user(db, email="owner@example.com", is_email_verified=False, admitted_unconfirmed=True, is_admin=True)
    owner.claim(db, user)
    db.commit()
    return user


def test_an_owner_confirms_the_address_from_the_app_only_where_signed_in(client, db, mail):
    user = _owner(db)
    headers = auth_headers(user)
    assert client.get("/api/auth/me", headers=headers).json()["email_confirmable"] is True

    asked = client.post("/api/auth/confirm-email", headers=headers)
    assert asked.status_code == 200
    token = mail["owner@example.com"]

    # Whoever holds the mailbox, signed out or as somebody else, gets neither the account nor its confirmation:
    # the address may be a slip of the pen.
    other = make_user(db, email="other@example.com")
    for opened in ({}, auth_headers(other)):
        refused = client.get(f"/api/auth/verify-email/{token}", headers=opened)
        assert (refused.status_code, refused.json()["code"]) == (403, "sign_in_to_confirm")
        assert "access_token" not in refused.json()
    db.refresh(user)
    assert user.is_email_verified is False

    done = client.get(f"/api/auth/verify-email/{token}", headers=headers)
    assert done.status_code == 200
    db.refresh(user)
    assert (user.is_email_verified, user.email_verification_token) == (True, None)
    assert client.get("/api/auth/me", headers=headers).json()["email_confirmable"] is False
    assert client.post("/api/auth/confirm-email", headers=headers).json()["code"] == "nothing_to_confirm"


def test_a_second_ask_inside_the_cooldown_keeps_the_link_already_sent(client, db, mail):
    user = _owner(db)
    assert client.post("/api/auth/confirm-email", headers=auth_headers(user)).status_code == 200
    first = mail.pop("owner@example.com")
    assert client.post("/api/auth/confirm-email", headers=auth_headers(user)).status_code == 200
    assert "owner@example.com" not in mail
    db.refresh(user)
    assert user.email_verification_token == emailed_token_digest(first)


def test_a_letter_the_mail_did_not_send_is_an_error_and_can_be_asked_again_at_once(client, db, mail, monkeypatch):
    user = _owner(db)
    failed = []

    async def _refused(email, token, next_path=None, *, user_id=None):
        failed.append(email)
        return False

    monkeypatch.setattr("app.services.auth.send_verification_email", _refused)
    refused = client.post("/api/auth/confirm-email", headers=auth_headers(user))
    assert (refused.status_code, refused.json()["code"]) == (502, "mail_not_sent")

    monkeypatch.setattr("app.services.auth.send_verification_email", lambda *a, **k: _ok(mail, *a))
    assert client.post("/api/auth/confirm-email", headers=auth_headers(user)).status_code == 200
    assert failed == ["owner@example.com"] and "owner@example.com" in mail


async def _ok(sent, email, token, *rest):
    sent[email] = token
    return True


def test_a_confirmed_or_ordinary_account_has_nothing_to_confirm(client, db, mail):
    for user in (make_user(db, email="done@example.com"),
                 make_user(db, email="new@example.com", is_email_verified=False)):
        refused = client.post("/api/auth/confirm-email", headers=auth_headers(user))
        assert refused.status_code in (401, 403, 409)
        assert not mail


def test_with_no_mail_nothing_asks_for_a_confirmation(client, db, no_mail):
    user = _owner(db)
    assert client.get("/api/auth/me", headers=auth_headers(user)).json()["email_confirmable"] is False
    refused = client.post("/api/auth/confirm-email", headers=auth_headers(user))
    assert (refused.status_code, refused.json()["code"]) == (503, "mail_not_set_up")


async def test_a_letter_this_server_does_not_send_to_the_address_is_no_letter_sent(monkeypatch):
    from app.services import email

    monkeypatch.setattr(email, "should_send_email", lambda _to: False)
    assert await email.send_verification_email("anyone@example.com", "token") is False
