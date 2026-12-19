"""Per-account opt-in persists through independent preference updates, without model calls."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.schemas.auth import UserResponse
from app.schemas.creator_settings import AgentPreferences, AgentPreferencesUpdate, LocalSubscriptions
from app.services.creator_settings import set_section, update_agent_preferences
from app.services.llm.local_ai_access import preferences
from app.services.llm.local_ai_contracts import PROVIDERS

OFF = dict.fromkeys(PROVIDERS, False)


def test_legacy_or_malformed_preferences_default_off():
    for value in (None, {}, {"local_subscriptions": None}, {"local_subscriptions": "bad"}):
        assert preferences(value) == OFF
    assert preferences({"local_subscriptions": {"claude": 1, "codex": True}}) == {**OFF, "codex": True}


def test_every_registry_provider_has_a_flag_off_by_default():
    """A new provider row (local_ai_contracts.PROVIDERS) gets its General settings flag with nothing else to add."""
    assert set(LocalSubscriptions.model_fields) == set(PROVIDERS), (
        "schemas/creator_settings.LocalSubscriptions must carry one flag per local_ai_contracts.PROVIDERS key")
    assert LocalSubscriptions().model_dump() == OFF
    assert set(UserResponse.model_fields["local_subscriptions"].annotation.model_fields) == set(PROVIDERS)


@pytest.mark.parametrize("provider", list(PROVIDERS))
def test_partial_schema_does_not_send_unmentioned_instructions_or_sibling_flag(provider):
    patch = AgentPreferencesUpdate.model_validate({"local_subscriptions": {provider: True}})
    assert patch.model_dump(exclude_unset=True) == {"local_subscriptions": {provider: True}}


def test_an_unknown_provider_flag_is_refused_on_save_and_ignored_when_read():
    with pytest.raises(ValidationError) as caught:
        AgentPreferencesUpdate.model_validate({"local_subscriptions": {"codex": True, "mistral": True}})
    assert [(e["type"], e["loc"]) for e in caught.value.errors()] == [("extra_forbidden", ("local_subscriptions", "mistral"))]
    stored = AgentPreferences(local_subscriptions={"codex": True, "retired": True})
    assert stored.local_subscriptions.model_dump() == {**OFF, "codex": True}


def test_locked_merge_reads_latest_flags_before_instruction_patch():
    user = SimpleNamespace(agent_preferences={"local_subscriptions": {"claude": False}})
    latest = {"local_subscriptions": {"claude": True, "codex": True},
              "writer_preferences": {"content": "Keep the writer", "enabled": False}}
    db = Mock()
    def refresh(row, **kwargs):
        if kwargs.get("with_for_update"):
            row.agent_preferences = latest.copy()
    db.refresh.side_effect = refresh
    set_section(db, user, "assistant_preferences", {"content": "New instruction", "enabled": True})
    assert user.agent_preferences["local_subscriptions"] == {"claude": True, "codex": True}
    assert user.agent_preferences["writer_preferences"] == latest["writer_preferences"]
    assert user.agent_preferences["assistant_preferences"]["content"] == "New instruction"
    db.refresh.assert_any_call(user, with_for_update=True)


def test_toggle_patch_keeps_sibling_and_instructions_from_latest_db_row():
    user = SimpleNamespace(agent_preferences={})
    db = Mock()
    def refresh(row, **kwargs):
        if kwargs.get("with_for_update"):
            row.agent_preferences = {"local_subscriptions": {"claude": False, "codex": True},
                                      "assistant_preferences": {"content": "Already saved"}}
    db.refresh.side_effect = refresh
    update_agent_preferences(db, user, {"local_subscriptions": {"claude": True}})
    assert user.agent_preferences["local_subscriptions"] == {"claude": True, "codex": True}
    assert user.agent_preferences["assistant_preferences"] == {"content": "Already saved"}
