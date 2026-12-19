"""Graph engine, manage branch (part 2): save_to_drafts, the archive listing, plan
errors and an archived post that is not found.

Split out of ``test_graph_manage_branch.py`` (500-line cap); the shared helpers
(``_state``, ``_post``, ``_plan``, ``_apply``) live there."""

import uuid
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline.manage import (
    manage_apply_node,
    manage_context_node,
)
from app.agents.graph.manage_finalize import manage_finalize_node
from app.agents.graph.pipeline.manage_schemas import ManageOperation, ManagePlan
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan

from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.usefixtures("fake_redis")
from tests.test_graph_manage_branch import (  # noqa: F401  (shared helpers)
    _apply,
    _offered,
    _plan,
    _post,
    _state,
)


# ---------------------------------------------------------------------------
# manage_apply_node — save_to_drafts (the one DB write in this domain)
# ---------------------------------------------------------------------------


class _FakeSession:
    def get(self, _model, user_id):
        return SimpleNamespace(id=user_id)

    def close(self):
        pass


@pytest.fixture()
def draft_writes(monkeypatch):
    """Capture the session posts save_to_drafts_core hands to the one save path.

    ``save_to_drafts_core`` imports ``SessionLocal`` from ``app.database`` and
    calls ``studio_drafts.save_session_post`` at call time, so patching both
    module attributes keeps this file a pure unit test with no database. What
    the save path writes is ``test_studio_drafts.py``'s.
    """
    added: list = []
    opened: list = []

    def factory():
        opened.append(True)
        return _FakeSession()

    def save(_db, user, state, session_post, **_kw):
        added.append(SimpleNamespace(user_id=user.id, **session_post))
        return SimpleNamespace(post=SimpleNamespace(id=uuid.uuid4()))

    monkeypatch.setattr("app.database.SessionLocal", factory)
    monkeypatch.setattr("app.services.studio_drafts.save_session_post", save)
    return {"added": added, "opened": opened}


class TestSaveToDrafts:
    async def test_saves_a_session_post_by_id(self, draft_writes):
        user_id = str(uuid.uuid4())
        state = _state(
            posts=[_post("p1", "hello world", topic_tag="growth")],
            _user_id=user_id,
        )
        summary = await _apply(
            state, _plan(ManageOperation(action="save_to_drafts", post_id="p1"))
        )

        assert summary["done"] == 1
        assert summary["failed"] == 0
        assert summary["kind"] == "save_to_drafts"
        (row,) = draft_writes["added"]
        assert row.post == "hello world"
        assert str(row.user_id) == user_id
        assert row.topic_tag == "growth"
        # A saved draft must NOT disappear from the chat session.
        assert [p["id"] for p in state["posts"]] == ["p1"]

    async def test_saves_verbatim_content_without_a_post_id(self, draft_writes):
        state = _state(_user_id=str(uuid.uuid4()))
        summary = await _apply(
            state,
            _plan(ManageOperation(action="save_to_drafts", content="pasted text")),
        )

        assert summary["done"] == 1
        (row,) = draft_writes["added"]
        assert row.post == "pasted text"

    async def test_neither_post_id_nor_content_is_no_post_to_save(self, draft_writes):
        """On an empty board: "no post to save yet" from code, never the core's arg error."""
        state = _state(_user_id=str(uuid.uuid4()))
        summary = await _apply(state, _plan(ManageOperation(action="save_to_drafts")))

        assert summary == {"done": 0, "failed": 1,
                           "board_not_found": {"total": 0, "action": "save_to_drafts"}}
        assert draft_writes["opened"] == []

    async def test_a_post_id_that_is_not_in_the_session_is_refused(self, draft_writes):
        """The planner is told never to guess an id, but it does. Resolving a
        hallucinated id must fail loudly *before* the session is opened — the
        alternative (falling through with content=None) would write an empty
        draft row under the user's account."""
        state = _state(posts=[_post("p1")], _user_id=str(uuid.uuid4()))
        summary = await _apply(
            state, _plan(ManageOperation(action="save_to_drafts", post_id="ghost"))
        )

        assert summary["done"] == 0
        assert summary["failed"] == 1
        assert summary["failures"] == ["That post isn't in this chat anymore."]  # no raw id
        assert draft_writes["opened"] == []

    async def test_a_whitespace_only_post_is_not_written(self, draft_writes):
        """The refusal itself belongs to the tools domain (`test_post_core_state`);
        what is pinned HERE is that the manage branch propagates it — a core
        result whose `success` is False must never be counted into `done`."""
        state = _state(posts=[_post("p1", "   \n  ")], _user_id=str(uuid.uuid4()))
        summary = await _apply(
            state, _plan(ManageOperation(action="save_to_drafts", post_id="p1"))
        )

        assert summary["done"] == 0
        assert summary["failures"] == ["Cannot save empty content to drafts."]
        assert draft_writes["opened"] == []

    async def test_missing_user_id_refuses_before_any_db_work(self, draft_writes):
        """`_user_id` is the ONLY tenancy check on this write. If it is absent
        the row must not be written at all — never guessed from elsewhere."""
        state = _state(posts=[_post("p1", "hello")])
        summary = await _apply(
            state, _plan(ManageOperation(action="save_to_drafts", post_id="p1"))
        )

        assert summary["done"] == 0
        assert summary["failed"] == 1
        assert summary["failures"] == ["Unable to determine user."]
        assert draft_writes["opened"] == []
        assert draft_writes["added"] == []


# ---------------------------------------------------------------------------
# manage_apply_node — show_history
# ---------------------------------------------------------------------------


def _archived(pid: str, when: str | None) -> dict:
    return {"id": pid, "post": f"body {pid}", "archived_at": when}


class TestShowHistory:
    async def test_show_history_rides_along_with_the_other_ops(self):
        """A mixed plan must do BOTH. show_history used to short-circuit before
        the apply loop, so "show my archived posts and delete the second one"
        listed and silently never deleted. The archive is an offer."""
        state = _state(posts=[_post("p1")], archived=[_archived("a1", "2026-01-01")])
        summary = await _apply(
            state,
            _plan(
                ManageOperation(action="archive", post_id="p1"),
                ManageOperation(action="show_history"),
            ),
        )

        assert "history" in summary
        assert summary["archive_offered"] == 1 and summary["failed"] == 0
        assert _offered(state) == ["p1"] and [p["id"] for p in state["posts"]] == ["p1"]
        reply = "".join(p.text or "" for p in (await manage_finalize_node(FakeCtx(state), summary)).message.parts)
        assert "Archived posts:" in reply and "This post will go to your Archive" in reply

    async def test_history_is_capped_at_ten_newest_first(self):
        archived = [_archived(f"a{i:02d}", f"2026-01-{i:02d}T00:00:00") for i in range(1, 16)]
        state = _state(archived=archived)
        summary = await _apply(state, _plan(ManageOperation(action="show_history")))

        ids = [p["id"] for p in summary["history"]]
        assert len(ids) == 10
        assert ids[0] == "a15"
        assert ids == sorted(ids, reverse=True)

    async def test_the_second_listed_post_is_numbered_as_listed(self):
        """The planner numbers archived posts from the listing's own order, so
        the id it resolves for "#2" is the one the user saw second; deleting it
        is the user's own act in their Archive."""
        state = _state(archived=[
            _archived("a1", "2026-01-01T00:00:00"),
            _archived("a3", "2026-01-03T00:00:00"),
            _archived("a2", "2026-01-02T00:00:00"),
        ])
        listed = (await _apply(state, _plan(ManageOperation(action="show_history"))))["history"]
        second = listed[1]["id"]
        payload = manage_context_node(FakeCtx(state), None).output
        assert f"[2] id={second}:" in payload

        summary = await _apply(
            state, _plan(ManageOperation(action="delete_forever", position=2, list="archived"))
        )
        assert summary["done"] == 0 and summary["delete_forever"] is True
        assert len(state["archived_posts"]) == 3

    async def test_empty_history(self):
        summary = await _apply(_state(), _plan(ManageOperation(action="show_history")))
        assert summary["history"] == []

    async def test_history_survives_a_null_archived_at(self):
        """Two entries with mixed None/str — with a single archived post sorted()
        performs no comparison and the defect stays invisible."""
        state = _state(
            archived=[_archived("a1", None), _archived("a2", "2026-01-02T00:00:00")]
        )
        summary = await _apply(state, _plan(ManageOperation(action="show_history")))
        assert len(summary["history"]) == 2


# ---------------------------------------------------------------------------
# Nullish error normalization
# ---------------------------------------------------------------------------


class TestPlanErrorNormalization:
    """gemini-flash fills optional string fields with the literal token "null".
    `if plan.error:` gates the whole branch, so an unnormalized token aborts a
    perfectly good plan and shows the user the word "null"."""

    @pytest.mark.parametrize("model_cls", [ManagePlan, ThreadEditPlan])
    @pytest.mark.parametrize(
        "raw", ["", "null", "None", " NIL ", "n/a", "NA", "undefined", None]
    )
    def test_nullish_tokens_become_empty(self, model_cls, raw):
        assert model_cls(error=raw).error == ""

    @pytest.mark.parametrize("model_cls", [ManagePlan, ThreadEditPlan])
    @pytest.mark.parametrize(
        "raw", ["No such post.", "null pointer in your request", "  spaced  "]
    )
    def test_real_messages_are_preserved(self, model_cls, raw):
        assert model_cls(error=raw).error == raw

    def test_default_error_is_empty(self):
        assert ManagePlan().error == ""
        assert ThreadEditPlan().error == ""


# ---------------------------------------------------------------------------
# round 2 — archived ordinals the planner could not resolve
# ---------------------------------------------------------------------------


def _four_archived():
    return [_archived(f"a{i}", f"2026-01-0{i}T00:00:00") for i in range(1, 5)]


class TestArchivedNotFound:
    async def test_planner_error_after_the_listing_becomes_the_count(self):
        """'delete the fifth' with four archived posts: the user gets the count
        and the range, built in code — not the planner's 'does not exist'."""
        state = _state(posts=[_post("p1")], archived=_four_archived(),
                       _turn_message="видали п'ятий", _prev_reply_about_archive=True)
        summary = await _apply(state, ManagePlan(error="Посилання на допис не існує.",
                                                 error_code="out_of_range"))
        assert summary["archived_not_found"] == {"total": 4, "listed": 4}
        assert summary["done"] == 0
        assert len(state["archived_posts"]) == 4 and len(state["posts"]) == 1

    async def test_an_active_position_beyond_the_board_gets_the_board_count(self):
        """No planner sentence for a board position that isn't there (#2)."""
        state = _state(posts=[_post("p1")], archived=_four_archived(),
                       _turn_message="delete the fifth post")
        summary = await _apply(state, ManagePlan(
            operations=[ManageOperation(action="archive", position=5, list="board")],
            error="The referenced post does not exist."))
        assert summary == {"done": 0, "failed": 1, "board_not_found": {"total": 1}}
        assert len(state["posts"]) == 1 and len(state["archived_posts"]) == 4

    async def test_a_position_beyond_the_board_is_not_run(self):
        state = _state(posts=[_post("p1"), _post("p2")], _turn_message="delete the fifth")
        summary = await _apply(state, _plan(ManageOperation(action="archive", position=5)))
        assert summary["board_not_found"] == {"total": 2}
        assert [p["id"] for p in state["posts"]] == ["p1", "p2"]

    async def test_a_not_found_planner_error_gets_the_count(self):
        state = _state(posts=[_post("p1")], _turn_message="delete the second and third")
        summary = await _apply(state, ManagePlan(error="Those posts do not exist.",
                                                 error_code="post_not_found"))
        # No position on the plan: a reference that matched nothing, "couldn't find it".
        assert summary["board_not_found"] == {"total": 1, "missing": True}

    async def test_a_non_ordinal_planner_error_still_passes_through(self):
        state = _state(posts=[_post("p1"), _post("p2")], _turn_message="archive it")
        summary = await _apply(state, ManagePlan(error="Which post? Tell me its number."))
        assert summary == {"done": 0, "failed": 0, "error": "Which post? Tell me its number."}

    async def test_mixed_turn_lists_and_says_which_numbers_exist(self):
        state = _state(archived=_four_archived(),
                       _turn_message="show archived posts and delete the fifth one")
        summary = await _apply(state, ManagePlan(
            operations=[ManageOperation(action="show_history"),
                        ManageOperation(action="delete_forever", position=5, list="archived")],
            error="There is no fifth archived post.",
        ))
        assert len(summary["history"]) == 4
        assert summary["archived_not_found"]["total"] == 4
        assert len(state["archived_posts"]) == 4

    async def test_a_delete_forever_of_any_id_deletes_nothing(self):
        state = _state(posts=[_post("p1")], archived=[_post("a1")])
        summary = await _apply(
            state, _plan(ManageOperation(action="delete_forever", post_id="nope"))
        )
        assert summary["delete_forever"] is True and len(state["archived_posts"]) == 1

    async def test_error_beside_ops_no_longer_drops_the_ops(self):
        state = _state(posts=[_post("p1"), _post("p2")], _turn_message="remove the first and the ninth")
        summary = await _apply(state, ManagePlan(
            operations=[ManageOperation(action="archive", post_id="p1")],
            error="There is no ninth post.",
        ))
        assert summary["archive_offered"] == 1 and summary["failures"] == ["There is no ninth post."]
        assert "archived_not_found" not in summary
        assert _offered(state) == ["p1"] and [p["id"] for p in state["posts"]] == ["p1", "p2"]


class TestPlannerSeesTheListingTurn:
    def test_note_after_the_listing(self):
        state = _state(posts=[_post("p1")], archived=[_post("a1")], _prev_reply_about_archive=True)
        payload = manage_context_node(FakeCtx(state), None).output
        assert "PREVIOUS ASSISTANT REPLY WAS ABOUT THE ARCHIVED POSTS" in payload

    def test_no_note_otherwise(self):
        state = _state(posts=[_post("p1")], archived=[_post("a1")])
        payload = manage_context_node(FakeCtx(state), None).output
        assert "PREVIOUS ASSISTANT REPLY" not in payload

    def test_prompt_lets_the_listing_combine(self):
        from app.agents.graph.pipeline.manage import _MANAGE_PLANNER_INSTRUCTION as prompt
        assert "Emit this ONE operation only" not in prompt
        assert "MAY be combined" in prompt
        assert "ONLY THE CURRENT MESSAGE" in prompt
