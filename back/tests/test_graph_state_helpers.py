"""The state→prompt rendering layer every graph agent is built on.

These helpers turn the session-state dict into the text interpolated into agent
instructions. They run *inside* instruction builders: an exception here kills the whole
turn before any node runs, and a wrong branch silently changes what the model is told
with no other symptom. What is pinned is the *branching*, not the prose — which fallback
chain wins, which block is rendered vs omitted, which malformed inputs must never raise.

The readers these lines are built from are held in `test_state_display_helpers.py`, the
preferences in `test_agent_preference_helpers.py`.
"""

from __future__ import annotations

import app.agents.shared.state_helpers as sh
from app.services.post_formats import resolve_format


# --- build_creator_config_display ---- #
def test_creator_config_lists_only_what_is_set_and_no_post_type_catalogue(monkeypatch):
    """A Home chat sets no field — no "not set" lines and no post-type catalogue (its "Personal
    Story" pulled against no-invented-life; the angle slots shape each post), and no DB read."""
    def _boom():
        raise AssertionError("no post-type read")
    monkeypatch.setattr("app.database.SessionLocal", _boom)
    assert sh.build_creator_config_display({}) == ""
    assert sh.build_creator_config_display({"language": [{"name": "English"}]}) == "Languages: English"


def test_creator_config_renders_the_three_config_lines(monkeypatch):
    """These labels are the contract the writer prompt reads; a renamed line leaves
    the model with an unlabelled value it has to guess at."""
    out = sh.build_creator_config_display(
        {
            "language": [{"name": "English"}],
            "char_limit": 280,
        },
        resolve_format("listicle"),
    )
    assert "Languages: English" in out
    assert "Post format: Listicle. " in out and resolve_format("listicle").instruction in out
    assert "Char limit: up to 280 characters" in out
    assert "Posts language" not in out  # no code-guessed language
