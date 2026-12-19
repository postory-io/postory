"""scripts/encrypt_tokens: a token stored as plain text is encrypted once; one already encrypted is left as it is."""

from sqlalchemy import text

from app.models.social_connection import SocialConnection
from app.utils import crypto
from scripts import encrypt_tokens
from tests.factories.connections import make_connection
from tests.factories.users import make_user
from tests.integration.test_rotate_token_encryption_key import _Kept


def _raw(db, connection_id) -> tuple:
    return tuple(db.execute(text("SELECT access_token, refresh_token FROM social_connections WHERE id = :i"),
                            {"i": str(connection_id)}).one())


def test_plain_tokens_are_encrypted_once_and_encrypted_ones_are_left(db, monkeypatch):
    user = make_user(db)
    plain = make_connection(db, user, access_token="a", refresh_token="r")
    kept = make_connection(db, user, access_token="kept access", refresh_token="kept refresh")
    db.flush()
    db.execute(text("UPDATE social_connections SET access_token = 'plain access', refresh_token = 'plain refresh' "
                    "WHERE id = :i"), {"i": str(plain.id)})
    db.commit()
    before = _raw(db, kept.id)
    assert _raw(db, plain.id) == ("plain access", "plain refresh") and before[0].startswith("gAAAAA")

    monkeypatch.setattr(encrypt_tokens, "SessionLocal", lambda: _Kept(db))
    encrypt_tokens.main()

    first = _raw(db, plain.id)
    assert [crypto.decrypt_value(value) for value in first] == ["plain access", "plain refresh"]
    assert all(value.startswith("gAAAAA") for value in first)
    assert _raw(db, kept.id) == before

    encrypt_tokens.main()  # a second run finds nothing to do

    assert _raw(db, plain.id) == first and _raw(db, kept.id) == before
    db.expire_all()
    assert db.get(SocialConnection, plain.id).access_token == "plain access"
    assert db.get(SocialConnection, kept.id).refresh_token == "kept refresh"
