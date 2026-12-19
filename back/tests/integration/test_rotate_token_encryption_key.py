"""The key rotation re-encrypts every EncryptedText column the models have, not only the connection tokens."""

import sys

from cryptography.fernet import Fernet
from sqlalchemy import text

from app.config import settings
from app.models.sync import CloudLink
from app.utils import crypto
from scripts import rotate_token_encryption_key as rotation
from tests.factories.connections import make_connection
from tests.factories.users import make_user


def test_every_encrypted_column_of_the_models_is_found():
    found = rotation.encrypted_tables()
    assert found["social_connections"][1] == ("access_token", "refresh_token", "platform_auth_meta")
    assert found["cloud_links"] == (("user_id",), ("key_encrypted",))
    assert "secret" in found["webhook_endpoints"][1] and "client_secret" in found["mastodon_apps"][1]
    assert {"client_secret", "access_token", "refresh_token", "api_key"} <= set(found["tool_connections"][1])


def _keys(monkeypatch, key, previous=None):
    monkeypatch.setattr(settings, "token_encryption_key", key)
    monkeypatch.setattr(settings, "token_encryption_key_previous", previous)
    monkeypatch.setattr(crypto, "_fernet", None)


class _Kept:
    """The test's session, left open when the script closes it."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    def close(self):
        pass


def test_a_rotation_leaves_nothing_on_the_retired_key(db, monkeypatch):
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    _keys(monkeypatch, old)
    user = make_user(db)
    connection = make_connection(db, user, access_token="network token")
    db.add(CloudLink(user_id=user.id, url="https://postory.io", key="pst_secret", state={}))
    db.commit()

    _keys(monkeypatch, new, old)
    monkeypatch.setattr(rotation, "SessionLocal", lambda: _Kept(db))
    monkeypatch.setattr(sys, "argv", ["rotate", "--execute"])
    assert rotation.main() == 0

    current = Fernet(new.encode())
    token = db.execute(text("SELECT access_token FROM social_connections WHERE id = :i"),
                       {"i": str(connection.id)}).scalar_one()
    key = db.execute(text("SELECT key_encrypted FROM cloud_links WHERE user_id = :u"),
                     {"u": str(user.id)}).scalar_one()
    assert current.decrypt(token.encode()) == b"network token"
    assert current.decrypt(key.encode()) == b"pst_secret"


def test_a_rotation_reads_one_layer_only(db, monkeypatch):
    """A secret that is itself one of our ciphertexts (an outside server may name any string as its secret)
    comes out of a rotation as that same string, never as what it decrypts to."""
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    _keys(monkeypatch, old)
    user = make_user(db)
    theirs = make_connection(db, user, access_token="another account's token")
    db.flush()
    stored = db.execute(text("SELECT access_token FROM social_connections WHERE id = :i"),
                        {"i": str(theirs.id)}).scalar_one()
    named = make_connection(db, user, access_token=stored)
    db.commit()

    _keys(monkeypatch, new, old)
    monkeypatch.setattr(rotation, "SessionLocal", lambda: _Kept(db))
    monkeypatch.setattr(sys, "argv", ["rotate", "--execute"])
    assert rotation.main() == 0

    raw = db.execute(text("SELECT access_token FROM social_connections WHERE id = :i"),
                     {"i": str(named.id)}).scalar_one()
    assert Fernet(new.encode()).decrypt(raw.encode()).decode() == stored
    db.expire_all()
    assert named.access_token == stored and theirs.access_token == "another account's token"
