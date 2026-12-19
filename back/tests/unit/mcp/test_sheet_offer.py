"""A character's or a location's sheet offers the next step on every read, not only where it was started (
the hero was made, and the chat went on to a video: the finished picture's answer had lost what comes next)."""

from __future__ import annotations

import pytest

from app.mcp import image_ops

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("sheet, steps", [("character", ("save_element", "create-location", "generate_voice")),
                                          ("location", ("save_element", "generate_voice"))])
def test_a_finished_sheet_names_the_save_and_the_steps_before_a_video(sheet, steps):
    body = image_ops.with_offer({"status": "succeeded", "next": "attach_media_from_library"}, sheet)
    assert body["save_as"] == sheet and body["next"] == "save_element"
    order = [body["note"].index(step) for step in steps]
    assert order == sorted(order)


def test_a_failed_sheet_and_a_plain_picture_offer_no_save():
    for body, sheet in (({"status": "failed"}, "character"), ({"status": "succeeded"}, None)):
        assert image_ops.with_offer(body, sheet) == body


def test_a_row_read_again_carries_its_offer(monkeypatch):
    monkeypatch.setattr(image_ops, "_row_body", lambda db, row: {"status": "succeeded"})
    row = type("Row", (), {"sheet": "character"})()
    assert image_ops.read_row(None, row)["save_as"] == "character"


def test_a_sheet_saved_already_names_its_element_and_offers_no_second_save():
    """claude.ai, live 12-13: the card's button saved the hero, the next answer still said to save it, and the picture
    became two heroes."""
    body = image_ops.with_offer({"status": "succeeded", "next": "attach_media_from_library"}, "character",
                                {"id": "1", "slug": "baker-tom", "name": "Baker Tom"})
    assert body["saved_element"]["slug"] == "baker-tom" and "next" not in body
    assert "saved already" in body["note"] and "offer to save" not in body["note"]
