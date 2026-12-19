"""An admin's read-only chat names its cards' accounts by the owner's connections.

The session's GET, for a non-owner (admin) read only, returns the owner's accounts this chat and its
board name — display fields only, read under the session owner — so the cards never borrow the
admin's own connectors. The owner's read carries none.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.schemas.session import DeliveryTime, SessionPost, SessionPostPlacement
from app.services.sessions.board_media import board_connection_ids, read_board_connections
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.adk_sessions import adk_text_event, fake_adk  # noqa: F401  (fixture import)
from tests.factories.connections import make_bluesky_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.db

TS = 1_700_000_000.0
NOW = datetime.now(timezone.utc)
ID = ["00000000-0000-0000-0000-0000000000%02d" % i for i in range(1, 12)]


def _post(pid, **kw):
    return SessionPost(id=pid, post="x", created_at=NOW, updated_at=NOW, **kw)


def test_ids_are_every_account_the_chat_and_its_board_name():
    detail = SimpleNamespace(
        social_connection_id=ID[0], social_connection_ids=[ID[0], ID[1]], posts_connection_ids=[ID[2]],
        posts=[
            _post("p1", social_connection_id=ID[3], per_connection_settings={ID[4]: {"target": True}},
                  placement=SessionPostPlacement(state="queued", connection_ids=[ID[5]], sent={ID[6]: "published"},
                                                 times=[DeliveryTime(connection_id=ID[7], at=NOW)])),
            _post("p2", social_connection_id="junk"),
        ],
    )
    rows = [SimpleNamespace(scheduled_posts=[SimpleNamespace(social_connection_id=ID[8])])]
    assert [str(i) for i in board_connection_ids(detail, rows)] == ID[:9]


def test_reads_only_the_owners_named_accounts(db):
    owner = make_user(db)
    x = make_x_connection(db, owner, platform_username="owner_x", platform_display_name="Owner X",
                          platform_avatar_url="https://cdn.test/x.png")
    bsky = make_bluesky_connection(db, owner)
    unnamed = make_x_connection(db, owner)  # the owner's account this chat does not name
    stranger = make_user(db)
    foreign = make_x_connection(db, stranger)  # another user's account under a named id
    db.commit()
    out = read_board_connections(str(owner.id), [bsky.id, x.id, foreign.id])
    # In the order the chat names them; never the unnamed one nor the stranger's.
    assert [c.id for c in out] == [str(bsky.id), str(x.id)]
    shown = out[1]
    assert (shown.platform, shown.platform_username, shown.platform_display_name, shown.platform_avatar_url) == (
        "x", "owner_x", "Owner X", "https://cdn.test/x.png")
    # Display fields only: no token, bio or processing state.
    assert set(shown.model_dump()) == {"id", "platform", "platform_user_id", "platform_username",
                                       "platform_display_name", "platform_avatar_url", "verified_type"}
    assert str(unnamed.id) not in {c.id for c in out}
    # Read as another user: none of the owner's accounts.
    assert read_board_connections(str(stranger.id), [x.id, bsky.id]) == []
    assert read_board_connections(None, [x.id]) == [] and read_board_connections(str(owner.id), []) == []


def test_a_failed_read_answers_nothing(db, monkeypatch):
    owner = make_user(db)
    x = make_x_connection(db, owner)
    db.commit()

    class _Broken:
        def query(self, *a, **k):
            raise RuntimeError("query failed")

        def rollback(self):
            pass

        def close(self):
            pass

    monkeypatch.setattr("app.database.SessionLocal", lambda: _Broken())
    assert read_board_connections(str(owner.id), [x.id]) == []


