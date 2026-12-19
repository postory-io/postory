"""A one-piece edit of the shared text keeps an adapted version's parts and every word it does not touch:
the change is made in the version by code where its words stand once, else by the writer, which gets that version."""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.version_piece import changes, piece_versions, spliced
from app.agents.graph.pipeline.versions import version_count
from app.services.sessions.accounts import NETWORK_VERSIONS_KEY
from tests.unit.agents.test_keep_edit import (  # noqa: F401  (_models: autouse)
    CONTEXTS, TH, X1, X2, FakeCtx, _models, _state, refresh_edited_versions)

POST = ("We moved our billing to a nightly job last spring. It cut the invoice errors by half, and the support team "
        "stopped answering the same question every Monday. The team sleeps better now.")
EDITED = POST.replace("nightly", "hourly")
X_VERSION = ["Last spring our billing became a nightly job.", "Invoice errors: cut by half. Support sleeps better."]
X_EDITED = ["Last spring our billing became a hourly job.", X_VERSION[1]]


class Writer:
    """Each call's brief; ``answers`` in turn, the last one again."""

    def __init__(self, *answers):
        self.answers, self.briefs = list(answers), []

    async def __call__(self, brief, run_id, target):
        self.briefs.append(brief)
        answer = self.answers[min(len(self.briefs), len(self.answers)) - 1] if self.answers else None
        return WriterOutput(text=answer[0], parts=answer if len(answer) > 1 else None) if answer else None


async def _refresh(state, writer):
    async def no_style(*a):
        return ""

    ctx = FakeCtx(state, responses=[])
    notes = await refresh_edited_versions(ctx, write=writer, style=no_style)
    settings = ctx.state["_pending_update:p1"]["per_connection_settings"]
    return notes, {i: e.get("parts_override") for i, e in settings.items()}


# --- the splice ---------------------------------------------------------------------------------------------
def test_a_word_found_once_is_replaced_in_its_part_and_nothing_else_moves():
    assert spliced(POST, EDITED, X_VERSION) == X_EDITED
    # Its line breaks, marks and spaces are the version's own; one word needs a neighbour it has in the post.
    assert spliced(POST, EDITED, ["🚀  a nightly\n\njob — new."]) == ["🚀  a hourly\n\njob — new."]
    assert spliced(POST, EDITED, ["🚀  Our nightly run — new."]) is None


@pytest.mark.parametrize("version", (
    ["A nightly job.", "That nightly job again."],  # twice
    ["Billing runs by night."],  # not there
    ["The nightlyjob job."],  # never inside a word
))
def test_a_word_found_twice_or_not_at_all_is_not_placed(version):
    assert spliced(POST, EDITED, version) is None


def test_several_changes_an_insert_a_delete_and_the_edges():
    two = POST.replace("nightly", "hourly").replace("by half", "by a third")
    assert spliced(POST, two, X_VERSION) == [X_EDITED[0], "Invoice errors: cut by a third. Support sleeps better."]
    assert spliced("Ship a job today, team.", "Ship a small job today, team.", ["We ship a job daily."]) == [
        "We ship a small job daily."]
    assert spliced("Ship a small job today.", "Ship a job today.", ["a small job"]) == ["a job"]
    assert spliced("One. Two.", "One. Two. Three.", ["One. Two."]) is None  # past the post's edge: the writer's
    assert spliced("a b and a c", "a x and a x", ["a b, a c"]) == ["a x, a x"]
    assert spliced("it is it", "that is it", ["it is"]) is None  # the post holds the word twice
    assert changes(POST, POST) is None and changes(POST, "Altogether other words here.") is not None


# --- the versions after a keep edit --------------------------------------------------------------------------
async def test_found_once_no_writer_runs_and_nothing_is_charged():
    state, writer = _state(X1, text=POST, edited=EDITED, versions={X1: X_VERSION}), Writer()
    notes, texts = await _refresh(state, writer)
    assert texts[X1] == X_EDITED and writer.briefs == [] and notes == [] and NETWORK_VERSIONS_KEY not in state


LOST = [X_VERSION[0].replace("a nightly job", "a job that runs each night"), X_VERSION[1]]


async def test_not_found_the_writer_changes_the_version_itself_and_its_parts_stay():
    changed = [LOST[0].replace("each night", "each hour"), LOST[1]]
    state, writer = _state(X1, text=POST, edited=EDITED, versions={X1: LOST}), Writer(changed)
    notes, texts = await _refresh(state, writer)
    [brief] = writer.briefs
    assert f"[Part 1] {LOST[0]}" in brief and f"[Part 2] {LOST[1]}" in brief and POST in brief and EDITED in brief
    assert "exactly 2" in brief and texts[X1] == changed and notes == [] and state[NETWORK_VERSIONS_KEY] == 1


async def test_another_part_count_is_refused_and_the_stored_version_ships_said():
    state, writer = _state(X1, text=POST, edited=EDITED, versions={X1: LOST}), Writer([" ".join(LOST)])
    notes, texts = await _refresh(state, writer)
    assert texts[X1] == LOST and len(writer.briefs) == 2 and "Return exactly 2 part(s)" in writer.briefs[1]
    assert notes == ["The X version stays as it was: I didn't make this change in it."]
    assert NETWORK_VERSIONS_KEY not in state


async def test_a_reworded_version_is_refused_too_and_an_unchanged_one_is_free():
    reworded = ["Hourly billing landed in spring, finally, and everyone in finance noticed.", "Fewer mistakes, calmer folks."]
    state, writer = _state(X1, text=POST, edited=EDITED, versions={X1: LOST}), Writer(reworded, LOST)
    notes, texts = await _refresh(state, writer)
    assert texts[X1] == LOST and len(notes) == 1 and NETWORK_VERSIONS_KEY not in state


async def test_past_the_networks_limit_it_is_adapted_again_from_the_post():
    long = ["a nightly job " + "word " * 52]  # 274: the change takes it past 280
    edited = POST.replace("nightly", "well planned hourly")
    state, writer = _state(X1, text=POST, edited=edited, versions={X1: long}), Writer(["New X take."])
    _notes, texts = await _refresh(state, writer)
    assert texts[X1] == ["New X take."] and "Adapt this single post" in writer.briefs[0]
    assert long[0] not in writer.briefs[0] and state[NETWORK_VERSIONS_KEY] == 1


async def test_a_marked_version_stays_and_a_whole_rewrite_still_adapts_from_the_post():
    state, writer = _state(X1, text=POST, edited=EDITED, versions={X1: X_VERSION}, own_versions=[X1]), Writer()
    _notes, texts = await _refresh(state, writer)
    assert texts[X1] == X_VERSION and writer.briefs == []
    state, writer = _state(X1, text=POST, edited=EDITED, versions={X1: X_VERSION}, keep=False), Writer(["New X take."])
    _notes, texts = await _refresh(state, writer)
    assert texts[X1] == ["New X take."] and "Adapt this single post" in writer.briefs[0]


async def test_two_accounts_of_one_network_each_their_own_version():
    other = ["Another take.", "With each night in it."]
    state = _state(X1, X2, text=POST, edited=EDITED, versions={X1: X_VERSION, X2: other})
    writer = Writer([other[0], "With each hour in it."])
    _notes, texts = await _refresh(state, writer)
    assert texts == {X1: X_EDITED, X2: [other[0], "With each hour in it."]} and len(writer.briefs) == 1


def test_what_is_reserved_is_what_the_writer_may_write():
    accounts = [("li-1", "linkedin", {}), *((i, CONTEXTS[i]["platform"], CONTEXTS[i]) for i in (X1, X2, TH))]
    before = {"post": POST, "per_connection_settings": {
        X1: {"parts_override": X_VERSION}, X2: {"parts_override": LOST}}}
    edited = {**before, "post": EDITED}
    made, stored = piece_versions(before, edited, accounts, [TH])
    assert made == {X1: X_EDITED} and stored == {X2: LOST}
    assert version_count(edited, accounts, made, {TH: "shared"}, stored, rewrite_ids=[X1, X2]) == 1
    # A post format's limit: one past it once changed is adapted again.
    assert piece_versions(before, edited, accounts, [TH], 44)[0] == {}
