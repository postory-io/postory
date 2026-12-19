"""This copy with a user linked to Postory Cloud: the ``home`` fixture of the link's tests."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.models.social_connection import SocialConnection
from app.models.sync import CloudLink, SyncAlias
from app.models.user import User
from app.services.cloud_link import link as links
from app.services.cloud_link import sync
from tests.factories import make_post, make_scheduled_post
from tests.support.concurrency import committed_user, real_session_local, second_session
from tests.support.fakes.postory_cloud import FakeCloud
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def soon(minutes=60):
    return datetime.now(timezone.utc).replace(microsecond=0) + timedelta(minutes=minutes)


def content(account=None, words="hello", **more):
    return {
        "account": account, "parts": [{"id": None, "text": words, "delay": None, "files": []}], "settings": {},
        "topic_tag": None, "community_id": None, "share_with_followers": True, "is_ghost": False, "day": None,
        "comment": None, "comment_delay": None, "plug": None, "repeat": None, "labels": [], "archived": False, **more,
    }


class Home:
    """The copy: one user, linked."""

    def __init__(self, db, user, cloud):
        self.db, self.user, self.cloud = db, user, cloud

    def sync(self, times=1):
        for _ in range(times):
            self.db.execute(text("UPDATE cloud_links SET next_at = now() WHERE user_id = :u"), {"u": str(self.user.id)})
            self.db.execute(text("UPDATE sync_aliases SET retry_at = now() WHERE user_id = :u AND retry_at IS NOT NULL"),
                            {"u": str(self.user.id)})
            self.db.commit()
            assert sync.run(self.db, self.user.id)
            self.db.expire_all()

    def link(self):
        return self.db.get(CloudLink, self.user.id, populate_existing=True)

    def alias(self, kind, row_id):
        return self.db.get(SyncAlias, (self.user.id, kind, uuid.UUID(str(row_id))), populate_existing=True)

    def get(self, model, row_id):
        return self.db.get(model, uuid.UUID(str(row_id)), populate_existing=True)

    def connection(self, row_id):
        return self.get(SocialConnection, row_id)

    def write(self, post_id, words):
        self.db.execute(text("UPDATE posts SET content = :t WHERE id = :i"), {"t": words, "i": str(post_id)})
        self.db.commit()

    def schedule(self, account, words="hello", at=None, **more):
        post = make_post(self.db, self.user, content=words, status="scheduled",
                         social_connection_id=uuid.UUID(str(account)), **more)
        row = make_scheduled_post(self.db, self.user, post, self.connection(account), scheduled_at=at or soon())
        self.db.commit()
        return post, row

    def pushes(self, kind="post"):
        return [what for name, what in self.cloud.calls if name == "push" and what["kind"] == kind]


@pytest.fixture()
def home(monkeypatch, fake_redis, r2):  # noqa: F811
    cloud = FakeCloud()
    monkeypatch.setattr(sync, "Cloud", cloud)
    monkeypatch.setattr(links, "Cloud", cloud)

    def fault(message, *a, exc_info=None, **k):
        raise exc_info if isinstance(exc_info, BaseException) else AssertionError(message)

    monkeypatch.setattr(sync.logger, "error", fault)
    monkeypatch.setattr("app.tasks.cloud_sync.sync_one.delay", lambda *a, **k: None)
    # The chats live in the agent's own tables, which this database does not have.
    monkeypatch.setattr("app.services.connectors.lifecycle._cleanup_session_state", lambda *a, **k: None)
    with committed_user() as user, real_session_local(), second_session() as db:
        mine = db.get(User, user.id)
        cloud.main = cloud.account()
        links.connect(db, mine, "pst_key")
        yield Home(db, mine, cloud)
        assert db.query(SyncAlias).filter_by(user_id=user.id, error_code=sync.FAULT).count() == 0
