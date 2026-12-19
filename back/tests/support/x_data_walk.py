"""Shared harness for the X account-data walk tests (no network, no litellm).

Split out of ``tests/test_x_data_walk.py``, when the one-number
import model pushed that file past the 500-line cap.
The seam is the one the file already drew: the
FIXTURE and the fake page iterator are the harness, the tests that drive it are
the behaviour. Two modules import this — ``test_x_data_walk.py`` (the walk's own
semantics) and ``test_x_data_walk_edges.py`` (cancel, connect, one-at-a-time).

``ctx`` is a pytest fixture and is imported by name into both, which is how
pytest resolves a fixture defined elsewhere. ``test_x_data_lifecycle.py``
deliberately keeps its OWN ``ctx``: it does not stub the voice refresh, because
its voice tests call the real thing.
"""

from __future__ import annotations

import pytest

from app.services.x_data import execute, runs
from app.services.x_data.pages import Page, WalkResult
from tests.factories import make_credit_purchase, make_user, make_x_connection

EMBED_DIM = 1536

__all__ = [
    "EMBED_DIM", "ctx", "balance_of", "install_pages", "page", "posts_only", "refresh_run",
    "tweet",
]


def tweet(tweet_id: str, text: str = "a post", **kw) -> dict:
    base = {
        "id": tweet_id,
        "text": text,
        "timestamp": "2026-08-01T12:00:00+00:00",
        "likes": 1, "reposts": 0, "replies": 0, "quotes": 0, "views": 10,
        "media_type": "TEXT", "media_urls": [], "video_urls": [],
        "is_repost": False, "is_quote_post": False,
        "permalink": f"https://x.com/i/web/status/{tweet_id}",
        "author_username": "me_user", "author_id": "111222333",
        # The real parser emits these on EVERY row; `last_posts`' readers ask for them by name, so
        # a fixture without them cannot show that they survive.
        "views_available": True, "author_display_name": "Me",
        "is_thread_reply": False, "platform_label": None,
        "possibly_sensitive": False,
    }
    base.update(kw)
    return base


@pytest.fixture()
def ctx(db, monkeypatch):
    user = make_user(db)
    # Free plan = 0 monthly credits, so the hold has to come from somewhere:
    # a bought pack, exactly like a real free user's welcome grant.
    make_credit_purchase(db, user, amount_cents=1000)
    connection = make_x_connection(
        db, user, platform_user_id="111222333", platform_username="me_user"
    )
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)

    async def fake_aembed(inputs):
        return [[0.0] * EMBED_DIM for _ in inputs]

    from app.services import post_embeddings as pe_mod

    monkeypatch.setattr(pe_mod, "_aembed", fake_aembed)
    # The voice is a separate concern; keep the LLM out of the walk tests.
    async def no_voice(*a, **k):
        return False

    monkeypatch.setattr(execute.voice, "refresh_voice_if_due", no_voice)
    # A refresh reads the last 90 days; the fixtures' posts are dated 2026-08.
    monkeypatch.setattr(execute, "REFRESH_DAYS", 36500)
    # An X connect's page-0 UserUnavailable is re-walked after a wait.
    from app.services.x_data import connect

    monkeypatch.setattr(connect, "UNAVAILABLE_RETRY_DELAY_S", 0)
    return user, connection


@pytest.fixture()
def posts_only(monkeypatch):
    """A refresh whose comments step reads nothing (no provider behind it here)."""
    from app.services.x_data.walk import StreamOutcome

    async def no_comments(*a, **k):
        return StreamOutcome("received_replies")

    monkeypatch.setattr(execute.received_stream, "walk_received", no_comments)


def refresh_run(db, connection, actor, **kw):
    """A pending, unqueued refresh run — what the route creates, minus the queue
    (the streams stamped as ``refresh.start_refresh`` stamps them)."""
    from app.services.x_data.execute import refresh_streams

    kw.setdefault("result_json", {"streams": list(refresh_streams(connection.platform))})
    return runs.create_run(
        db, connection=connection, actor=actor, kind="refresh", enqueue=False, **kw
    )


def balance_of(db, user) -> float:
    """The owner's credit balance, asked of the meter.

    Read from the meter, never a literal: other holds (an image) move it too.
    """
    from app.services.plan_limits import credits_remaining

    return credits_remaining(db, user)


def install_pages(monkeypatch, script: dict[str, list], *, watch=None):
    """``{stream: [Page | WalkResult, ...]}`` served in order, recording calls.

    ``max_requests`` is honoured, like the real generator: a caller that asks for
    one page gets one page and then a ``page_budget`` ``WalkResult``. Connect and
    voice refresh pass 1, so a script may hold more pages than such a walk is
    allowed to fetch — and a fake that served them all would hide exactly the
    provider-cost bug that budget exists to fix.

    ``watch`` is a connection: each call record then also carries ``stage``, the
    connection's ``processing_stage`` AT THE MOMENT its first page is served.
    That is the only place the welcome wizard's ladder can be observed — the next
    stream overwrites it, and so does the landing.
    """
    calls: list[dict] = []

    def fake_iter(stream, user_id, *, cursor=None, max_requests=200, client=None, **_kw):
        call = {"stream": stream, "cursor": cursor, "max_requests": max_requests}
        calls.append(call)

        async def gen():
            fetched = 0
            for item in script.get(stream, [WalkResult(stop_reason="no_cursor")]):
                if isinstance(item, Page):
                    if fetched >= max(1, max_requests):
                        yield WalkResult(pages=fetched, stop_reason="page_budget")
                        return
                    if fetched == 0 and watch is not None:
                        call["stage"] = watch.processing_stage
                    fetched += 1
                yield item

        return gen()

    monkeypatch.setattr(execute.pages, "iter_timeline_pages", fake_iter)
    return calls


def page(index: int, ids: list[str], next_cursor: str | None) -> Page:
    return Page(
        index=index,
        items=[tweet(i) for i in ids],
        ids=set(ids),
        next_cursor=next_cursor,
    )


