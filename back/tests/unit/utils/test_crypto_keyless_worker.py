"""A keyless worker reads encrypted columns opaquely and never writes plaintext.

The agent-worker runs with no TOKEN_ENCRYPTION_KEY by design
(``config.py``'s role validator). A Studio draft save in the agent-worker loads
the connection row, which used to log "TOKEN_ENCRYPTION_KEY is not set" as an
ERROR (the 2026-11-20 13:10Z alarm). There a read now hands the ciphertext back
silently and a plaintext write raises; keyed processes and a keyless api role
(dev/test stacks) are unchanged.
"""

from __future__ import annotations

import logging
import uuid

import pytest
from sqlalchemy import text

import app.utils.crypto as crypto
from app.config import settings
from app.models.post import Post
from app.models.social_connection import SocialConnection
from app.models.user import User
from app.services.studio_drafts import save_session_post, update_session_draft
from tests.factories import make_x_connection

NO_KEY = "TOKEN_ENCRYPTION_KEY is not set"
TOKEN = "gAAAAABfakeciphertextthatstaysopaque=="


@pytest.fixture(autouse=True)
def _fresh_crypto(monkeypatch):
    """Each case starts with crypto's module caches empty."""
    monkeypatch.setattr(crypto, "_fernet", None)
    monkeypatch.setattr(crypto, "_warned_no_key", False)
    monkeypatch.setattr(crypto, "_warned_undecryptable", False)


def _go_keyless(monkeypatch, role: str) -> None:
    monkeypatch.setattr(settings, "token_encryption_key", None)
    monkeypatch.setattr(settings, "service_role", role)
    monkeypatch.setattr(crypto, "_fernet", None)


def _raw_tokens(db, connection_id) -> tuple:
    return tuple(
        db.execute(
            text(
                "SELECT access_token, refresh_token, platform_auth_meta "
                "FROM social_connections WHERE id = :id"
            ),
            {"id": connection_id},
        ).one()
    )


def test_keyless_agent_worker_studio_save_and_edit_log_no_error(db, user, monkeypatch, caplog):
    import app.services.posts.created_event as created_event

    monkeypatch.setattr(created_event, "analytics_capture", lambda **kw: None)
    connection = make_x_connection(
        db, user, access_token="access-tok", platform_auth_meta='{"pds": "x"}'
    )
    connection_id, user_id = connection.id, user.id
    db.commit()
    before = _raw_tokens(db, connection_id)
    assert before[0].startswith("gAAAAA")  # stored encrypted under the test key
    db.expunge_all()  # a worker's session starts empty
    user = db.get(User, user_id)

    _go_keyless(monkeypatch, "agent-worker")
    caplog.set_level(logging.DEBUG, logger="app.utils.crypto")

    session_post = {
        "id": str(uuid.uuid4()),
        "post": "one short post",
        "parts": None,
        "model": None,
        "social_connection_id": str(connection_id),
    }
    saved = save_session_post(db, user, {"_session_id": "s-1"}, session_post)
    assert saved.connection.id == connection_id and saved.connection.platform == "x"
    # The row was read, and its token came back opaque — the stored ciphertext.
    assert db.get(SocialConnection, connection_id).access_token == before[0]

    draft = db.get(Post, saved.post.id)
    update_session_draft(db, user, {}, {**session_post, "post": "edited"}, draft)

    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert NO_KEY not in caplog.text
    assert _raw_tokens(db, connection_id) == before  # nothing rewritten


@pytest.mark.parametrize("role", ["agent-worker"])
def test_keyless_worker_refuses_a_plaintext_write(monkeypatch, role):
    _go_keyless(monkeypatch, role)

    with pytest.raises(RuntimeError, match=role):
        crypto.encrypt_value("plain")
    assert crypto.encrypt_value(TOKEN) == TOKEN  # ciphertext round-trips unchanged
    assert crypto.decrypt_value(TOKEN) == TOKEN
    assert crypto.encrypt_value(None) is None


def test_keyed_process_still_decrypts(db, user):
    connection = make_x_connection(db, user, access_token="access-tok")
    connection_id = connection.id
    db.commit()
    db.expunge_all()

    assert db.get(SocialConnection, connection_id).access_token == "access-tok"
    assert crypto.decrypt_value(crypto.encrypt_value("x")) == "x"


def test_keyless_api_role_keeps_the_plaintext_fallback_and_its_error(monkeypatch, caplog):
    _go_keyless(monkeypatch, "api")
    caplog.set_level(logging.ERROR, logger="app.utils.crypto")

    assert crypto.encrypt_value("plain") == "plain"
    assert crypto.decrypt_value("plain") == "plain"
    assert caplog.text.count(NO_KEY) == 1  # once per process
