"""A post generation's races on two real backends: two first claims at once, two takers
of a dead claim, and two reservations at the edge of one ``max_credits``."""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models.post_generation import PostGeneration
from app.models.user import User
from app.plans import CREDIT_COST_POST_ASSISTANT
from app.services import assistant_credit, generation_scope, post_generations as pg
from app.services.images import jobs
from app.services.images.models import IMAGE_MODELS
from app.services.plan_limits import BudgetExceeded
from tests.support.concurrency import RACE_MARKS, committed_user, race, real_session_local, second_session
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = RACE_MARKS

NANO = IMAGE_MODELS["google/gemini-nano-banana-3"]


@pytest.fixture(autouse=True)
def _redis(fake_redis):  # noqa: F811
    return fake_redis


def _claim(s, user_id, text="a"):
    return pg.claim(s, user_id, created_via="mcp", payload={"request": text}, client_key="k")


def _both(user_id, sync_fn):
    def side(sync):
        with second_session() as s:
            s.get(User, user_id)
            sync()
            return sync_fn(s)

    return race(side, side)


def test_two_first_claims_at_once_are_one_generation_with_one_owner():
    with committed_user() as user, real_session_local():
        uid = user.id

        def claimed(s):
            c = _claim(s, uid)
            return c.generation.id, c.owned

        done = _both(uid, claimed)
        done.raise_unexpected()
        (a, b) = done.results
        assert a[0] == b[0] and sorted([a[1], b[1]]) == [False, True]


def test_two_takers_of_a_dead_claim_are_one():
    with committed_user() as user, real_session_local():
        uid = user.id
        with second_session() as s:
            row = _claim(s, uid).generation
            row.claimed_at -= timedelta(seconds=pg.CLAIM_GRACE_S + 5)
            s.commit()
        done = _both(uid, lambda s: _claim(s, uid).owned)
        done.raise_unexpected()
        assert sorted(done.results) == [False, True]


def _generation(user_id, limit):
    with second_session() as s:
        claim = pg.claim(s, user_id, created_via="mcp", payload={"request": "a"}, max_credits=limit)
        pg.begin_dispatch(s, claim.generation.id, claim.token, "s1")
        return claim.generation.id


def test_a_format_and_an_image_at_the_edge_of_one_limit_hold_one():
    import uuid

    from app.plans import turn_total

    with committed_user(fund=True) as user, real_session_local():
        uid = user.id
        row = _generation(uid, turn_total() + NANO.price_credits)  # either fits beside the message, not both

        def formatted(sync):
            with second_session() as s, generation_scope.bound(row):
                owner = s.get(User, uid)
                sync()
                return assistant_credit.reserve(s, owner)

        def drawn(sync):
            with second_session() as s, generation_scope.bound(row):
                owner = s.get(User, uid)
                sync()
                return jobs.request_generation(
                    s, owner, post_id=None, segment_id=None, prompt="a lime", model_id=NANO.id, aspect="1:1",
                    idempotency_key=uuid.uuid4(), target="library")

        done = race(formatted, drawn)
        done.raise_unexpected(BudgetExceeded)
        with second_session() as s:
            held = float(sum([CREDIT_COST_POST_ASSISTANT] if done.exc_a is None else []))
            held += float(jobs.held_of_generation(s, row))
            assert held <= turn_total() + NANO.price_credits
            assert (done.exc_b is None) or (done.exc_a is None)


def test_the_users_words_go_with_their_chat(monkeypatch):
    """Not a race: the chat's own transaction is ADK's, on its own connection."""
    import asyncio

    from app.services.adk_session import delete_session
    from tests.factories.adk_db_sessions import adk_db_service, install_adk_db_service, make_db_adk_session

    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    with committed_user() as user:
        sid = make_db_adk_session(service, str(user.id), state={"surface": "posts"})
        with second_session() as s:
            ids = []
            for session in (sid, "another"):
                claim = pg.claim(s, user.id, created_via="mcp", payload={"request": "private"})
                pg.begin_dispatch(s, claim.generation.id, claim.token, session)
                ids.append(claim.generation.id)
        assert asyncio.run(delete_session(user.id, sid)) is True
        with second_session() as s:
            assert [s.get(PostGeneration, i).request for i in ids] == [{}, {"request": "private"}]


def test_a_schedule_that_wins_keeps_its_date_from_a_generations(monkeypatch):
    """The date is written under the post's lock, its status read anew there."""
    import threading
    from datetime import datetime, timezone

    from app.models.post import Post
    from app.services import generation_schedule
    from tests.factories import make_post, make_x_connection
    from tests.support.generations import made_by, receipts_of

    asked = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=3)
    theirs = asked + timedelta(days=4)
    with committed_user(fund=True) as user, real_session_local():
        with second_session() as s:
            owner = s.get(User, user.id)
            conn = make_x_connection(s, owner)
            post_id, conn_id = make_post(s, owner, social_connection_id=conn.id).id, conn.id
            s.commit()
        row_id = _generation(user.id, None)
        with second_session() as s:
            made_by(s, s.get(PostGeneration, row_id), s.get(Post, post_id))
        held, reached = threading.Event(), threading.Event()
        real = generation_schedule._ahead

        def ahead(at):
            reached.set()
            return real(at)

        monkeypatch.setattr(generation_schedule, "_ahead", ahead)

        def scheduled(sync):
            from app.services.posts.locking import lock_post

            with second_session() as s:
                assert lock_post(s, user.id, post_id)
                held.set()
                assert reached.wait(5)  # the generation read a draft and goes for its date
                threading.Event().wait(0.5)
                s.query(Post).filter(Post.id == post_id).update({"status": "scheduled", "event_date": theirs})
                s.commit()

        def dated(sync):
            with second_session() as s, generation_scope.bound(row_id):
                owner, post = s.get(User, user.id), s.get(Post, post_id)
                assert post.status == "draft" and held.wait(5)
                return generation_schedule.queue_or_date(s, owner, post, [conn_id], asked, allowed=False)

        done = race(scheduled, dated)
        done.raise_unexpected()
        assert [(r["ok"], r["code"]) for r in done.b] == [(False, "post_status_changed")]
        with second_session() as s:
            post = s.get(Post, post_id)
            assert (post.status, post.event_date) == ("scheduled", theirs)
            assert [r.kind for r in receipts_of(s, s.get(PostGeneration, row_id))] == ["created"]
