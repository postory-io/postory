"""Which list a manage turn points into: structured facts only."""

from app.agents.graph.pipeline.archived_refs import (
    PREV_ARCHIVE_REPLY_KEY,
    follows_archive_reply,
    resolve_position,
)


def test_resolve_position():
    assert resolve_position(2, 3) == 1
    assert resolve_position(-1, 3) == 2
    assert resolve_position(4, 3) is None
    assert resolve_position(-1, 0) is None
    assert resolve_position(1, 0) is None


def test_follows_archive_reply():
    assert follows_archive_reply({PREV_ARCHIVE_REPLY_KEY: True})
    assert not follows_archive_reply({})
    assert not follows_archive_reply({PREV_ARCHIVE_REPLY_KEY: False})
