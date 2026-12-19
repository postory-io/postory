"""A main account's version that is the shared words split by code ("Split to fit") follows later edits
of the shared text by code, free — as an extra account's does; an own text of it stays, as before."""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.thread_part_versions import _carry
from tests.unit.agents.test_keep_edit import (  # noqa: F401  (_models: autouse)
    EDITED, SHORT, TEXT, TH, X1, X2, X_PARTS, _models, _refresh, _state)


@pytest.mark.parametrize("keep", (True, False))
async def test_the_mains_split_is_made_again_from_the_edited_text(keep):
    notes, writer, texts = await _refresh(_state(TH, main=X1, versions={X1: X_PARTS}, keep=keep))
    assert " ".join(texts[X1]).split() == EDITED.split() and all(len(p) <= 280 for p in texts[X1])
    assert [p for p, _ in writer.platforms] == []  # Threads takes the shared text: no rewrite unasked
    assert notes == []  # no "keeps its own text"


async def test_an_edit_that_fits_the_main_shows_it_the_shared_text():
    _notes, _writer, texts = await _refresh(_state(TH, main=X1, versions={X1: X_PARTS}, edited=SHORT, keep=False))
    assert texts.get(X1) is None


async def test_an_account_on_the_mains_profile_follows_its_split_too():
    _notes, writer, texts = await _refresh(_state(X2, main=X1, versions={X2: X_PARTS}, keep=False))
    assert writer.platforms == [] and " ".join(texts[X2]).split() == EDITED.split()


@pytest.mark.parametrize("kw", ({"own_versions": [X1]}, {}))
async def test_an_own_text_of_the_main_stays_and_is_said(kw):
    own = X_PARTS if kw else ["My own X text."]
    notes, _writer, texts = await _refresh(_state(TH, main=X1, versions={X1: own}, **kw))
    assert texts[X1] == own and "own text" in notes[0]


def test_a_thread_edit_carries_the_mains_split():
    old, new = [TEXT, "Two."], ["Two.", TEXT]
    state = _state(TH, main=X1, versions={X1: [*X_PARTS, "Two."]})
    post = {**state["posts"][0], "post": new[0], "parts": new, "is_thread": True}
    state["posts"] = [post]
    settings, notes = _carry(state, post, old, [2, 1])
    assert settings[X1]["parts_override"] == ["Two.", *X_PARTS] and notes == [""]
