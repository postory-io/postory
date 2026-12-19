"""The Home chat manages the media library. No DB, no model: the batch takes the
``library`` kind, its checks, the refusals said in the chat's words (the Media settings link),
the reply lines and the card's schema."""

from __future__ import annotations

import uuid

import pytest

from app.agents.graph.agent_v2.actions import Batch, LibraryAction, batch_schema
from app.agents.graph.agent_v2.executor import answered_by_code
from app.agents.graph.agent_v2.library_adapters import (
    DELETE_LINE, KEEP_OFF_LINE, PERIODS_LINE, SHORTER_LINE, folder_ref, refusal_line,
)
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.manage_finalize import _settings_text
from app.agents.graph.pipeline.photo_notes import live_entries  # noqa: F401  (the checks read the registry)
from app.mcp.errors import McpFailure
from app.schemas.session import SettingChange
from app.services import media_setting_changes as cards
from app.services.chat_attachments.registry import REGISTRY_KEY

pytestmark = pytest.mark.unit

F1, F2, A1, A2 = (str(uuid.uuid4()) for _ in range(4))


def _state(message: str) -> dict:
    return {"_user_id": str(uuid.uuid4()), "_turn_message": message, "posts": [],
            REGISTRY_KEY: [{"n": 1, "id": str(uuid.uuid4()), "mime": "image/png"}]}


def _codes(message: str, *actions: dict) -> list[tuple[str, str]]:
    batch = Batch.model_validate({"actions": list(actions)})
    return [(e["field"], e["code"]) for e in check_batch(_state(message), batch.actions, [])]


def test_the_batch_takes_the_library_kind_and_the_schema_lists_it():
    batch = Batch.model_validate({"actions": [
        {"kind": "library", "op": "save_folder", "name": "Launch", "quote": "make a folder Launch"},
        {"kind": "library", "op": "update_files", "files": [A1], "folder": "$1", "quote": "move it there"},
        {"kind": "library", "op": "settings", "library_days": 365, "quote": "keep library files a year"},
    ]})
    assert all(isinstance(a, LibraryAction) for a in batch.actions)
    assert "library" in str(batch_schema())


def test_each_op_is_checked_before_anything_runs():
    ask = "make a folder Launch and move my photo there, alt: a red bike"
    assert _codes(ask, {"kind": "library", "op": "save_folder", "name": "Launch", "quote": "make a folder Launch"}) == []
    assert ("name", "needs_folder_name") in _codes(ask, {"kind": "library", "op": "save_folder", "quote": "make a folder Launch"})
    assert ("files", "needs_files") in _codes(ask, {"kind": "library", "op": "update_files", "folder": F1,
                                                     "quote": "move my photo there"})
    assert ("folder", "needs_file_change") in _codes(ask, {"kind": "library", "op": "update_files", "files": [A1],
                                                            "quote": "move my photo there"})
    # A "$N" folder is one an EARLIER save_folder of the call makes.
    assert ("folder", "bad_folder_ref") in _codes(ask, {"kind": "library", "op": "update_files", "files": [A1],
                                                         "folder": "$1", "quote": "move my photo there"})
    assert _codes(ask, {"kind": "library", "op": "save_folder", "name": "Launch", "quote": "make a folder Launch"},
                  {"kind": "library", "op": "update_files", "files": [A1], "folder": "$1",
                   "quote": "move my photo there"}) == []
    # A library file's own alt is the user's words, one file at a time.
    assert _codes(ask, {"kind": "library", "op": "update_files", "files": [A1], "alt_text": "a red bike",
                        "quote": "alt: a red bike"}) == []
    assert ("alt_text", "library_alt_not_theirs") in _codes(
        ask, {"kind": "library", "op": "update_files", "files": [A1], "alt_text": "a blue car", "quote": "alt: a red bike"})
    assert ("alt_text", "one_file_alt") in _codes(
        ask, {"kind": "library", "op": "update_files", "files": [A1, A2], "alt_text": "a red bike",
              "quote": "alt: a red bike"})
    # A new name is one file's too; it needs no words of theirs to copy ("give it a good name").
    assert _codes(ask, {"kind": "library", "op": "update_files", "files": [A1], "name": "Red bike",
                        "quote": "alt: a red bike"}) == []
    assert ("name", "one_file_name") in _codes(
        ask, {"kind": "library", "op": "update_files", "files": [A1, A2], "name": "Red bike", "quote": "alt: a red bike"})
    assert ("default_folder", "needs_settings_change") in _codes(
        ask, {"kind": "library", "op": "settings", "quote": "make a folder Launch"})
    assert ("photos", "no_such_photo") in _codes(
        ask, {"kind": "library", "op": "save_photos", "photos": [2], "quote": "move my photo there"})
    assert ("photos", "needs_photos") in _codes(
        ask, {"kind": "library", "op": "save_photos", "quote": "move my photo there"})
    # A delete ask changes nothing: code answers it with the link.
    assert _codes("delete my old photos", {"kind": "library", "op": "delete_files"}) == []


def test_a_delete_ask_is_answered_by_code_alone():
    action = LibraryAction(kind="library", op="delete_files")
    assert answered_by_code(action) and not answered_by_code(LibraryAction(kind="library", op="save_photos"))
    assert folder_ref("$2") == 2 and folder_ref(F1) is None


def test_refusals_give_the_media_settings_link_for_what_only_the_user_does(monkeypatch):
    monkeypatch.setattr("app.agents.graph.agent_v2.library_adapters._url", lambda: "https://x.test/media-library?settings=1")
    url = "https://x.test/media-library?settings=1"
    shorter = McpFailure("A shorter auto-delete period …", code="media_delete_in_app",
                         shortened={"library": {"from": 90, "to": 30}})
    assert refusal_line(shorter) == SHORTER_LINE.format(url=url) and url in refusal_line(shorter)
    keep_off = McpFailure("Under the user's auto-delete periods …", code="media_delete_in_app", asset_ids=[A1])
    assert refusal_line(keep_off) == KEEP_OFF_LINE.format(url=url)
    assert url in DELETE_LINE.format(url=url) and "nothing was changed" in DELETE_LINE
    assert refusal_line(McpFailure("x", code="invalid_argument", field="retention")) == PERIODS_LINE
    assert refusal_line(McpFailure("No media-library folder of this user …", code="media_folder_not_found")) == \
        "That folder isn't in your media library."


def _files(changed: list[str], after_folder=None, keep=True, alt="") -> dict:
    before = [{"id": A1, "file_name": "bike.png", "keep_in_library": False}]
    answer = {"changed": changed, "assets": [{"id": A1, "file_name": "bike.png", "keep_in_library": keep,
                                              "alt_text": alt, **({"folder": after_folder} if after_folder else {})}]}
    return cards.files_changed(before, answer, "before" if "order" in changed else "", "cat.png")


def test_the_cards_say_what_changed_and_which_have_an_undo():
    made = cards.folder_made({"folder": {"id": F1, "name": "Launch"}})
    renamed = cards.folder_renamed({"folder": {"id": F1, "name": "Launch 2026"}}, "Launch")
    deleted = cards.folder_deleted({"deleted": {"id": F1, "name": "Launch"}, "files_moved": 3, "folders_deleted": 2})
    moved = _files(["folder", "keep_in_library"], {"id": F2, "name": "Bikes"})
    ordered = _files(["order"])
    settings = cards.settings_changed(
        {"default_folder": None, "retention": {"drafts": 30, "published": 0, "library": 30}},
        {"default_folder": {"id": F2, "name": "Bikes"}, "retention": {"drafts": 30, "published": 0, "library": 90},
         "changed": ["default_folder", "retention"]})
    saved = cards.photos_saved([{"n": 1, "asset": {"id": A1, "folder": {"id": F2, "name": "Bikes"}}, "already": True},
                                {"n": 2, "asset": {"id": A1, "folder": None}, "already": False}])
    assert [c["undoable"] for c in (made, renamed, deleted, moved, ordered, settings, saved)] == \
        [True, True, False, True, False, True, False]
    for setting in (made, renamed, deleted, moved, ordered, settings, saved):
        assert SettingChange.model_validate(setting).what == "media"
    assert moved["before_text"] == "Folder: General\nKept in library: no"
    assert moved["after_text"] == "Folder: Bikes\nKept in library: yes"
    text = _settings_text({"cards": [{"setting": c} for c in (made, renamed, deleted, moved, settings, saved)]}, slots := {})
    said = text
    for key, value in slots.items():
        said = said.replace(key, value)
    assert "Made the folder Launch in your media library." in said
    assert "Renamed the folder Launch to Launch 2026." in said
    assert "Deleted the folder Launch and 1 folder inside it. Its 3 files moved to General; no file was deleted." in said
    assert "Moved bike.png to Bikes and kept it in your library." in said
    assert "New files land in Bikes now; library files are deleted after 90 days." in said
    assert "Photo 1 was in your library already; it's kept there, in Bikes; saved photo 2 to your media library, " \
        "in General." in said
    # The user's names are verbatim slots: the reply writer never rewrites them.
    assert "Launch 2026" not in text and "Bikes" not in text


def test_an_alt_line_sets_or_clears_the_library_files_own_alt():
    slots: dict = {}
    line = cards.media_line(_files(["alt_text"], alt="A red bike"), lambda v: str(v))
    assert line == "Set the alt text of bike.png to A red bike."
    assert cards.media_line(_files(["alt_text"]), lambda v: str(v)) == "Cleared the alt text of bike.png."
    assert not slots
