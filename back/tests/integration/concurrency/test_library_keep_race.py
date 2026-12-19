"""A keep of a library file and a refused generation's cleanup of it, on two real backends.

The cleanup (``generation_media._drop_asset``) decides under the library's lock and the file's row lock; the keep
(the Media page's PATCH, MCP and ``/api/v1``'s ``update_library_media``) takes the same locks before it reads, so
one waits for the other: a keep the cleanup has not seen is never answered as done on a deleted file, and a
cleanup never deletes a file kept meanwhile.
"""

from __future__ import annotations

import threading
import time

import pytest
from fastapi import HTTPException

from app.models.media_asset import MediaAsset
from app.models.user import User
from app.services import media_library, media_retention
from tests.support.concurrency import RACE_MARKS, committed_user, real_session_local, second_session
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._media_support import make_asset

pytestmark = RACE_MARKS

HOLD_S = 0.5


@pytest.fixture(autouse=True)
def _storage(monkeypatch, fake_redis):  # noqa: F811
    monkeypatch.setattr(media_library.r2_storage, "delete_objects", lambda keys: [])


def _asset(user_id):
    with second_session() as s:
        asset = make_asset(s, s.get(User, user_id), keep_in_library=False)  # as a request stores it
        s.commit()
        return asset.id


def _cleanup(user_id, asset_id):
    from app.mcp.generation_media import _drop_asset

    with second_session() as s:
        _drop_asset(s, user_id, asset_id)


def _keep(how, user_id, asset_id):
    if how == "mcp":
        from app.mcp.auth import McpCaller
        from app.mcp.media_manage_ops import update_files

        return update_files(McpCaller(user_id=user_id, is_admin=False),
                            {"asset_ids": [asset_id], "keep_in_library": True})
    from app.api.routes.media_library import update_media_library_item
    from app.schemas.media_library import LibraryAssetUpdateRequest

    with second_session() as s:
        return update_media_library_item(asset_id, LibraryAssetUpdateRequest(keep_in_library=True),
                                         s.get(User, user_id), s)


def _run(fn, *args):
    out: dict = {}

    def body():
        try:
            out["value"] = fn(*args)
        except BaseException as exc:  # noqa: BLE001 - read by the test
            out["error"] = exc

    thread = threading.Thread(target=body, daemon=True)
    thread.start()
    return thread, out


def _state(asset_id):
    with second_session() as s:
        asset = s.get(MediaAsset, asset_id)
        return asset.deleted_at is not None, asset.keep_in_library


def test_a_keep_sent_while_the_cleanup_decides_waits_and_finds_the_file_gone(monkeypatch):
    with committed_user() as user, real_session_local():
        asset_id = _asset(user.id)
        deciding, patching = threading.Event(), threading.Event()
        seen: dict = {}
        real = media_library.delete_asset

        def delete(db, user_id, aid, **kw):
            deciding.set()
            patching.wait(5)
            time.sleep(HOLD_S)
            seen["keep_waited"] = keep_thread.is_alive()
            return real(db, user_id, aid, **kw)

        monkeypatch.setattr(media_library, "delete_asset", delete)
        cleanup, done = _run(_cleanup, user.id, asset_id)
        assert deciding.wait(5)
        keep_thread, kept = _run(_keep, "route", user.id, asset_id)
        patching.set()
        cleanup.join(10), keep_thread.join(10)
        assert "error" not in done and seen["keep_waited"]
        assert isinstance(kept.get("error"), HTTPException) and kept["error"].status_code == 404
        assert _state(asset_id) == (True, False)


@pytest.mark.parametrize("how", ["route", "mcp"])
def test_a_cleanup_that_starts_while_a_keep_is_written_waits_and_keeps_the_file(monkeypatch, how):
    with committed_user() as user, real_session_local():
        asset_id = _asset(user.id)
        written = threading.Event()
        seen: dict = {}
        real = media_retention.set_kept

        def set_kept(asset, keep):
            real(asset, keep)
            written.set()
            time.sleep(HOLD_S)
            seen["cleanup_waited"] = cleanup.is_alive()

        monkeypatch.setattr(media_retention, "set_kept", set_kept)
        keep_thread, kept = _run(_keep, how, user.id, asset_id)
        assert written.wait(5)
        cleanup, done = _run(_cleanup, user.id, asset_id)
        keep_thread.join(10), cleanup.join(10)
        assert "error" not in kept and "error" not in done, (kept, done)
        assert seen["cleanup_waited"] and _state(asset_id) == (False, True)
