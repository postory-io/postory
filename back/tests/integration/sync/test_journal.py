"""The feed of changes between an account and its copy: nothing is missed, and nobody else's is noted."""

import uuid

from sqlalchemy import text

from app.models.sync import SyncChange
from app.services.sync import journal
from tests.factories import make_post
from tests.support.concurrency import RACE_MARKS, committed_user, second_session

pytestmark = RACE_MARKS


def _linked(user_id):
    with second_session() as s:
        journal.start(s, user_id)


def _read(user_id, cursor=None, **kw):
    with second_session() as s:
        page = journal.read(s, user_id, cursor, **kw)
        s.commit()
        return page


def test_a_user_without_a_link_writes_no_journal():
    with committed_user() as user, second_session() as s:
        make_post(s, user)
        s.commit()
        assert s.query(SyncChange).filter_by(user_id=user.id).count() == 0


def test_linking_notes_what_is_there_then_each_change_once():
    with committed_user() as user, second_session() as s:
        post = make_post(s, user)
        s.commit()
        _linked(user.id)
        first = _read(user.id)
        assert [(c.kind, c.id, c.deleted) for c in first.changes] == [("post", post.id, False)]
        assert _read(user.id, first.cursor).changes == []
        s.execute(text("UPDATE posts SET content = 'new' WHERE id = :i"), {"i": str(post.id)})
        s.commit()
        second = _read(user.id, first.cursor)
        assert [c.id for c in second.changes] == [post.id]
        # What no document says is no change.
        s.execute(text("UPDATE posts SET model = 'm' WHERE id = :i"), {"i": str(post.id)})
        s.commit()
        assert _read(user.id, second.cursor).changes == []


def test_a_change_committed_late_is_not_jumped_over():
    """Two writers: the one that began first commits last. A reader in between must still get it."""
    with committed_user() as user, second_session() as early, second_session() as late:
        _linked(user.id)
        cursor = _read(user.id).cursor
        one = make_post(early, user)
        two = make_post(late, user)
        late.commit()
        between = _read(user.id, cursor)
        early.commit()
        after = _read(user.id, between.cursor)
        seen = [c.id for c in between.changes] + [c.id for c in after.changes]
        assert set(seen) == {one.id, two.id}


def test_a_long_feed_comes_in_pages():
    with committed_user() as user, second_session() as s:
        _linked(user.id)
        posts = [make_post(s, user).id for _ in range(5)]
        s.commit()
        got, cursor, more = [], None, True
        while more:
            page = _read(user.id, cursor, limit=2)
            got += [c.id for c in page.changes]
            cursor, more = page.cursor, page.more
        assert got == posts


def test_the_feed_goes_by_number_not_by_its_spelling():
    """Transaction 10 comes after 9, though "10" sorts before "9" as text."""
    with committed_user() as user, second_session() as s:
        _linked(user.id)
        nine, ten = make_post(s, user).id, make_post(s, user).id
        s.commit()
        for row_id, xid in ((nine, 9), (ten, 10)):
            s.execute(text("UPDATE sync_changes SET xid = CAST(:x AS text)::xid8, seq = 1 WHERE row_id = :r"),
                      {"x": str(xid), "r": str(row_id)})
        s.commit()
        first = _read(user.id, "1.0", limit=1)
        assert [c.id for c in first.changes] == [nine]
        assert [c.id for c in _read(user.id, first.cursor, limit=1).changes] == [ten]


def test_a_deletion_is_told_and_one_that_frees_room_says_so():
    with committed_user() as user, second_session() as s:
        _linked(user.id)
        post, kept = make_post(s, user).id, make_post(s, user).id
        s.commit()
        cursor = _read(user.id).cursor
        s.execute(text("DELETE FROM posts WHERE id = :i"), {"i": str(post)})
        s.commit()
        journal.sweeping(s)
        s.execute(text("DELETE FROM posts WHERE id = :i"), {"i": str(kept)})
        s.commit()
        assert [(c.id, c.deleted, c.swept) for c in _read(user.id, cursor).changes] == [
            (post, True, False), (kept, True, True)]


def test_a_cursor_from_another_life_of_the_database_starts_over():
    with committed_user() as user, second_session() as s:
        post = make_post(s, user)
        s.commit()
        _linked(user.id)
        assert [c.id for c in _read(user.id, f"{10**15}.1").changes] == [post.id]
        assert [c.id for c in _read(user.id, "nonsense").changes] == [post.id]


def test_stopping_forgets():
    with committed_user() as user, second_session() as s:
        post = make_post(s, user)
        s.commit()
        _linked(user.id)
        journal.stop(s, user.id)
        s.commit()
        assert journal.change_of(s, user.id, "post", post.id) is None
        assert journal.change_of(s, user.id, "post", uuid.uuid4()) is None


def test_a_record_being_made_as_the_journal_begins_is_noted():
    """Its trigger ran before the journal was there, and it commits after."""
    import threading

    with committed_user() as user, second_session() as early:
        post = make_post(early, user)
        early.flush()
        threading.Timer(0.5, early.commit).start()
        _linked(user.id)
        assert [c.id for c in _read(user.id).changes] == [post.id]


def test_a_writer_that_never_ends_holds_a_link_only_so_long(monkeypatch):
    monkeypatch.setattr(journal, "WRITERS_WAIT", 0.2)
    with committed_user() as user, second_session() as stuck:
        make_post(stuck, user)
        stuck.flush()
        _linked(user.id)
        stuck.rollback()
