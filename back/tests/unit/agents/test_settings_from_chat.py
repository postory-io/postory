"""The user's settings changed from a chat turn, and what reaches the writers.

A typed ask ("remember I never use hashtags", "save this as a skill", "stop writing in my
style on X") changes the setting at once through the path Settings saves it by
(``services/settings_changes``) and its card's Undo restores it exactly — once, and only
while the setting still holds what the change wrote. The manage planner's ops are applied
by ``manage_settings.run_settings_ops`` and worded by ``manage_finalize``. The in-modal
edit reads the creator's instructions beside the profile. No model is called.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.agents.graph.manage_finalize import _settings_text
from app.agents.graph.pipeline.manage_schemas import ManageOperation
from app.agents.graph.pipeline.manage_settings import run_settings_ops, settings_block
from app.agents.shared.constants import SETTINGS_CHANGES_KEY
from app.models.skill import Skill
from app.services import settings_changes as changes
from app.services.creator_settings import get_agent_preferences, set_section
from tests.factories import make_user
from tests.factories.connections import make_connection

pytestmark = pytest.mark.db


def _log(setting: dict, offer: str = "o1") -> list:
    return [{"ts": 1.0, "cards": [{"kind": "settings_change", "offer_id": offer, "setting": setting}]}]


def test_a_section_change_merges_switches_on_and_undoes_exactly(db):
    user = make_user(db, agent_preferences={
        "assistant_preferences": {"content": "Be brief.", "enabled": True},
        "writer_preferences": {"content": "Short lines.", "enabled": False},
    })
    setting = changes.section_change(db, user, "writer", "Short lines.\nNever use hashtags.")
    prefs = get_agent_preferences(db, user)
    assert prefs["writer_preferences"] == {"content": "Short lines.\nNever use hashtags.", "enabled": True}
    assert prefs["assistant_preferences"]["content"] == "Be brief."  # merged, never replaced
    assert setting["before_text"] == "Short lines." and setting["before_on"] is False

    log = changes.undo_in_log(db, user, _log(setting), "o1")
    assert get_agent_preferences(db, user)["writer_preferences"] == {"content": "Short lines.", "enabled": False}
    assert log[0]["cards"][0]["setting"]["undone"] is True
    with pytest.raises(changes.SettingRefused) as again:
        changes.undo_in_log(db, user, log, "o1")
    assert again.value.code == "undone"
    assert changes.undo_in_log(db, user, log, "other") is None


def test_an_undo_never_overwrites_an_edit_made_since(db):
    user = make_user(db)
    setting = changes.section_change(db, user, "assistant", "Answer shorter.")
    set_section(db, user, "assistant_preferences", {"content": "Edited in Settings.", "enabled": True})
    with pytest.raises(changes.SettingRefused) as refused:
        changes.undo(db, user, setting)
    assert refused.value.code == "changed"
    assert get_agent_preferences(db, user)["assistant_preferences"]["content"] == "Edited in Settings."


def test_a_section_over_the_cap_is_refused_and_nothing_changes(db):
    user = make_user(db)
    with pytest.raises(changes.SettingRefused) as refused:
        changes.section_change(db, user, "writer", "x" * 2001)
    assert refused.value.code == "too_long"
    assert get_agent_preferences(db, user)["writer_preferences"]["content"] == ""


def test_an_account_rule_and_the_voice_switch_change_and_undo(db, monkeypatch):
    user = make_user(db)
    conn = make_connection(db, user, platform="x", platform_username="me", writer_instructions=None,
                           voice_matching_enabled=True)
    setting = changes.account_instructions_change(db, user, conn.id, "Always end with a question.")
    db.refresh(conn)
    assert conn.writer_instructions == "Always end with a question."
    assert setting["account"].endswith("@me")
    changes.undo(db, user, setting)
    db.refresh(conn)
    assert conn.writer_instructions is None

    with pytest.raises(changes.SettingRefused) as nothing:  # switched on, no posts: never on
        changes.voice_change(db, user, conn.id, False)
    assert "nothing to turn off" in nothing.value.message
    assert changes.voice_on_ids(db, user, [str(conn.id)]) == []

    conn.voice_matching_enabled = True  # the off above was saved: switched on again, with posts now
    db.commit()
    monkeypatch.setattr("app.services.voice_corpus.voice_corpus_counts", lambda db_, conn_: (12, 0))
    assert changes.voice_on_ids(db, user, [str(conn.id)]) == [str(conn.id)]
    off = changes.voice_change(db, user, conn.id, False)
    db.refresh(conn)
    assert conn.voice_matching_enabled is False and off["before_on"] is True
    monkeypatch.setattr("app.services.voice_corpus.voice_corpus_counts", lambda db_, conn_: (0, 0))
    with pytest.raises(changes.SettingRefused) as on:
        changes.voice_change(db, user, conn.id, True)  # no archive posts: never "on" in silence
    assert on.value.code in ("voice_not_ready", "voice_plan")
    changes.undo(db, user, off)
    db.refresh(conn)
    assert conn.voice_matching_enabled is True


def test_a_skill_is_saved_changed_deleted_and_each_undone(db):
    user = make_user(db)
    made = changes.skill_save_change(user, None, {"name": "Hook first", "description": "Open with the hook",
                                                  "instructions": "Start with the hook."})
    skill_id = made["skill_after"]["id"]
    assert made["skill_before"] is None and made["skill_after"]["slug"] == "hook-first"

    changed = changes.skill_save_change(user, "hook-first", {"instructions": "Start with the hook. No em dashes."})
    assert changed["skill_before"]["instructions"] == "Start with the hook."
    changes.undo(db, user, changed)
    db.expire_all()
    assert db.get(Skill, uuid.UUID(skill_id)).instructions == "Start with the hook."

    gone = changes.skill_delete_change(user, "hook-first")
    db.expire_all()
    assert db.get(Skill, uuid.UUID(skill_id)) is None
    changes.undo(db, user, gone)  # made again as it was
    again = db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "hook-first").one()
    assert again.instructions == "Start with the hook." and again.description == "Open with the hook"

    created = changes.skill_save_change(user, None, {"name": "Temp", "description": "t", "instructions": "t"})
    changes.undo(db, user, created)  # a new skill's Undo deletes it
    assert db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "temp").first() is None


def test_a_skills_command_is_changed_by_chat_and_undone(db):
    """new_slug; a taken or default one is refused, Undo gives the old command back."""
    from app.services.skills import list_user_skills

    user = make_user(db)
    list_user_skills(db, user.id)
    for name in ("Hook first", "Other"):
        changes.skill_save_change(user, None, {"name": name, "description": "d", "instructions": "One."})
    state = {"_user_id": str(user.id)}

    def run(**fields):
        state.pop(SETTINGS_CHANGES_KEY, None)
        asyncio.run(run_settings_ops(state, [ManageOperation(action="save_skill", **fields)]))
        return state[SETTINGS_CHANGES_KEY]

    held = run(skill="hook-first", new_slug="/Hook")
    setting = held["cards"][0]["setting"]
    assert (setting["skill_before"]["slug"], setting["skill_after"]["slug"]) == ("hook-first", "hook")
    verbatim: dict = {}
    assert _settings_text(held, verbatim) == "Updated the skill [[SET1]]. Type [[SET2]] to use it."
    assert verbatim["[[SET2]]"] == "/hook"
    assert run(skill="hook", new_slug="other")["failures"] == ["/other is already taken. Choose another."]
    assert run(skill="fix-format", new_slug="mine")["failures"] == [
        "/fix-format is a default skill: its command can't change."]
    assert run(skill="hook", new_slug="/two words")["failures"] == [
        "/two words can't be a command: use lowercase letters, digits and single hyphens, 64 characters at most."]
    changes.undo(db, user, setting)
    db.expire_all()
    assert db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "hook-first").one().instructions == "One."
    assert run(skill_name="New", skill_instructions="Do it.", new_slug="mine")["cards"][0]["setting"]["skill_after"][
        "slug"] == "mine"


def test_an_older_skill_card_undoes_after_the_delete_was_undone(db):
    """QA FIX 3: change, delete, Undo the delete (a new id), then Undo the change: the
    skill is found by its slug, never "That skill was deleted since"."""
    user = make_user(db)
    changes.skill_save_change(user, None, {"name": "Hook first", "description": "d", "instructions": "One."})
    changed = changes.skill_save_change(user, "hook-first", {"instructions": "Two."})
    changes.undo(db, user, changes.skill_delete_change(user, "hook-first"))
    changes.undo(db, user, changed)
    db.expire_all()
    assert db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "hook-first").one().instructions == "One."


def test_a_default_skill_is_never_deleted_from_the_chat(db):
    """A default is turned off in Settings, never deleted; the reply says so."""
    from app.services.skills import list_user_skills

    user = make_user(db)
    list_user_skills(db, user.id)
    with pytest.raises(changes.SettingRefused) as refused:
        changes.skill_delete_change(user, "fix-format")
    assert refused.value.code == "skill_is_default"
    assert refused.value.message.startswith("/fix-format is a default skill: turn it off in Settings")
    assert db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "fix-format").count() == 1


def test_a_skill_the_user_does_not_have_is_a_refusal_naming_why(db):
    user = make_user(db)
    with pytest.raises(changes.SettingRefused) as refused:
        changes.skill_delete_change(user, "no-such-skill")
    assert refused.value.code == "not_found"


def test_a_skill_is_turned_off_and_made_always_by_chat(db):
    """The chat turns a skill on or off and always, as Settings, MCP and the API do; the settings
    it reads say which are off and always."""
    from app.services.skills import list_user_skills

    user = make_user(db)
    list_user_skills(db, user.id)
    changes.skill_save_change(user, None, {"name": "Brand", "description": "d", "instructions": "Teal."})
    state = {"_user_id": str(user.id)}

    asyncio.run(run_settings_ops(state, [ManageOperation(action="save_skill", skill="brand", skill_always=True)]))
    asyncio.run(run_settings_ops(state, [ManageOperation(action="save_skill", skill="post-from-link", skill_auto=False)]))
    asyncio.run(run_settings_ops(state, [ManageOperation(action="save_skill", skill="viral-post", skill_on=False)]))

    db.expire_all()
    rows = {s.slug: s for s in db.query(Skill).filter(Skill.user_id == user.id)}
    assert (rows["brand"].always, rows["viral-post"].enabled, rows["post-from-link"].auto_apply) == (True, False, False)
    block = settings_block(state)
    assert "brand: Brand (always)" in block and "viral-post: Viral post (off)" in block
    assert f"post-from-link: {rows['post-from-link'].name} (manual)" in block

    # Undo gives both back (qa round 2): the card carries on/off and always, and its Undo restores them.
    cards = state[SETTINGS_CHANGES_KEY]["cards"]
    off_card = cards[-1]["setting"]
    assert (off_card["skill_before"]["enabled"], off_card["skill_after"]["enabled"]) == (True, False)
    changes.undo(db, user, off_card)
    db.expire_all()
    assert db.query(Skill).filter(Skill.user_id == user.id, Skill.slug == "viral-post").one().enabled is True


def test_the_planner_ops_apply_and_wait_for_the_reply(db):
    user = make_user(db)
    make_connection(db, user, platform="x", platform_username="a")
    make_connection(db, user, platform="bluesky", platform_username="b.bsky.social")
    db.commit()
    state = {"_user_id": str(user.id)}
    ops = [
        ManageOperation(action="set_instructions", section="writer", new_content="Never use hashtags."),
        ManageOperation(action="save_skill", skill_name="Hook first", skill_instructions="Start with the hook."),
        # Two accounts, none named: a question, never a guess.
        ManageOperation(action="set_voice", voice_on=True),
    ]
    out = asyncio.run(run_settings_ops(state, ops))
    assert out["done"] == 2 and out["failed"] == 0
    held = state[SETTINGS_CHANGES_KEY]
    assert [c["setting"]["what"] for c in held["cards"]] == ["instructions", "skill"]
    assert held["asks"] and "Which account?" in held["asks"][0]
    assert all(c["kind"] == "settings_change" and c["offer_id"] for c in held["cards"])

    block = settings_block(state)
    assert "Never use hashtags." in block and "hook-first: Hook first" in block

    verbatim: dict = {}
    text = _settings_text(held, verbatim)
    assert "Saved to your AI instructions for posts." in text
    # The command is a slot too: a model-written reply carries it verbatim.
    assert "Type [[SET2]] to use it." in text and verbatim["[[SET2]]"] == "/hook-first"
    assert "Hook first" in verbatim.values()


def test_the_in_modal_edit_reads_the_creators_instructions_beside_the_profile(db):
    from app.schemas.assistant import AssistantEditRequest
    from app.services import assistant_parts

    user = make_user(db, agent_preferences={"writer_preferences": {"content": "No hashtags.", "enabled": True}})
    conn = make_connection(db, user, platform="x", platform_username="me")
    db.commit()
    req = AssistantEditRequest(post_text="Hi", instruction="make it punchy", instruction_typed=True,
                               social_connection_id=conn.id, caller="studio_modal")
    ctx = assistant_parts.read_account_context(db, user.id, conn.id, with_samples=True)
    assert ctx.instructions == "No hashtags."
    blocks = assistant_parts.profile_blocks(req, ctx)
    assert "## Creator's Custom Instructions\n<user-provided-instructions>\nNo hashtags." in blocks[0]
    assert "the creator's instructions > the writing profile" in blocks[-1]
    # A constrained cut keeps the words: neither the profile nor the instructions.
    cut = req.model_copy(update={"target_char_limit": 100})
    assert assistant_parts.profile_blocks(cut, ctx) == []


def test_history_shows_a_settings_ask_as_saved_never_its_words():
    """QA FIX 1: "For my Bluesky account only: end every post with a question", read back
    in the history of a later "write a post", reached the X post too. The setting reaches
    each writer for the accounts it is for; the history keeps only that it was saved."""
    from types import SimpleNamespace

    from app.agents.graph.summaries import SETTINGS_ASK, build_conversation_tail
    from app.agents.shared.constants import SETTINGS_TURNS_KEY
    from tests.support.fakes.graph import text_event

    session = SimpleNamespace(
        events=[
            text_event("user", "For my Bluesky account only: end every post with a question.", invocation_id="set"),
            text_event("consultant", "Saved to the AI instructions for Bluesky.", invocation_id="set"),
            text_event("user", "write a post about our app", invocation_id="ask"),
            text_event("consultant", "Wrote post 1.", invocation_id="ask"),
        ],
        state={SETTINGS_TURNS_KEY: ["set"]},
    )
    tail = build_conversation_tail(session)
    assert "end every post with a question" not in tail
    assert SETTINGS_ASK in tail and "Saved to the AI instructions for Bluesky." in tail
    assert "write a post about our app" in tail


def test_a_saved_reply_language_outranks_the_commands_for_replies_only():
    """Stage 2: "always answer me in Ukrainian" was saved, every reply stayed English. The
    router reads the saved Assistant Instructions and names the language; replies take it,
    the posts keep the command's (TURN_LANGUAGE_KEY)."""
    from app.agents.graph.reply_language import (
        REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY, assistant_instructions_block, is_ukrainian)
    from app.agents.graph.routing import route_mapper
    from tests.support.fakes.graph import FakeCtx

    ctx = FakeCtx({"_turn_message": "write a post about tea"}, [])
    route_mapper(ctx, {"intent": "CREATE", "reason": "x", "reply_language": "English",
                       "instructed_reply_language": "Ukrainian"})
    assert is_ukrainian(ctx.state) and ctx.state[TURN_LANGUAGE_KEY] == "English"
    ctx = FakeCtx({"_turn_message": "write a post about tea"}, [])
    route_mapper(ctx, {"intent": "CREATE", "reason": "x", "reply_language": "English"})
    assert ctx.state[REPLY_LANGUAGE_KEY] == "English"

    state = {"_agent_preferences": {"assistant_preferences": {"enabled": True, "content": "Answer in Ukrainian."}}}
    assert "Answer in Ukrainian." in assistant_instructions_block(state)
    assert assistant_instructions_block({}) == ""


def test_a_rule_taken_out_reads_removed_and_stop_my_style_with_none_on_asks_nothing(db):
    verbatim: dict = {}
    card = {"setting": {"what": "instructions", "section": "writer",
                        "before_text": "Lowercase.\nNo hashtags.", "after_text": "Lowercase."}}
    assert _settings_text({"cards": [card]}, verbatim) == "Removed it from your AI instructions for posts."

    user = make_user(db)
    make_connection(db, user, platform="x", platform_username="a", voice_matching_enabled=True)
    make_connection(db, user, platform="bluesky", platform_username="b.bsky.social")
    db.commit()
    state = {"_user_id": str(user.id)}
    out = asyncio.run(run_settings_ops(state, [ManageOperation(action="set_voice", voice_on=False)]))
    held = state[SETTINGS_CHANGES_KEY]
    assert out["failed"] == 1 and not held["asks"] and not held["cards"]
    assert "nothing to turn off" in held["failures"][0]


def test_an_off_on_a_switch_shown_off_is_saved_so_a_profile_added_later_never_turns_it_on(db, monkeypatch):
    """Stored on, no profile yet (the page shows it off): "turn off writing in my style" answered
    "nothing to turn off" and left it on, so posts arriving later switched it on against the user's word."""
    user = make_user(db)
    named = make_connection(db, user, platform="x", platform_username="me", voice_matching_enabled=True)
    unnamed = make_connection(db, user, platform="bluesky", platform_username="me.bsky.social",
                              voice_matching_enabled=True)
    db.commit()
    with pytest.raises(changes.SettingRefused) as refused:
        changes.voice_change(db, user, named.id, False)
    assert refused.value.code == "unchanged"  # the reply may still say it was already off
    db.refresh(named)
    assert named.voice_matching_enabled is False

    # No account named, none on as the page shows it: each one stored on is saved off too.
    state = {"_user_id": str(user.id), "_connected_accounts": [
        {"id": str(unnamed.id), "platform": "bluesky", "username": "me.bsky.social"}]}
    asyncio.run(run_settings_ops(state, [ManageOperation(action="set_voice", voice_on=False)]))
    db.refresh(unnamed)
    assert unnamed.voice_matching_enabled is False

    monkeypatch.setattr("app.services.voice_corpus.voice_corpus_counts", lambda db_, conn_: (12, 0))
    assert changes.voice_on_ids(db, user, [str(named.id), str(unnamed.id)]) == []

