"""Graph engine, manage branch (part 3): archived positions resolved in code, and a
delete into the archive is deleting forever — never the agent's:
the reply names the user's Archive and nothing is deleted.

Split out of ``test_graph_manage_branch.py`` (500-line cap); the shared helpers
(``_state``, ``_post``, ``_plan``, ``_apply``, ``_offered``) live there."""

import pytest

from app.agents.graph.pipeline.manage import manage_context_node
from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from app.agents.shared.constants import ARCHIVE_OFFER_KEY
from app.agents.tools.post_undo import LAST_CHANGE_KEY

from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.test_graph_manage_branch import (  # noqa: F401  (shared helpers)
    _apply,
    _offered,
    _plan,
    _post,
    _state,
)
from tests.test_graph_manage_branch_drafts_history import _archived, _four_archived

pytestmark = pytest.mark.usefixtures("fake_redis")


def _text(event) -> str:
    """The reply text a finalize event carries."""
    return "".join(part.text or "" for part in event.message.parts)


class TestArchivedPositionInCode:
    async def test_show_and_delete_the_second_lists_and_deletes_nothing(self):
        """#1: the planner answered "already removed" beside a listing that showed post 2;
        code resolves the position, and a delete there is the user's own act in their Archive."""
        state = _state(archived=[_archived(f"a{i}", f"2026-01-0{i}T00:00:00") for i in range(1, 4)],
                       _turn_message="покажи архівовані пости і видали другий")
        summary = await _apply(state, ManagePlan(
            operations=[ManageOperation(action="show_history"),
                        ManageOperation(action="archive", position=2, list="archived")],
            error="The second archived post has already been removed or does not exist.",
        ))
        assert summary["done"] == 0 and summary["delete_forever"] is True
        assert "archived_not_found" not in summary and summary["failures"] == []
        assert len(state["archived_posts"]) == 3
        assert [p["id"] for p in summary["history"]] == ["a3", "a2", "a1"]
        reply = _text(await manage_finalize_node(FakeCtx(state), summary))
        assert reply.startswith("Archived posts:") and reply.endswith(
            "Only you can delete posts permanently — by hand in [your Archive](/calendar?view=list&status=archived).")

    async def test_code_overrides_a_wrong_planner_target(self):
        state = _state(posts=[_post("p1")], archived=_four_archived(),
                       _turn_message="видали третій", _prev_reply_about_archive=True)
        summary = await _apply(state, _plan(
            ManageOperation(action="archive", post_id="p1", position=3, list="archived")))
        assert summary["delete_forever"] is True and ARCHIVE_OFFER_KEY not in state
        assert [p["id"] for p in state["posts"]] == ["p1"] and len(state["archived_posts"]) == 4

    async def test_past_the_archive_is_the_count_with_the_listing(self):
        state = _state(archived=_four_archived(), _turn_message="show archived posts and delete the fifth")
        summary = await _apply(state, _plan(
            ManageOperation(action="show_history"),
            ManageOperation(action="archive", post_id="a1", position=5, list="archived")))
        assert summary["archived_not_found"] == {"total": 4, "listed": 4}
        assert len(summary["history"]) == 4 and len(state["archived_posts"]) == 4

    async def test_a_delete_after_the_listing_naming_no_number_is_delete_forever(self):
        state = _state(posts=[_post("p1")], archived=_four_archived(), _prev_reply_about_archive=True,
                       _turn_message="delete it")
        summary = await _apply(state, _plan(ManageOperation(action="archive")))
        assert summary["delete_forever"] is True and ARCHIVE_OFFER_KEY not in state

    async def test_a_board_position_is_the_board_post_offered(self):
        state = _state(posts=[_post("p1"), _post("p2")], archived=_four_archived(),
                       _turn_message="delete the second")
        summary = await _apply(state, _plan(ManageOperation(action="archive", position=2, list="board")))
        assert summary["archive_offered"] == 1 and _offered(state) == ["p2"]
        assert [p["id"] for p in state["posts"]] == ["p1", "p2"] and len(state["archived_posts"]) == 4


async def test_an_undo_offers_what_the_last_change_added_and_archives_nothing():
    """A typed "undo" archived the posts the last turn added (and cancelled their publishes)
    with no offer. Every archive is an offer: the undo hands them to it."""
    state = _state(posts=[_post("a"), _post("t")], _turn_message="undo",
                   **{LAST_CHANGE_KEY: {"added": ["t"], "edited": [], "removed": []}})
    summary = await _apply(state, _plan(ManageOperation(action="restore_last")))
    assert summary["archive_offered"] == 1 and _offered(state) == ["t"]
    assert [p["id"] for p in state["posts"]] == ["a", "t"] and state["archived_posts"] == []
    reply = _text(await manage_finalize_node(FakeCtx(state), summary))
    assert reply.startswith("This post will go to your Archive:") and "Nothing is archived yet" in reply


async def test_an_undo_that_reverts_and_offers_shows_the_offer_once():
    """An undo that put a post's old text back and offered the added post said
    the offer twice (two slots), and the reply's translation refused the repeated slot."""
    state = _state(posts=[_post("a"), _post("t")], _turn_message="undo",
                   archived_posts=[{"id": "v1", "post": "old text", "original_post_id": "a", "archived_at": "2"}],
                   **{LAST_CHANGE_KEY: {"added": ["t"], "edited": [{"post_id": "a", "version_id": "v1"}],
                                        "removed": []}})
    summary = await _apply(state, _plan(ManageOperation(action="restore_last")))
    reply = _text(await manage_finalize_node(FakeCtx(state), summary))
    assert reply.startswith("Undone: post 1 is back to its previous version.")
    assert reply.count("This post will go to your Archive:") == 1 and "[[" not in reply


def test_planner_is_told_numbers_not_ids():
    from app.agents.graph.pipeline.manage import _MANAGE_PLANNER_INSTRUCTION as prompt
    state = _state(posts=[_post("p1"), _post("p2")])
    payload = manage_context_node(FakeCtx(state), None).output
    assert "index/id" not in payload and "by its number in the list" in payload
    assert "never by an id" in prompt


@pytest.mark.parametrize("language", ["Ukrainian", "English"])
async def test_a_ukrainian_offer_says_its_fixed_words_in_ukrainian_and_the_post_verbatim(monkeypatch, language):
    """The offer, carried verbatim into the reply, stayed English in a Ukrainian reply. Its fixed
    words follow the reply's language; the post's own words and the card's button label stay as they are."""
    from app.agents.graph import manage_finalize
    from app.agents.shared.constants import NO_REWRITE_KEY

    async def fill(state, text, verbatim=None, model_written=False):  # no translation call: slots filled as is
        for slot, value in (verbatim or {}).items():
            text = text.replace(slot, value)
        return text

    monkeypatch.setattr(manage_finalize, "localize_reply", fill)
    state = _state(posts=[_post("a", "Ранкова кава з видом на море"), _post("t", "Tea at noon")],
                   _turn_message="видали другий пост", _reply_language=language, **{NO_REWRITE_KEY: True})
    summary = await _apply(state, _plan(ManageOperation(action="archive", position=2, list="board")))
    assert summary["archive_offered"] == 1
    reply = _text(await manage_finalize_node(FakeCtx(state), summary))
    assert "- Tea at noon" in reply and "Archive post" in reply
    if language == "Ukrainian":
        assert reply.startswith("Цей пост перейде у ваш Архів:") and "Ще нічого не архівовано" in reply
        assert "Nothing is archived yet" not in reply
    else:
        assert reply.startswith("This post will go to your Archive:") and "Nothing is archived yet" in reply
    forever = manage_finalize.forever_line(uk=True)
    assert forever.startswith("Видалити пости назавжди") and "](/" in forever
