"""Deleting an account purges it off the event loop: the purge waits on locks, runs mass
deletes and calls product analytics and R2, and on the loop it stopped every other request of the worker."""

from __future__ import annotations

import threading
import uuid
from types import SimpleNamespace

import pytest

from app.services import auth


def _user():
    return SimpleNamespace(id=uuid.uuid4(), email="gone@example.com", name="Gone", plan="free", is_admin=False)


@pytest.fixture()
def steps(monkeypatch):
    done: list[str] = []
    monkeypatch.setattr(auth.account_closing, "close", lambda _db, _user: done.append("close"))
    monkeypatch.setattr(auth.account_closing, "closed", lambda *_a: done.append("letter"))

    async def adk(_user_id):
        done.append("adk")

    monkeypatch.setattr(auth, "purge_adk_sessions", adk)
    return done


async def test_the_purge_runs_in_a_worker_thread_between_close_and_the_chats(monkeypatch, steps):
    threads = []

    def purge(_db, _user):
        threads.append(threading.get_ident())
        steps.append("purge")

    monkeypatch.setattr(auth, "purge_user_data", purge)
    await auth.delete_user_account(object(), _user())
    assert steps == ["close", "purge", "adk", "letter"]
    assert threads and threads[0] != threading.get_ident()


async def test_a_purge_that_fails_stops_the_deletion_there(monkeypatch, steps):
    def purge(_db, _user):
        raise RuntimeError("the delete failed")

    monkeypatch.setattr(auth, "purge_user_data", purge)
    with pytest.raises(RuntimeError, match="the delete failed"):
        await auth.delete_user_account(object(), _user())
    assert steps == ["close"]
