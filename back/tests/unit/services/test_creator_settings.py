"""Agent-preferences resolver (`app.services.creator_settings`).

`get_agent_preferences` merges stored prefs with per-section defaults so new sections always
render, and the merge is in-place on the ORM's JSON dict — invisible to SQLAlchemy because the
column is not `MutableDict`, so it never persists. The load-bearing properties: unknown keys
(`writer_preferences_list`) survive the merge, the merge only back-fills missing sections, and
the mutation does not leak to the database.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from app.services.creator_settings import get_agent_preferences, update_agent_preferences
from tests.factories import make_user

_DEFAULT = {
    "assistant_preferences": {"content": "", "enabled": True},
    "writer_preferences": {"content": "", "enabled": True},
}


def test_returns_default_two_section_dict_when_unset():
    user = SimpleNamespace(agent_preferences=None)

    assert get_agent_preferences(MagicMock(), user) == _DEFAULT


def test_missing_section_is_backfilled_and_stored_section_untouched():
    stored = {"assistant_preferences": {"content": "hi", "enabled": False}}
    user = SimpleNamespace(agent_preferences=stored)

    result = get_agent_preferences(MagicMock(), user)

    assert result["assistant_preferences"] == {"content": "hi", "enabled": False}
    assert result["writer_preferences"] == {"content": "", "enabled": True}


def test_unknown_writer_preferences_list_key_survives_the_merge():
    # The merge only iterates over `default` keys, so any extra key must pass through.
    stored = {
        "assistant_preferences": {"content": "a", "enabled": True},
        "writer_preferences": {"content": "w", "enabled": True},
        "writer_preferences_list": [{"connection_id": "c1", "content": "per-conn"}],
    }
    user = SimpleNamespace(agent_preferences=stored)

    result = get_agent_preferences(MagicMock(), user)

    assert result["writer_preferences_list"] == [{"connection_id": "c1", "content": "per-conn"}]


def test_in_place_merge_is_repeatable_and_never_persisted(db):
    user = make_user(db, agent_preferences={"assistant_preferences": {"content": "hi", "enabled": False}})
    db.flush()

    first = get_agent_preferences(db, user)
    assert "writer_preferences" in first  # back-filled in place

    second = get_agent_preferences(db, user)
    # Returns the same (already-mutated) ORM dict on the second call.
    assert second is first

    # The JSON column is not MutableDict, so the in-place back-fill is invisible to
    # SQLAlchemy: reloading the row from the DB shows the original stored value.
    db.expire(user)
    assert "writer_preferences" not in user.agent_preferences


def test_empty_update_preserves_the_object_and_commits():
    user = SimpleNamespace(agent_preferences={"assistant_preferences": {"content": "old"}})
    db = MagicMock()

    result = update_agent_preferences(db, user, {})

    assert user.agent_preferences == {"assistant_preferences": {"content": "old"}}
    assert result == user.agent_preferences
    db.commit.assert_called_once()
    db.refresh.assert_any_call(user, with_for_update=True)
    db.refresh.assert_any_call(user)
