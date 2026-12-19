"""Ambiguous ADK replies must preserve the SQL outcome and cancellation signal."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import anyio
import pytest
from fastapi import HTTPException

from app.services.sessions import post_shadow_commit, post_shadow_create
from app.services.sessions.errors import ShadowSyncFailed


@pytest.mark.asyncio
async def test_landed_edit_commits_then_propagates_cancellation(monkeypatch):
    posts = [{"id": "p", "post": "new"}]
    reads = []

    async def state_writer(**_kwargs):
        raise asyncio.CancelledError()

    async def state_reader(*_args, **kwargs):
        reads.append(kwargs["with_events"])
        return SimpleNamespace(state={"posts": posts, "archived_posts": []}, events=["chat"])

    monkeypatch.setattr(post_shadow_commit, "get_session", state_reader)
    db = SimpleNamespace(info={}, commit=lambda: reads.append("commit"))
    with pytest.raises(asyncio.CancelledError):
        await post_shadow_commit.write_state_then_commit(
            db, uuid4(), "sid", "p", (uuid4(), "revision"),
            posts, [], [], [], "lease", state_writer,
        )
    assert reads == [True, "commit"]


@pytest.mark.asyncio
async def test_level_triggered_cancel_still_probes_and_commits_landed_edit(monkeypatch):
    posts = [{"id": "p", "post": "new"}]
    calls = []

    async def state_writer(**_kwargs):
        calls.append("write")
        scope.cancel()
        await anyio.sleep(0)

    async def state_reader(*_args, **_kwargs):
        calls.append("probe")
        await anyio.sleep(0)
        return SimpleNamespace(state={"posts": posts, "archived_posts": []}, events=["chat"])

    monkeypatch.setattr(post_shadow_commit, "get_session", state_reader)
    db = SimpleNamespace(
        info={}, commit=lambda: calls.append("commit"),
        rollback=lambda: calls.append("rollback"),
    )
    with anyio.CancelScope() as scope:
        await post_shadow_commit.write_state_then_commit(
            db, uuid4(), "sid", "p", (uuid4(), "revision"),
            posts, [], [], [], "lease", state_writer,
        )
    assert calls == ["write", "probe", "commit"]


@pytest.mark.asyncio
async def test_level_triggered_cancel_shields_failed_commit_compensation(monkeypatch):
    calls = []

    async def state_writer(**_kwargs):
        calls.append("write")
        if len(calls) == 1:
            scope.cancel()
            return SimpleNamespace()
        await anyio.sleep(0)
        return SimpleNamespace()

    def fail_commit():
        raise RuntimeError("database commit failed")

    monkeypatch.setattr(post_shadow_commit, "committed_shadow_revision", lambda *_args: (True, None))
    db = SimpleNamespace(info={}, commit=fail_commit, rollback=lambda: calls.append("rollback"))
    with pytest.raises(ShadowSyncFailed):
        with anyio.CancelScope() as scope:
            await post_shadow_commit.write_state_then_commit(
                db, uuid4(), "sid", "p", (uuid4(), "new"),
                [{"id": "p", "post": "new"}], [], [{"id": "p", "post": "old"}],
                [], "lease", state_writer,
            )
    assert calls == ["write", "rollback", "write"]


@pytest.mark.asyncio
async def test_unreadable_landed_write_restores_original_under_lease(monkeypatch):
    calls = []
    original = RuntimeError("ADK reply lost")

    async def state_writer(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise original
        await anyio.sleep(0)
        return SimpleNamespace()

    async def unreadable(*_args, **_kwargs):
        raise TimeoutError("probe timed out")

    monkeypatch.setattr(post_shadow_commit, "get_session", unreadable)
    db = SimpleNamespace(info={}, rollback=lambda: None)
    with pytest.raises(RuntimeError) as raised:
        await post_shadow_commit.write_state_then_commit(
            db, uuid4(), "sid", "p", (uuid4(), uuid4()),
            [{"id": "p", "post": "new"}], [], [{"id": "p", "post": "old"}],
            [], "owned-lease", state_writer,
        )
    assert raised.value is original
    assert len(calls) == 2
    assert calls[1]["edit_lease_token"] == "owned-lease"
    assert calls[1]["state_delta"]["posts"][0]["post"] == "old"


@pytest.mark.asyncio
async def test_unreadable_write_and_failed_restore_reports_503(monkeypatch):
    calls = []

    async def state_writer(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("ADK unavailable")

    async def unreadable(*_args, **_kwargs):
        raise TimeoutError("probe timed out")

    monkeypatch.setattr(post_shadow_commit, "get_session", unreadable)
    db = SimpleNamespace(info={}, rollback=lambda: None)
    with pytest.raises(HTTPException) as raised:
        await post_shadow_commit.write_state_then_commit(
            db, uuid4(), "sid", "p", (uuid4(), uuid4()),
            [{"id": "p", "post": "new"}], [], [{"id": "p", "post": "old"}],
            [], "owned-lease", state_writer,
        )
    assert raised.value.status_code == 503
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_landed_new_shadow_link_propagates_cancellation():
    shadow_id = uuid4()

    async def state_writer(**_kwargs):
        raise asyncio.CancelledError()

    async def state_reader(*_args, **_kwargs):
        return SimpleNamespace(state={"posts": [{"id": "p", "db_post_id": str(shadow_id)}]})

    with pytest.raises(asyncio.CancelledError):
        await post_shadow_create.save_shadow_link(
            None, uuid4(), "sid", "p", SimpleNamespace(id=shadow_id),
            [], "lease", state_writer, state_reader,
        )


@pytest.mark.asyncio
async def test_failed_unlinked_shadow_cleanup_preserves_original_error(caplog):
    original = HTTPException(status_code=503, detail="Lease lost")
    rollback_count = 0

    class BrokenDb:
        def rollback(self):
            nonlocal rollback_count
            rollback_count += 1

        def delete(self, _post):
            raise RuntimeError("database unavailable")

    async def state_writer(**_kwargs):
        raise original

    async def state_reader(*_args, **_kwargs):
        return SimpleNamespace(state={"posts": [{"id": "p"}]})

    with pytest.raises(HTTPException) as raised:
        await post_shadow_create.save_shadow_link(
            BrokenDb(), uuid4(), "sid", "p", SimpleNamespace(id=uuid4()),
            [], "lease", state_writer, state_reader,
        )
    assert raised.value is original
    assert rollback_count == 2
    assert "unlinked shadow cleanup failed" in caplog.text
