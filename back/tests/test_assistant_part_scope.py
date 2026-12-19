"""The composer's part picker: `edit_part` of `POST /api/assistant/edit` — the assistant
works on one part, its neighbours come back as they were, and each returned part says
which earlier one it is (its media and wait stay with it). Only the model is faked.
"""

from __future__ import annotations

import pytest

from app.services import assistant_part_scope as scope
from app.services.post_length import post_length
from tests.factories import make_user
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

pytestmark = pytest.mark.integration

POST = " The post, with  its own spacing. "
COMMENT = "the link is in bio"


@pytest.fixture()
def user(db):
    user = make_user(db)
    make_credit_purchase(db, user)
    return user


@pytest.fixture()
def llm(monkeypatch):
    return install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient(), targets=("app.services.post_format.get_llm_client",))


def _edit(client, headers, parts, **body):
    response = client.post("/api/assistant/edit", headers=headers, json={
        "post_text": parts[0], "instruction": "Fix it", "parts": parts, **body})
    assert response.status_code == 200, response.text
    return response.json()


def test_only_the_picked_part_changes_and_the_rest_is_context(user, as_user, client, llm):
    llm.queue({"reply": "Fixed.", "parts": ["The link is in bio."]})

    body = _edit(client, as_user, [POST, COMMENT, "last"], edit_part=2, quick_action="grammar")

    assert body["new_parts"] == [POST, "The link is in bio.", "last"]
    assert body["part_sources"] == [1, 2, 3]
    assert f'<part n="2">\n{COMMENT}\n</part>' in llm.last_prompt
    assert f'<context n="1">\n{POST}\n</context>' in llm.last_prompt
    assert scope.SCOPE_SYSTEM in llm.calls[0].system


def test_context_parts_the_model_hands_back_are_dropped(user, as_user, client, llm):
    llm.queue({"reply": "Fixed.", "parts": [POST, "The link is in bio."]})

    body = _edit(client, as_user, [POST, COMMENT], edit_part=2, instruction_typed=True)

    assert body["new_parts"] == [POST, "The link is in bio."]


def test_a_one_tap_command_never_splits_the_picked_part(user, as_user, client, llm):
    llm.queue({"reply": "Fixed.", "parts": ["One.", "Two."]})

    body = _edit(client, as_user, ["One. Two.", COMMENT], edit_part=1, quick_action="fix-format")

    assert body["new_parts"] == ["One.\n\nTwo.", COMMENT]


def test_make_a_thread_splits_the_post_and_leaves_its_comment_last(user, as_user, client, llm):
    first, second = "The first whole idea of it. " * 4, "The second whole idea of it. " * 4
    llm.queue({"reply": "Split.", "parts": [first, second]})

    body = _edit(client, as_user, [first + second, COMMENT], edit_part=1, action="thread", target_char_limit=280)

    assert body["new_parts"] == [first.strip(), second.strip(), COMMENT]
    assert body["part_sources"] == [1, None, 2]
    assert body["reply"].startswith("Split into 2 parts")


def test_make_a_thread_past_the_part_maximum_changes_nothing(user, as_user, client, llm):
    long = "A whole idea that stands on its own. " * 5
    llm.queue({"reply": "Split.", "parts": [long, long + "More."]})

    body = _edit(client, as_user, [long * 2, *[COMMENT] * 24], edit_part=1, action="thread")

    assert body["new_parts"] is None and body["part_sources"] == []
    assert body["reply"] == "The post stays as it was."


def test_a_picked_part_over_the_cap_is_named_by_its_place(user, as_user, client, llm):
    llm.queue({"reply": "Shorter.", "parts": ["b" * 120]})

    body = _edit(client, as_user, [POST, "b" * 200], edit_part=2, action="shorten", target_char_limit=100)

    assert body["parts_over_limit"] == [2]


def test_an_empty_comment_can_be_written(user, as_user, client, llm):
    llm.queue({"reply": "Wrote it.", "parts": ["Try it: postory.io"]})

    body = _edit(client, as_user, [POST, ""], edit_part=2, instruction_typed=True)

    assert body["new_parts"] == [POST, "Try it: postory.io"]


def test_a_picture_only_part_keeps_its_place_when_every_part_is_edited(user, as_user, client, llm):
    llm.queue({"reply": "Fixed.", "parts": ["First.", "Third."]})

    body = _edit(client, as_user, ["first", "", "third"], quick_action="grammar")

    assert body["new_parts"] == ["First.", "", "Third."]
    assert body["part_sources"] == [1, 2, 3]


def test_a_long_part_split_to_fit_leaves_the_comment_its_source(user, as_user, client, llm):
    long = " ".join(["This sentence keeps the thread going."] * 12)
    llm.queue({"reply": "Fixed.", "parts": [long, "The link is in bio."]})

    body = _edit(client, as_user, [long.lower(), COMMENT], target_char_limit=280, quick_action="grammar")

    assert all(post_length(None, part) <= 280 for part in body["new_parts"])
    assert body["part_sources"] == [1, *[None] * (len(body["new_parts"]) - 2), 2]


@pytest.mark.parametrize("before, after, expected", [
    (["a", "b", "c"], ["a", "c"], [1, 3]),
    (["a", "c"], ["a", "new", "c"], [1, None, 2]),
    (["a", "b"], ["b", "a"], [2, 1]),
    (["a", "b"], ["A!", "B!"], [1, 2]),
    (["a", "", ""], ["A!", "", ""], [1, 2, 3]),
])
def test_part_sources(before, after, expected):
    assert scope.part_sources(before, after) == expected
