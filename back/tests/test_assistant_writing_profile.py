"""The in-modal assistant's writers of new wording read
the account's writing profile; Fix, Translate and Cut to N do not.

The route, the schema, the account read and ``usable_voice_text`` (the switch and the
10-post gate) are real; only the model seam and the corpus count are faked.
"""

from __future__ import annotations

import pytest

from app.agents.tools.voice_tools import REWRITE_PROFILE_HEADER
from tests.factories import make_user
from tests.factories.connections import make_bluesky_connection
from tests.factories.credits import make_credit_purchase
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

pytestmark = pytest.mark.integration

URL = "/api/assistant/edit"
PROFILE = "Tone: dry.\nCasing: all lowercase."
POST = "Shipping beats planning. Every single time."
TRANSLATE = "Translate this post to Ukrainian. Keep the meaning, formatting, and structure. Return only the translated post."


@pytest.fixture()
def user(db):
    user = make_user(db)
    make_credit_purchase(db, user)
    return user


@pytest.fixture()
def llm(monkeypatch):
    return install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient(repeat_last=True), targets=("app.services.post_format.get_llm_client",),
    )


def _account(db, user, monkeypatch, *, posts=10, matching=True, own=True):
    """``own``: the profile is the user's edit; else the built one (the same text),
    which alone waits for the 10 posts."""
    connection = make_bluesky_connection(db, user, voice_matching_enabled=matching)
    if own:
        connection.voice_profile_override = PROFILE
        connection.voice_profile_auto = False
    else:
        connection.voice_profile = {"tone": "dry.", "casing": "all lowercase."}
    db.flush()
    monkeypatch.setattr("app.services.voice_corpus.voice_corpus_counts", lambda db, conn: (posts, 0))
    return connection


def _edit(client, headers, connection, **body):
    payload = {"post_text": POST, "instruction": "make it more casual", "social_connection_id": str(connection.id),
               **body}
    response = client.post(URL, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    return response


def test_a_typed_instruction_writes_in_the_accounts_profile(db, user, as_user, client, llm, monkeypatch):
    connection = _account(db, user, monkeypatch)
    llm.queue({"reply": "Done.", "new_post_text": "shipping wins."})
    _edit(client, as_user, connection, instruction_typed=True, caller="studio_modal")
    assert f"{REWRITE_PROFILE_HEADER}\n<writing-profile>\n{PROFILE}\n</writing-profile>" in llm.last_prompt
    # Before the instruction: the instruction stays the last block.
    assert llm.last_prompt.rstrip().endswith("User instruction: make it more casual")


def test_a_typed_thread_instruction_writes_in_the_profile(db, user, as_user, client, llm, monkeypatch):
    connection = _account(db, user, monkeypatch)
    llm.queue({"reply": "Done.", "parts": ["one.", "two."]})
    _edit(client, as_user, connection, instruction_typed=True, parts=["One idea here.", "Another idea here."])
    assert PROFILE in llm.last_prompt


def test_improve_writes_in_the_profile_and_shorten_does_not(db, user, as_user, client, llm, monkeypatch):
    connection = _account(db, user, monkeypatch)
    llm.queue({"reply": "Done.", "parts": ["shipping wins."]})
    _edit(client, as_user, connection, action="improve", instruction="Improve this post.")
    assert PROFILE in llm.last_prompt
    _edit(client, as_user, connection, action="shorten", instruction="Shorten this post.")
    assert REWRITE_PROFILE_HEADER not in llm.last_prompt


@pytest.mark.parametrize("matching, posts, own", [(False, 10, True), (True, 9, False)],
                         ids=["switch-off", "built-under-10-posts"])
def test_switch_off_or_under_the_gate_sends_no_profile(db, user, as_user, client, llm, monkeypatch, matching, posts, own):
    connection = _account(db, user, monkeypatch, matching=matching, posts=posts, own=own)
    llm.queue({"reply": "Done.", "new_post_text": "shipping wins."})
    _edit(client, as_user, connection, instruction_typed=True)
    assert REWRITE_PROFILE_HEADER not in llm.last_prompt and PROFILE not in llm.last_prompt


def test_the_users_own_profile_counts_under_10_posts(db, user, as_user, client, llm, monkeypatch):
    """A profile the user wrote is followed whatever the post count."""
    connection = _account(db, user, monkeypatch, posts=0)
    llm.queue({"reply": "Done.", "new_post_text": "shipping wins."})
    _edit(client, as_user, connection, instruction_typed=True)
    assert PROFILE in llm.last_prompt


@pytest.mark.parametrize("body", [
    {"instruction": "Fix grammar."},
    {"instruction": TRANSLATE},
    {"instruction": "Shorten this post to at most 30 characters.", "target_char_limit": 30},
], ids=["fix", "translate", "cut"])
def test_fix_translate_and_cut_prompts_never_change(db, user, as_user, client, llm, monkeypatch, body):
    """One-tap commands keep the user's words: the profile is never read and the prompt
    is byte for byte the one the account without a profile gets."""
    connection = _account(db, user, monkeypatch, matching=False)
    llm.queue({"reply": "Done.", "new_post_text": "x", "candidates": ["x"]})
    _edit(client, as_user, connection, **body)
    without = llm.last_prompt
    connection.voice_matching_enabled = True
    db.flush()
    _edit(client, as_user, connection, **body)
    assert llm.last_prompt == without
    assert REWRITE_PROFILE_HEADER not in without and PROFILE not in without
