"""Two overlapping saves of one post never freeze the API worker (loop_safe_locks).

``PUT /api/posts/{id}`` is an ``async def`` route. The first save takes the post's row
lock and is refused with it held; its transaction ends only when ``get_db`` closes, a
thread hop that needs the event loop. The second save must therefore wait for that
lock off the loop: waiting on it, the first could never release.

Both requests run on ONE loop, each on its own connection. ``lock_timeout`` turns the
freeze into an error, so a regression fails here and does not hang the run.
"""

from __future__ import annotations

import asyncio

import httpx
from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.models.post import Post
from app.models.user import User
from tests.factories import make_post
from tests.support.concurrency import (
    RACE_MARKS, committed_user, race_engine, real_session_local, second_session,
)

pytestmark = RACE_MARKS


async def test_two_refused_saves_of_one_post_both_answer(fastapi_app):
    from app.api.deps import get_current_active_user
    from app.database import get_db

    factory = sessionmaker(bind=race_engine(), autocommit=False, autoflush=False, future=True)

    def _db():
        session = factory()
        session.execute(text("SET lock_timeout = '4s'"))
        try:
            yield session
        finally:
            session.close()

    with committed_user() as user, real_session_local():
        user_id = user.id
        with second_session() as s:
            post = make_post(s, s.get(User, user_id), content="as saved", status="draft")
            s.commit()
            post_id = post.id

        def _user(db: Session = Depends(get_db)) -> User:
            return db.get(User, user_id)

        fastapi_app.dependency_overrides[get_db] = _db
        fastapi_app.dependency_overrides[get_current_active_user] = _user
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(fastapi_app, raise_app_exceptions=False), base_url="http://test",
            ) as http:
                answers = await asyncio.wait_for(asyncio.gather(*(
                    http.put(f"/api/posts/{post_id}", json={"content": "a stale tab", "expect_edit_version": "stale"})
                    for _ in range(2)
                )), timeout=15)
        finally:
            fastapi_app.dependency_overrides.pop(get_db, None)
            fastapi_app.dependency_overrides.pop(get_current_active_user, None)

        assert [(a.status_code, a.json().get("code")) for a in answers] == [(409, "post_changed")] * 2
        with second_session() as s:
            assert s.get(Post, post_id).content == "as saved"
