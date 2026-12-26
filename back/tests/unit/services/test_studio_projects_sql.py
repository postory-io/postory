"""The project feed's SQL, read off the statement it builds.

The ADK ``sessions`` table also holds the legacy Account Assistant chats (that
product moved to another product). The feed lists Post Studio chats only, and it never
joins the appeal tables, which are gone, nor the Formatter's projects.

These assert the shape of the statement rather than run it (the feed itself runs on
real ADK tables in ``tests/test_studio_projects.py``).
"""
from app.services.studio_projects import _project_query


def test_the_feed_leaves_out_legacy_assistant_chats():
    sql = _project_query(has_cursor=False)
    assert "COALESCE(s.state->>'surface', 'posts') <> 'assistant'" in sql


def test_the_feed_never_joins_the_appeal_or_formatter_tables():
    for has_cursor in (True, False):
        sql = _project_query(has_cursor=has_cursor)
        assert "appeal_case" not in sql
        assert "formatter_projects" not in sql


def test_an_untitled_chat_comes_with_an_empty_title():
    """It said "Untitled project" in English to every locale: the
    title is empty and each reader labels it in the user's language."""
    sql = _project_query(has_cursor=False)
    assert "COALESCE(s.state->>'session_name', '') AS title" in sql
    assert "Untitled" not in sql


def test_the_poll_picks_its_page_before_it_reads_the_chats_states():
    """The rail polls the list: the inner query takes the page's ids, with the feed's own order, cursor and limit."""
    for has_cursor in (True, False):
        sql = _project_query(has_cursor=has_cursor)
        page = sql[sql.index("s.id IN ("):sql.index("SELECT * FROM projects")]
        assert "ORDER BY updated_at DESC, type ASC, id ASC" in page
        assert "LIMIT :fetch_limit" in page
        assert (":cursor_id" in page) is has_cursor
        assert "session_name" not in page


def test_a_search_reads_every_chat_before_it_cuts_the_page():
    sql = _project_query(has_cursor=False, searching=True)
    assert "s.id IN (" not in sql
    assert sql.count("LIMIT :fetch_limit") == 1
