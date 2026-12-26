"""`post_core_manage`: the only DB write any agent tool performs
(the agent never deletes an archived post forever).

Split out of `test_post_core_state.py` for the 500-line cap, mirroring the production
split. `save_to_drafts_core` is the single place where an LLM-chosen `post_id` turns into
a `posts` row, and its four early returns are the only thing standing between a
hallucinated argument and an ownerless/empty draft — so every guard test asserts that no
session was ever *opened*, not merely that an error came back. The guard tests swap
`SessionLocal`; the write tests run on the real DB (the `db` fixture re-points
`SessionLocal` at the test transaction) through `services.studio_drafts.save_session_post`,
whose own tests are `test_studio_drafts.py`.
"""

from types import SimpleNamespace

import pytest

from app.agents.tools.post_core_manage import save_to_drafts_core
from app.models.post import Post
from tests.factories import make_linkedin_connection, make_x_connection

USER_ID = "33333333-3333-4333-8333-333333333333"


def _drafts(db, user) -> list:
    db.expire_all()
    return db.query(Post).filter(Post.user_id == user.id, Post.status == "draft").all()


def st(**kw) -> dict:
    """Canonical session state. `_session_id=None` skips the Redis in-progress store."""
    return {"_session_id": None, "posts": [], "archived_posts": [], "selected_post_id": None, **kw}


class _FakeSession:
    def __init__(self):
        self.closed = False

    def get(self, _model, user_id):
        return SimpleNamespace(id=user_id)

    def close(self):
        self.closed = True


@pytest.fixture()
def fake_db(monkeypatch):
    """`save_to_drafts_core` imports `SessionLocal` inside the function body, so the
    module attribute is the seam. `opened` is what proves a guard returned *before* any
    session existed — an error string alone would not."""
    import app.database as db_mod

    holder = SimpleNamespace(session=None, opened=0)

    def factory(*_a, **_kw):
        holder.opened += 1
        holder.session = _FakeSession()
        return holder.session

    monkeypatch.setattr(db_mod, "SessionLocal", factory)
    return holder


class TestSaveToDrafts:
    async def test_neither_post_id_nor_content_is_rejected(self, fake_db):
        """Both args are optional in the tool signature the LLM fills in."""
        assert (await save_to_drafts_core(st()))["error"] == "Provide either post_id or content."
        assert fake_db.opened == 0

    async def test_missing_user_id_never_opens_a_session(self, fake_db):
        """`Post.user_id` is NOT NULL, so without the guard the insert fails at
        commit — after a connection was taken from the pool — and the user is told
        "Failed to save to drafts: null value in column ..." instead of the real reason."""
        result = await save_to_drafts_core(st(), content="hello")
        assert result == {"success": False, "error": "Unable to determine user."}
        assert fake_db.opened == 0

    async def test_unknown_post_id_writes_nothing(self, fake_db):
        """The model hallucinates ids — that must not create an empty draft."""
        result = await save_to_drafts_core(st(_user_id=USER_ID), post_id="ghost")
        assert result == {"success": False, "error": "That post isn't in this chat anymore."}
        assert fake_db.opened == 0

    async def test_whitespace_only_content_is_rejected(self, fake_db):
        """`Post.content` is NOT NULL but "   " would satisfy it."""
        result = await save_to_drafts_core(st(_user_id=USER_ID), content="   ")
        assert result["error"] == "Cannot save empty content to drafts."
        assert fake_db.opened == 0

    async def test_versioned_model_slug_is_normalised_on_the_draft(self, db, user):
        """Drafts outlive model versions; the FE looks up the family slug."""
        state = st(_user_id=str(user.id), posts=[{"id": "p1", "post": "text", "model": "grok-4-5"}])
        assert (await save_to_drafts_core(state, post_id="p1"))["success"] is True
        assert _drafts(db, user)[0].model == "grok"

    async def test_per_post_connection_wins_over_the_session_connection(self, db, user):
        """A multi-account session writes each post to its own account."""
        sc_a, sc_b = make_x_connection(db, user), make_x_connection(db, user)
        state = st(_user_id=str(user.id), social_connection_id=str(sc_b.id),
                   posts=[{"id": "p1", "post": "text", "social_connection_id": str(sc_a.id)}])
        result = await save_to_drafts_core(state, post_id="p1")
        # The accounts the draft is on, read from it: the post's own, not the chat's.
        assert result == {"success": True, "message": "Saved to drafts!", "connection_ids": [str(sc_a.id)]}
        assert _drafts(db, user)[0].social_connection_id == sc_a.id

    async def test_unparseable_connection_id_saves_an_unassigned_draft(self, db, user):
        """Losing the connection is acceptable; losing the draft is not."""
        result = await save_to_drafts_core(
            st(_user_id=str(user.id), social_connection_id="nope"), content="text")
        assert result["success"] is True
        assert _drafts(db, user)[0].social_connection_id is None

    async def test_save_failure_returns_an_error_and_still_closes_the_session(self, monkeypatch, fake_db):
        """A leaked session exhausts the pool; a raised exception becomes a 500."""
        import app.services.studio_drafts as studio_drafts

        def boom(*_a, **_kw):
            raise RuntimeError("boom")

        monkeypatch.setattr(studio_drafts, "save_session_post", boom)
        result = await save_to_drafts_core(st(_user_id=USER_ID), content="text")
        assert result["success"] is False
        assert result["error"] == "I couldn't save that post to drafts — try again."
        assert fake_db.session.closed is True

    async def test_a_create_post_refusal_is_said_without_the_status_code(self, db, user):
        """create_post refuses a thread on an account that cannot thread (400). The
        tool says why, as text the user reads — never "400: …"."""
        linkedin = make_linkedin_connection(db, user)
        state = st(_user_id=str(user.id), posts=[
            {"id": "p1", "post": "a", "parts": ["a", "b"], "social_connection_id": str(linkedin.id)},
        ])
        result = await save_to_drafts_core(state, post_id="p1")
        assert result["success"] is False
        # The network's own words (threads_util.multipart_refusal).
        assert result["error"] == "I couldn't save that post to drafts: LinkedIn does not support multipart posts"
        assert _drafts(db, user) == []

    async def test_ghost_and_topic_tag_are_carried_onto_the_draft(self, db, user):
        """Both drive publish-time behaviour; dropping them changes the post."""
        state = st(_user_id=str(user.id),
                   posts=[{"id": "p1", "post": "text", "is_ghost": True, "topic_tag": "launch"}])
        await save_to_drafts_core(state, post_id="p1")
        draft = _drafts(db, user)[0]
        assert draft.is_ghost is True and draft.topic_tag == "launch"
        assert draft.status == "draft" and draft.user_id == user.id
        assert draft.created_via == "chat"

    async def test_a_thread_is_saved_with_its_parts(self, db, user):
        """The tool used to save part 1 alone; the one save path keeps the thread."""
        state = st(_user_id=str(user.id), posts=[
            {"id": "p1", "post": "one", "parts": ["one", "two"], "is_thread": True},
        ])
        assert (await save_to_drafts_core(state, post_id="p1"))["success"] is True
        draft = _drafts(db, user)[0]
        assert draft.is_thread is True and [s.content for s in draft.segments] == ["two"]

    async def test_content_argument_is_ignored_when_a_post_id_resolves(self, db, user):
        """The LLM routinely sends both. The session post must win, or "save that one to
        drafts" saves whatever text the model happened to echo back instead of the post
        the user is looking at."""
        state = st(_user_id=str(user.id), posts=[{"id": "p1", "post": "the real post"}])
        await save_to_drafts_core(state, post_id="p1", content="model paraphrase")
        assert _drafts(db, user)[0].content == "the real post"


class TestSaveToDraftsOnce:
    async def test_saving_a_board_post_twice_keeps_one_draft_and_records_it(self, db, user):
        """A bare "save to drafts" records the draft on the board post, and a second
        save (after an edit too) updates that draft — never a duplicate a later Queue or
        chat edit would not know."""
        state = st(_user_id=str(user.id), posts=[
            {"id": "p1", "post": "first text", "updated_at": "2026-11-15T08:00:00+00:00"},
        ])
        assert (await save_to_drafts_core(state, post_id="p1"))["success"] is True
        [draft] = _drafts(db, user)
        board = state["posts"][0]
        assert board["saved_draft_id"] == str(draft.id)
        assert board["saved_revision"] == board["updated_at"]

        assert (await save_to_drafts_core(state, post_id="p1"))["success"] is True
        state["posts"] = [{**state["posts"][0], "post": "edited text", "updated_at": "2026-11-15T09:00:00+00:00"}]
        assert (await save_to_drafts_core(state, post_id="p1"))["success"] is True
        [again] = _drafts(db, user)
        assert again.id == draft.id and again.content == "edited text"
        assert state["posts"][0]["saved_revision"] == "2026-11-15T09:00:00+00:00"

    async def test_a_saved_draft_deleted_since_is_said_not_copied(self, db, user):
        state = st(_user_id=str(user.id), posts=[
            {"id": "p1", "post": "text", "saved_draft_id": "44444444-4444-4444-8444-444444444444"},
        ])
        result = await save_to_drafts_core(state, post_id="p1")
        assert result == {"success": False, "error": "Its saved draft was deleted, so I left it alone."}
        assert _drafts(db, user) == []
