"""A chat photo's attach and Replace check that the chat is the caller's before
they take its edit lease: the lease is keyed by the session id alone, so a
foreign session id must never hold it."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.services.chat_attachments import post_attach, post_replace


@pytest.fixture
def foreign_session(monkeypatch):
    leases: list = []

    async def _not_theirs(user_id, session_id):
        return False

    def _lease(user_id, session_id):  # pragma: no cover - must never be reached
        leases.append(session_id)
        raise AssertionError("edit lease taken for a session the caller does not own")

    monkeypatch.setattr("app.services.adk_session.session_exists", _not_theirs)
    monkeypatch.setattr("app.services.session_edit_lease.async_session_edit_lease", _lease)
    return leases


async def test_attach_refuses_a_foreign_session_before_the_lease(foreign_session):
    user = SimpleNamespace(id=uuid4())
    with pytest.raises(HTTPException) as refused:
        await post_attach.attach_to_board_post(None, user, uuid4(), "someone-elses", "p1")
    assert refused.value.status_code == 404
    assert foreign_session == []


async def test_replace_refuses_a_foreign_session_before_the_lease(foreign_session):
    user = SimpleNamespace(id=uuid4())
    with pytest.raises(HTTPException) as refused:
        await post_replace.replace_on_board(None, user, uuid4(), "someone-elses", None)
    assert refused.value.status_code == 404
    assert foreign_session == []
