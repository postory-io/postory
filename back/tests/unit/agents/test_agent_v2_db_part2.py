"""On the database: the chat's media-library changes run the Media page's operations'
own bodies (``media_manage_ops``) as the user's own chat, a chat photo goes into the library by the chat's own
Save to library, the part "media" read lists what the actions name, and each card's Undo puts back exactly what
was there. A shorter period is refused with the Media settings link, nothing changed.
No model call: ``_said`` (the reply's language) is the text itself; R2 is a dict (``store``)."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2 import library_adapters as la
from app.agents.graph.agent_v2.actions import LibraryAction
from app.agents.tools.account_data import chat_caller
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.media_folder import MediaFolder
from app.services import settings_changes as changes
from app.services.chat_attachments.registry import REGISTRY_KEY
from tests.factories import make_user
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture)
from tests.unit.mcp._media_support import make_asset, store  # noqa: F401  (fixture imports)

pytestmark = pytest.mark.db


@pytest.fixture
def me(db, store, monkeypatch):  # noqa: F811 — the fixture imported above
    user = make_user(db)
    db.commit()

    async def said(state, text, *a, **k):
        return text

    monkeypatch.setattr(la, "_said", said)
    state = {"_user_id": str(user.id), "_timezone": "UTC"}
    return SimpleNamespace(user=user, state=state, caller=chat_caller(state))


def _act(**fields) -> LibraryAction:
    return LibraryAction(kind="library", quote="q", **fields)


def _undo(db, user, setting) -> None:
    log = [{"ts": 1.0, "cards": [{"kind": "settings_change", "offer_id": "o1", "setting": setting}]}]
    assert changes.undo_in_log(db, user, log, "o1") is not None
    db.expire_all()


def _results(gen) -> list:
    async def run():
        return [item async for item in gen]
    return asyncio.run(run())


def test_a_folder_is_made_renamed_back_by_undo_and_a_new_one_undone_while_empty(db, me):
    made, line = la.save_folder(me.caller, "Launch", None, None)
    assert line == "" and made["media_op"] == "folder_made" and made["undoable"]
    folder = db.get(MediaFolder, uuid.UUID(made["folder_id"]))
    assert folder.name == "Launch" and folder.user_id == me.user.id
    again, said = la.save_folder(me.caller, "launch", None, None)
    assert again == {"existing": made["folder_id"]} and "already" in said

    renamed, _ = la.save_folder(me.caller, "Launch 2026", made["folder_id"], None)
    assert renamed["before_name"] == "Launch" and renamed["after_name"] == "Launch 2026"
    _undo(db, me.user, renamed)
    folder_id = folder.id
    assert db.get(MediaFolder, folder_id).name == "Launch"

    # A new folder's Undo deletes it only while nothing went into it.
    asset = make_asset(db, me.user, folder_id=folder.id)
    db.commit()
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, me.user, made)
    assert refused.value.code == "changed"
    db.query(MediaAsset).filter(MediaAsset.id == asset.id).update({"folder_id": None})
    db.commit()
    _undo(db, me.user, made)
    assert db.get(MediaFolder, folder_id) is None and db.get(MediaAsset, asset.id).deleted_at is None


def test_a_folder_delete_keeps_its_files_in_general_and_has_no_undo(db, me):
    folder = MediaFolder(user_id=me.user.id, name="Old")
    db.add(folder)
    db.flush()
    files = [make_asset(db, me.user, name=f"f{i}.png", folder_id=folder.id) for i in range(2)]
    db.commit()
    folder_id = folder.id
    setting, line = la._run(me.caller, me.state, _act(op="delete_folder", folder=str(folder.id)),
                            {"folder": str(folder.id), "parent": None, "default_folder": None})
    assert line == "" and setting["files_moved"] == 2 and setting["undoable"] is False
    db.expire_all()
    assert db.get(MediaFolder, folder_id) is None
    assert all(db.get(MediaAsset, f.id).folder_id is None and db.get(MediaAsset, f.id).deleted_at is None
               for f in files)
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, me.user, setting)
    assert refused.value.code == "no_undo"


def changes_line(setting: dict) -> str:
    from app.services.media_setting_changes import media_line

    return media_line(setting, str)


def test_files_move_keep_name_and_alt_and_their_undo_puts_each_back(db, me):
    bikes = MediaFolder(user_id=me.user.id, name="Bikes")
    db.add(bikes)
    db.flush()
    one = make_asset(db, me.user, name="bike.png", alt="old alt", keep_in_library=False)
    two = make_asset(db, me.user, name="road.png", keep_in_library=False)
    db.commit()
    action = _act(op="update_files", files=[str(one.id), str(two.id)], folder=str(bikes.id), keep_in_library=True)
    setting, _ = la.update_files(me.caller, action, str(bikes.id))
    assert setting["changed"] == ["keep_in_library", "folder"] and setting["undoable"]
    db.expire_all()
    assert {db.get(MediaAsset, i).folder_id for i in (one.id, two.id)} == {bikes.id}
    assert all(db.get(MediaAsset, i).keep_in_library for i in (one.id, two.id))
    _undo(db, me.user, setting)
    assert {db.get(MediaAsset, i).folder_id for i in (one.id, two.id)} == {None}
    assert not any(db.get(MediaAsset, i).keep_in_library for i in (one.id, two.id))

    alt, _ = la.update_files(me.caller, _act(op="update_files", files=[str(one.id)], alt_text="A red bike"), None)
    db.expire_all()
    assert db.get(MediaAsset, one.id).alt_text == "A red bike"
    _undo(db, me.user, alt)
    assert db.get(MediaAsset, one.id).alt_text == "old alt"

    named, _ = la.update_files(me.caller, _act(op="update_files", files=[str(one.id)], name="Sunset ride"), None)
    assert named["changed"] == ["file_name"] and named["undoable"]
    assert changes_line(named) == "Renamed bike.png to Sunset ride.png."
    db.expire_all()
    assert db.get(MediaAsset, one.id).file_name == "Sunset ride.png"
    assert la.update_files(me.caller, _act(op="update_files", files=[str(one.id)], name="Sunset ride.png"), None) == \
        (None, "Your library files are like that already.")
    _undo(db, me.user, named)
    assert db.get(MediaAsset, one.id).file_name == "bike.png"

    # Files only ordered: no Undo.
    ordered, _ = la.update_files(me.caller, _act(op="update_files", files=[str(two.id)], before=str(one.id)), None)
    assert ordered["changed"] == ["order"] and ordered["undoable"] is False
    assert ordered["anchor_name"] == "bike.png"


def test_another_users_file_is_refused_in_the_chats_words_and_nothing_moves(db, me):
    theirs = make_asset(db, make_user(db), keep_in_library=False)
    db.commit()
    setting, line = la._run(me.caller, me.state, _act(op="update_files", files=[str(theirs.id)], keep_in_library=True),
                            {"folder": None, "parent": None, "default_folder": None})
    assert setting is None and line == "That file isn't in your media library."
    db.expire_all()
    assert db.get(MediaAsset, theirs.id).keep_in_library is not True


def test_default_folder_and_a_longer_period_are_set_and_undone(db, me):
    bikes = MediaFolder(user_id=me.user.id, name="Bikes")
    db.add(bikes)
    me.user.media_library_retention_days = 30
    db.commit()
    action = _act(op="settings", default_folder=str(bikes.id), library_days=90)
    setting, line = la.update_settings(me.caller, action, str(bikes.id))
    assert line == "" and setting["changed"] == ["default_folder", "retention"]
    db.expire_all()
    user = db.get(type(me.user), me.user.id)
    assert user.media_default_folder_id == bikes.id and user.media_library_retention_days == 90
    _undo(db, me.user, setting)
    user = db.get(type(me.user), me.user.id)
    assert user.media_default_folder_id is None and user.media_library_retention_days == 30


def _refused_undo(db, user, setting):
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, user, setting)
    db.rollback()
    db.expire_all()
    return refused.value


def test_an_undo_whose_before_state_is_gone_is_a_409_in_plain_words_and_changes_nothing(db, me):
    """The earlier default folder, a file's earlier folder, a renamed folder or a file deleted
    since — the Undo refuses with the Media link (route: 409), nothing half-applied."""
    from app.services import media_library_folders as folders

    old, new = MediaFolder(user_id=me.user.id, name="Old"), MediaFolder(user_id=me.user.id, name="New")
    db.add_all([old, new])
    db.flush()
    me.user.media_default_folder_id = old.id
    me.user.media_library_retention_days = 30
    db.commit()
    setting, _ = la.update_settings(me.caller, _act(op="settings", default_folder=str(new.id), library_days=90),
                                    str(new.id))
    one = make_asset(db, me.user, name="one.png", folder_id=old.id)
    db.commit()
    moved, _ = la.update_files(me.caller, _act(op="update_files", files=[str(one.id)], folder=str(new.id)),
                               str(new.id))
    folders.delete_folder(db, me.user.id, old.id)
    db.commit()

    refused = _refused_undo(db, me.user, setting)
    assert refused.code == "gone" and "Old" in refused.message and "media-library?settings=1" in refused.message
    user = db.get(type(me.user), me.user.id)
    assert user.media_default_folder_id == new.id and user.media_library_retention_days == 90

    refused = _refused_undo(db, me.user, moved)
    assert refused.code == "gone" and "/media-library" in refused.message
    assert db.get(MediaAsset, one.id).folder_id == new.id

    renamed, _ = la.save_folder(me.caller, "Newer", str(new.id), None)
    folders.delete_folder(db, me.user.id, new.id)
    db.commit()
    refused = _refused_undo(db, me.user, renamed)
    assert refused.code == "gone" and "/media-library" in refused.message

    two = make_asset(db, me.user, name="two.png", keep_in_library=False)
    db.commit()
    kept, _ = la.update_files(me.caller, _act(op="update_files", files=[str(two.id)], keep_in_library=True), None)
    db.get(MediaAsset, two.id).deleted_at = datetime.now(timezone.utc)
    db.commit()
    refused = _refused_undo(db, me.user, kept)
    assert refused.code == "gone" and "/media-library" in refused.message


def test_a_shorter_period_is_refused_with_the_media_settings_link_and_nothing_changes(db, me):
    me.user.media_library_retention_days = 90
    db.commit()
    setting, line = la._run(me.caller, me.state, _act(op="settings", library_days=30),
                            {"folder": None, "parent": None, "default_folder": None})
    assert setting is None and line == la.SHORTER_LINE.format(url=la._url())
    assert "media-library?settings=1" in line
    db.expire_all()
    assert db.get(type(me.user), me.user.id).media_library_retention_days == 90
    # And "never" set on a period that had one is a longer one: allowed.
    longer, _ = la.update_settings(me.caller, _act(op="settings", library_days=0), None)
    assert longer["after_value"]["retention"]["library"] == 0


def test_a_delete_ask_deletes_nothing_and_gives_the_link(db, me):
    asset = make_asset(db, me.user)
    db.commit()
    ctx = SimpleNamespace(state=me.state, invocation_id="i1")
    (result,) = _results(la.run_library(ctx, _act(op="delete_files"), {}))
    assert result.code == "delete_in_app" and "media-library?settings=1" in result.text
    db.expire_all()
    assert db.get(MediaAsset, asset.id).deleted_at is None


def _chat_photo(db, user, asset: MediaAsset) -> ChatAttachment:
    """A pasted chat photo whose bytes are already a library file (the chat's own confirm put it there)."""
    row = ChatAttachment(user_id=user.id, r2_key=asset.r2_key + ".chat-safe", incoming_key="in/x",
                         public_url="https://cdn.test/x", mime_type="image/png", file_size=4096, status="uploaded",
                         source_asset_id=asset.id)
    db.add(row)
    db.commit()
    return row


def test_a_chat_photo_goes_into_the_named_folder_kept_in_the_library(db, me):
    bikes = MediaFolder(user_id=me.user.id, name="Bikes")
    db.add(bikes)
    asset = make_asset(db, me.user, keep_in_library=False)
    db.commit()
    row = _chat_photo(db, me.user, asset)
    state = {**me.state, REGISTRY_KEY: [{"n": 1, "id": str(row.id), "mime": "image/png"}]}
    setting, line = la.save_photos(me.caller, state, [1, 4], str(bikes.id))
    assert setting["media_op"] == "photos_saved" and setting["undoable"] is False
    # Linked to a library file at upload but never kept: a new save, not "in your library already".
    assert setting["photos"] == [{"n": 1, "asset_id": str(asset.id), "already": False, "folder": "Bikes"}]
    assert "no photo 4" in line
    db.expire_all()
    saved = db.get(MediaAsset, asset.id)
    assert saved.folder_id == bikes.id and saved.keep_in_library is True

    # No folder named: a fresh paste lands in the default folder; a file kept before stays where it is.
    trips = MediaFolder(user_id=me.user.id, name="Trips")
    db.add(trips)
    db.flush()
    db.get(type(me.user), me.user.id).media_default_folder_id = trips.id
    fresh = make_asset(db, me.user, keep_in_library=False)
    kept = make_asset(db, me.user, keep_in_library=True, folder_id=bikes.id)
    db.commit()
    row2, row3 = _chat_photo(db, me.user, fresh), _chat_photo(db, me.user, kept)
    state = {**me.state, REGISTRY_KEY: [{"n": 2, "id": str(row2.id), "mime": "image/png"},
                                        {"n": 3, "id": str(row3.id), "mime": "image/png"}]}
    setting, _ = la.save_photos(me.caller, state, [2, 3], None)
    assert [(p["n"], p["already"], p["folder"]) for p in setting["photos"]] == [(2, False, "Trips"), (3, True, "Bikes")]
    db.expire_all()
    assert db.get(MediaAsset, fresh.id).folder_id == trips.id and db.get(MediaAsset, fresh.id).keep_in_library
    assert db.get(MediaAsset, kept.id).folder_id == bikes.id


def test_part_media_lists_folders_files_and_settings_with_ids(db, me):
    from app.agents.graph.agent_v2.tools import get_my_settings

    bikes = MediaFolder(user_id=me.user.id, name="Bikes")
    db.add(bikes)
    db.flush()
    asset = make_asset(db, me.user, name="bike.png", folder_id=bikes.id, alt="A red bike")
    db.commit()
    out = asyncio.run(get_my_settings(SimpleNamespace(state=me.state), part="media"))
    media = out["media"]
    assert media["folders"] == [{"id": str(bikes.id), "name": "Bikes"}]
    assert media["new_files_land_in"] == "General" and set(media["auto_delete_days"]) == {"drafts", "published", "library"}
    assert media["files"][0]["file_id"] == str(asset.id) and media["files"][0]["folder"] == "Bikes"
    assert media["files"][0]["alt"] == "A red bike"
    inside = asyncio.run(get_my_settings(SimpleNamespace(state=me.state), part="media", folder="root"))
    assert inside["media"]["files"] == "none"


def test_part_media_reaches_every_file_by_name_or_by_page(db, me, monkeypatch):
    """A file past the first page is found by its name (search) or the next page — the same
    list_media_library body, its cursor; the folders and settings come with the first page alone."""
    from app.agents.graph.agent_v2 import tools

    monkeypatch.setattr(tools, "LIBRARY_FILES", 2)
    oldest = make_asset(db, me.user, name="harbour-sunrise.png", age_s=300)
    for n in range(2):
        make_asset(db, me.user, name=f"new-{n}.png", age_s=n)
    db.commit()
    read = lambda **kw: asyncio.run(tools.get_my_settings(SimpleNamespace(state=me.state), part="media", **kw))["media"]
    first = read()
    assert first["files_total"] == 3 and len(first["files"]) == 2 and "folders" in first and first["next_page"]
    assert str(oldest.id) not in {f["file_id"] for f in first["files"]}
    second = read(page=first["next_page"])
    assert [f["file_id"] for f in second["files"]] == [str(oldest.id)]
    assert "next_page" not in second and "folders" not in second
    found = read(search="harbour")
    assert [f["file_id"] for f in found["files"]] == [str(oldest.id)] and found["files_total"] == 1
