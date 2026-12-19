"""The one fast formatter (``post_format``): its rules' source, its
parallel per-text calls, and the assistant's quick actions reading those rules from
the server. The model is always the fake client (no test calls a model)."""

from __future__ import annotations

import asyncio

import pytest

from app.models.skill import Skill
from app.services import post_format
from app.services.post_format import (
    FIX_ONLY_INSTRUCTIONS,
    POST_FORMAT_INSTRUCTIONS,
    format_rules,
    format_texts,
    user_format,
)
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

TARGETS = ("app.services.post_format.get_llm_client",)


@pytest.fixture()
def user(db):
    """A funded account: the assistant's credit gate refuses an empty ledger."""
    from tests.factories import make_user
    from tests.factories.credits import make_credit_purchase

    user = make_user(db)
    make_credit_purchase(db, user)
    return user


def _skill(db, user, *, slug="fix-format", instructions="Always add emojis.", is_default=True, enabled=True):
    skill = Skill(
        user_id=user.id, name="Post format", slug=slug, description="Fix and format",
        instructions=instructions, is_default=is_default, enabled=enabled,
    )
    db.add(skill)
    db.flush()
    return skill


# ── format_rules ────────────────────────────────────────────────────────────


def test_rules_are_the_built_in_text_without_a_skill(db, user):
    assert format_rules(db, user) == POST_FORMAT_INSTRUCTIONS


def test_the_users_default_skill_wins_over_the_built_in_text(db, user):
    _skill(db, user, instructions="Always add emojis.")
    assert format_rules(db, user) == "Always add emojis."
    assert format_rules(db, user.id) == "Always add emojis."


def test_the_skill_turned_off_leaves_the_fixes_alone(db, user):
    _skill(db, user, enabled=False)
    assert format_rules(db, user) == FIX_ONLY_INSTRUCTIONS


@pytest.mark.parametrize("kwargs", [
    {"slug": "post-format"},  # the old command: no default has it
    {"is_default": False},
    {"slug": "my-format"},
    {"instructions": "   "},
])
def test_an_own_other_or_blank_skill_never_formats(db, user, kwargs):
    _skill(db, user, **kwargs)
    assert format_rules(db, user) == POST_FORMAT_INSTRUCTIONS


def test_use_automatically_off_leaves_the_chats_own_format_to_the_fixes_but_not_a_call(db, user):
    """Fix & Format keeps the switch too. Off: a chat format on words alone is the fixes only;
    a button, MCP or the API (``chosen`` None) and a /fix-format turn format by the skill."""
    skill = _skill(db, user)
    skill.auto_apply = False
    db.commit()
    assert user_format(db, user, []).rules == FIX_ONLY_INSTRUCTIONS
    assert user_format(db, user, []).skill is None
    assert user_format(db, user).rules == "Always add emojis."
    assert user_format(db, user, [str(skill.id)]).rules == "Always add emojis."


def test_another_users_skill_is_not_read(db, user):
    from tests.factories import make_user

    other = make_user(db)
    _skill(db, other, instructions="Other user's rules.")
    assert format_rules(db, user) == POST_FORMAT_INSTRUCTIONS


def test_the_built_in_text_fixes_then_formats_with_the_editor_dash_rule():
    text = POST_FORMAT_INSTRUCTIONS
    assert text.startswith("Fix grammar, spelling, punctuation and typos")
    assert "never translate" in text
    assert 'Use "-" in lists' in text
    assert "No hashtags or emojis" in text
    # An editor adds no em dash and keeps the author's (EDITOR_EM_DASH_RULE).
    assert "Never add an em dash" in text and "Keep one the author wrote" in text


def test_the_lean_call_counts_sentences_first_and_shows_the_layout():
    # Without thinking Haiku kept 3-sentence texts one block or "unchanged" on the default
    # rules: the answer counts sentences before the text, the prompt says a
    # one-block text the rules split is never null, and one example shows the \\n\\n breaks.
    props = post_format.FORMAT_SCHEMA["properties"]
    assert list(props) == ["sentences", "new_post_text"]
    assert post_format.FORMAT_SCHEMA["required"] == ["sentences", "new_post_text"]
    assert "\\n\\n" in props["new_post_text"]["description"]
    system = post_format.FORMAT_SYSTEM_PROMPT
    assert post_format.LAYOUT_RULE in system and post_format.LAYOUT_EXAMPLE in system
    assert "at least two paragraphs" in post_format.LAYOUT_RULE
    assert "never null" in post_format.LAYOUT_RULE
    assert "\\n\\nThe team loves" in post_format.LAYOUT_EXAMPLE


async def test_a_network_cap_is_stated_and_none_without_one(monkeypatch):
    fake = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(
        {"sentences": 3, "new_post_text": None}, repeat_last=True), targets=TARGETS)
    await format_texts(["a post"], "rules", char_limit=280, platform="x")
    await format_texts(["a post"], "rules")
    assert "Keep the post within 280 characters" in fake.prompts[0]
    assert "Keep the post within" not in fake.prompts[1]


# ── format_texts ────────────────────────────────────────────────────────────


async def test_every_text_is_formatted_on_its_own_with_the_rules(monkeypatch):
    fake = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(
        {"new_post_text": "One fixed."},
        {"new_post_text": "Two fixed."},
    ), targets=TARGETS)

    result = await format_texts(["One fxed.", "Two fxed."], "MY RULES", action="fix-format")

    assert fake.call_count == 2
    assert sorted(t.new_text for t in result.texts) == ["One fixed.", "Two fixed."]
    for call in fake.calls:
        assert call.model == post_format.MODEL and call.purpose == "post_assistant"
        assert "MY RULES" in call.prompt and "Action: Fix & format." in call.prompt
        assert call.prompt.count("Current post text:") == 1
        # The lean call: no thinking, the text alone (no reply, language or length fields).
        assert call.thinking is False
        assert call.schema == post_format.FORMAT_SCHEMA and call.system == post_format.FORMAT_SYSTEM_PROMPT
        assert "`reply`" not in call.prompt
    # One text per call: a part's boundary never moves.
    assert {("One fxed." in p) + ("Two fxed." in p) for p in fake.prompts} == {1}
    assert result.changed and result.reply == "" and not result.schema_miss


async def test_the_texts_run_in_parallel(monkeypatch):
    running = {"now": 0, "most": 0}

    class Concurrent:
        async def complete(self, prompt, **kwargs):
            running["now"] += 1
            running["most"] = max(running["most"], running["now"])
            await asyncio.sleep(0.05)
            running["now"] -= 1
            return {"reply": "ok", "new_post_text": None}

    monkeypatch.setattr("app.services.post_format.get_llm_client", lambda: Concurrent())
    await format_texts(["a", "b", "c"], "rules")
    assert running["most"] == 3


async def test_an_unchanged_text_is_none_and_a_blank_one_makes_no_call(monkeypatch):
    fake = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(
        {"new_post_text": "  Fine as is.  "}, repeat_last=True,
    ), targets=TARGETS)

    result = await format_texts(["Fine as is.", "   "], "rules")

    assert fake.call_count == 1
    assert [t.new_text for t in result.texts] == [None, None]
    assert not result.changed and not result.schema_miss


async def test_a_broken_answer_is_a_schema_miss_and_no_edit(monkeypatch):
    install_fake_openrouter(monkeypatch, FakeOpenRouterClient("not json"), targets=TARGETS)

    result = await format_texts(["a post"], "rules")

    assert result.schema_miss and result.texts[0].new_text is None


async def test_a_text_formatted_past_its_limit_keeps_the_original(monkeypatch):
    install_fake_openrouter(monkeypatch, FakeOpenRouterClient(
        {"reply": "Done.", "new_post_text": "x" * 290}, repeat_last=True,
    ), targets=TARGETS)

    result = await format_texts(["short post"], "rules", char_limit=280, platform="x")

    assert result.texts[0].new_text is None and result.texts[0].over_limit
    assert result.over_limit == [0]


@pytest.mark.parametrize("action,needle", [
    ("format", "fix no typo"),
    ("grammar", "Do not reformat"),
    ("fix-format", "its line breaks and paragraphs too"),
])
async def test_each_action_states_its_own_block(monkeypatch, action, needle):
    fake = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(
        {"reply": "ok", "new_post_text": None}), targets=TARGETS)
    await format_texts(["a post"], "rules", action=action)
    assert needle in fake.prompts[0]


async def test_a_failed_call_raises():
    from app.services.llm import LLMError

    class Down:
        async def complete(self, prompt, **kwargs):
            raise LLMError("down")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("app.services.post_format.get_llm_client", lambda: Down())
        with pytest.raises(LLMError):
            await format_texts(["a", "b"], "rules")


# ── the assistant's quick actions ──────────────────────────────────────────


async def test_a_quick_action_reads_the_users_rules_on_the_server(db, user, monkeypatch):
    from fastapi import BackgroundTasks

    from app.schemas.assistant import AssistantEditRequest
    from app.services import assistant_edit

    _skill(db, user, instructions="Always add emojis.")
    db.commit()
    fake = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(
        {"reply": "Done", "new_post_text": "Fixed 🎉"}), targets=TARGETS)

    response = await assistant_edit.assistant_edit(
        AssistantEditRequest(post_text="fixd", instruction="Fix and format this post.",
                             quick_action="fix-format"),
        user, db, BackgroundTasks(),
    )

    assert response.new_post_text == "Fixed 🎉"
    # The modal keeps its reply schema; a quick action runs without thinking.
    assert fake.calls[0].thinking is False and fake.calls[0].schema == post_format.RESPONSE_SCHEMA
    prompt = fake.prompts[0]
    assert "Always add emojis." in prompt and "Action: Fix & format." in prompt
    assert "No hashtags or emojis" not in prompt


async def test_cuts_format_tail_and_a_typed_edit(db, user, monkeypatch):
    from fastapi import BackgroundTasks

    from app.schemas.assistant import AssistantEditRequest
    from app.services import assistant_edit

    fake = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(
        {"reply": "Cut", "candidates": ["short"]},
        {"reply": "Done", "new_post_text": "Rewritten"},
    ), targets=TARGETS)

    await assistant_edit.assistant_edit(
        AssistantEditRequest(post_text="a longer post", instruction="Shorten.", target_char_limit=10,
                             format_rules=True),
        user, db, BackgroundTasks(),
    )
    await assistant_edit.assistant_edit(
        AssistantEditRequest(post_text="a post", instruction="Make it punchier", instruction_typed=True),
        user, db, BackgroundTasks(),
    )

    cut, typed = fake.prompts
    assert all(call.thinking for call in fake.calls)  # not a quick action: thinking as before
    assert POST_FORMAT_INSTRUCTIONS.strip() in cut and "Action:" not in cut
    assert "Format rules." not in typed


def test_quick_action_and_a_copilot_action_are_exclusive():
    from pydantic import ValidationError

    from app.schemas.assistant import AssistantEditRequest

    with pytest.raises(ValidationError):
        AssistantEditRequest(post_text="p", instruction="i", quick_action="format", action="improve")
