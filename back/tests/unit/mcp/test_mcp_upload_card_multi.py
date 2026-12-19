"""One upload card for every draft of one request.

Prod, 11-01: the user pasted one screenshot and asked for the same post on X,
Bluesky and Threads; Claude made three drafts and called
``attach_media_from_chat`` three times, and each result drew its own upload
card — three cards, the same image three times. Now the first call shows the
card, the others join it (``upload_tokens.claim``), and one upload stores the
file on every draft under its own platform's rule (``upload_card_multi``).

The draft side runs on real rows, R2 as a dict (``_media_support.store``);
the claim's own atomicity and the result ``_meta`` are
``test_mcp_upload_card_coalesce.py``.
"""

from __future__ import annotations

import io
from uuid import UUID, uuid4

import pytest

from app.mcp import upload_card_ops as ops
from app.mcp import upload_tokens
from app.mcp.errors import McpFailure
from app.mcp.ratelimit import RateClass
from tests.factories import make_post, make_user, make_x_connection
from tests.factories.connections import make_bluesky_connection, make_threads_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import encoded, rows, store  # noqa: F401

pytestmark = pytest.mark.db


async def _call(**kwargs) -> dict:
    from app.mcp.tools_media_chat import attach_media_from_chat

    return await attach_media_from_chat(**kwargs)


def _mint_as_builder(post_id, part: int = 1) -> str:
    """The token the winning result's payload builder mints."""
    from app.mcp.widgets.payloads_media_upload import _mint

    return _mint(str(post_id), part)["token"]


@pytest.fixture()
def three(db, fake_redis, store, monkeypatch):
    """One user's X, Threads and Bluesky drafts, called as one connected app."""
    user = make_user(db)
    drafts = {}
    for platform, factory in (("x", make_x_connection), ("threads", make_threads_connection),
                              ("bluesky", make_bluesky_connection)):
        connection = factory(db, user)
        drafts[platform] = make_post(db, user, social_connection_id=connection.id)
    grant_id = as_caller(monkeypatch, db, user)
    return {"user": user, "grant_id": grant_id, **drafts}


async def _one_request(three) -> tuple[list[dict], str]:
    """The prod sequence: attach with no files for each draft, then the token
    the one card got."""
    bodies = [await _call(post_id=str(three[p].id)) for p in ("x", "bluesky", "threads")]
    return bodies, _mint_as_builder(three["x"].id)


def _upload(token: str, data: bytes, name: str) -> dict:
    return ops.upload(ops.authorize(token, RateClass.MEDIA), io.BytesIO(data), name)


def _media_spent(user) -> int:
    from app.mcp import ratelimit

    return ratelimit.peek(user.id, RateClass.MEDIA)["day"]


def _gif() -> bytes:
    return encoded("GIF", size=(9, 9))


async def test_three_drafts_of_one_request_get_one_card(three):
    bodies, _token = await _one_request(three)

    assert [b["status"] for b in bodies] == ["awaiting_upload"] * 3
    assert [b["upload_card"] for b in bodies] == [True, False, False]
    for loser in bodies[1:]:
        assert loser["upload_card_in_other_call"] is True
        assert loser["upload_card_post_id"] == str(three["x"].id)
        assert "attached" not in loser and "do not ask again" in loser["message"]
    assert "upload_card_in_other_call" not in bodies[0]


async def test_the_same_draft_twice_reuses_the_card(three, fake_redis):
    first = await _call(post_id=str(three["x"].id))
    again = await _call(post_id=str(three["x"].id))
    other = await _call(post_id=str(three["bluesky"].id))
    retried = await _call(post_id=str(three["bluesky"].id))

    assert first["upload_card"] is True and again["upload_card"] is False
    assert again["upload_card_post_id"] == str(three["x"].id)
    assert other["upload_card"] is False and retried["upload_card"] is False
    token = _mint_as_builder(three["x"].id)
    access = ops.authorize(token, RateClass.READ)
    assert access.extra == ((three["bluesky"].id, 1),)


async def test_after_the_window_a_call_shows_its_own_card(three, fake_redis):
    await _call(post_id=str(three["x"].id))
    [holder] = fake_redis.keys("mcp:upload_card:*")
    assert 0 < fake_redis.ttl(holder) <= upload_tokens.HOLD_SECONDS
    fake_redis.delete(holder)  # what the TTL does

    later = await _call(post_id=str(three["threads"].id))

    assert later["upload_card"] is True and "upload_card_in_other_call" not in later


async def test_one_upload_lands_on_every_draft_under_its_own_rule(db, three):
    _bodies, token = await _one_request(three)
    spent = _media_spent(three["user"])  # the three tool calls' own
    access = ops.authorize(token, RateClass.MEDIA)
    assert [t[0] for t in access.targets] == [three[p].id for p in ("x", "bluesky", "threads")]

    body = _upload(token, encoded("PNG"), "shot.png")

    assert [r["status"] for r in body["results"]] == ["added"] * 3
    assert [r["label"] for r in body["results"]] == ["X", "Bluesky", "Threads"]
    ids = set()
    for platform in ("x", "bluesky", "threads"):
        [row] = rows(db, three[platform])
        ids.add(row.id)
        assert row.status == "uploaded"
    assert len(ids) == 3
    assert len({row.r2_key for p in ("x", "bluesky", "threads") for row in rows(db, three[p])}) == 3
    # One stored file, one charge — not one per draft.
    assert _media_spent(three["user"]) == spent + 1
    state = body["state"]
    assert len(state["targets"]) == 3 and "Threads:" in state["rules"]
    assert len({m["upload_id"] for t in state["targets"] for m in t["media"]}) == 1

    again = _upload(token, encoded("PNG"), "shot.png")
    assert [r["status"] for r in again["results"]] == ["duplicate"] * 3
    assert _media_spent(three["user"]) == spent + 1


async def test_threads_refusing_a_gif_does_not_block_x_and_bluesky(db, three):
    _bodies, token = await _one_request(three)

    body = _upload(token, _gif(), "loop.gif")

    by_label = {r["label"]: r for r in body["results"]}
    assert by_label["X"]["status"] == "added" and by_label["Bluesky"]["status"] == "added"
    assert by_label["Threads"]["status"] == "refused" and by_label["Threads"]["message"]
    assert "media" not in by_label["Threads"]
    assert len(rows(db, three["x"])) == 1 and len(rows(db, three["bluesky"])) == 1
    assert rows(db, three["threads"]) == []


async def test_a_file_no_draft_takes_is_one_refusal(db, three):
    _bodies, token = await _one_request(three)
    spent = _media_spent(three["user"])
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 64

    with pytest.raises(McpFailure) as raised:
        _upload(token, heic, "IMG.HEIC")

    assert raised.value.code == "not_an_image"
    assert all(rows(db, three[p]) == [] for p in ("x", "bluesky", "threads"))
    assert _media_spent(three["user"]) == spent


async def test_remove_takes_the_file_off_every_draft(db, three):
    _bodies, token = await _one_request(three)
    body = _upload(token, encoded("PNG"), "shot.png")
    on_bluesky = next(r for r in body["results"] if r["label"] == "Bluesky")["media"]["id"]

    access = ops.authorize(token, RateClass.DELETE)
    removed = ops.remove(access, UUID(on_bluesky))

    assert len(removed["removed_ids"]) == 3
    assert all(rows(db, three[p]) == [] for p in ("x", "bluesky", "threads"))
    assert all(t["media"] == [] for t in removed["state"]["targets"])


async def test_the_token_reaches_no_draft_outside_its_targets(db, three, monkeypatch):
    """Not another draft of the same user, not by GET, upload or Remove."""
    _bodies, token = await _one_request(three)
    outside_connection = make_x_connection(db, three["user"])
    outside = make_post(db, three["user"], social_connection_id=outside_connection.id)
    from tests.factories import make_post_media

    theirs = make_post_media(db, outside, user_id=three["user"].id)

    _upload(token, encoded("PNG"), "shot.png")
    access = ops.authorize(token, RateClass.DELETE)
    with pytest.raises(McpFailure) as raised:
        ops.remove(access, theirs.id)
    assert raised.value.code == "not_found"
    with pytest.raises(McpFailure):
        ops.remove(access, uuid4())
    assert rows(db, outside) == [theirs]
    state = ops.state(ops.authorize(token, RateClass.READ))
    assert str(outside.id) not in {t["post_id"] for t in state["targets"]}


async def test_another_users_post_or_another_grant_never_joins(db, three, monkeypatch, fake_redis):
    """The join runs only after the drafts gates passed for THAT caller's post,
    and the window is per user and grant."""
    await _call(post_id=str(three["x"].id))
    stranger = make_user(db)
    theirs = make_post(db, stranger, social_connection_id=make_x_connection(db, stranger).id)
    with pytest.raises(Exception):
        await _call(post_id=str(theirs.id))
    # The same user through another connected app: its own card.
    as_caller(monkeypatch, db, three["user"])
    other_grant = await _call(post_id=str(three["bluesky"].id))
    assert other_grant["upload_card"] is True

    as_caller_token = _mint_as_builder(three["bluesky"].id)
    assert ops.authorize(as_caller_token, RateClass.READ).extra == ()
    [first_card] = [k for k in fake_redis.keys("mcp:upload_card:*")
                    if str(three["grant_id"]) in k]
    card_id = upload_tokens._read_json(fake_redis.get(first_card))["card"]
    assert upload_tokens.extra_targets(card_id) == []


async def test_a_one_draft_card_looks_as_before(db, three):
    await _call(post_id=str(three["x"].id))
    token = _mint_as_builder(three["x"].id)

    body = _upload(token, encoded("PNG"), "shot.png")

    assert "results" not in body and "targets" not in body["state"]
    assert set(body) == {"media", "state"}


async def test_the_route_answers_per_draft_and_removes_everywhere(db, three):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routes.mcp_uploads import router

    app = FastAPI()
    app.include_router(router, prefix="/api")
    api = TestClient(app)
    _bodies, token = await _one_request(three)
    headers = {"Authorization": f"Bearer {token}"}

    sent = api.post("/api/mcp/uploads", headers=headers,
                    files={"file": ("loop.gif", _gif(), "image/gif")})

    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["upload_id"] and [r["status"] for r in body["results"]] == ["added", "added", "refused"]
    state = api.get("/api/mcp/uploads", headers=headers).json()
    assert [t["label"] for t in state["targets"]] == ["X", "Bluesky", "Threads"]
    gone = api.delete(f"/api/mcp/uploads/{body['media']['id']}", headers=headers)
    assert gone.status_code == 200 and len(gone.json()["removed_ids"]) == 2
    assert all(rows(db, three[p]) == [] for p in ("x", "bluesky", "threads"))


# --------------------------------------------------------------------------- #
# round 2: per part, budget, a deleted card draft
# --------------------------------------------------------------------------- #
@pytest.fixture()
def threads3(db, fake_redis, store, monkeypatch):
    """The same two-part thread for X, Threads and Bluesky."""
    from tests.factories import make_thread_post

    user = make_user(db)
    drafts = {}
    for platform, factory in (("x", make_x_connection), ("threads", make_threads_connection),
                              ("bluesky", make_bluesky_connection)):
        connection = factory(db, user)
        drafts[platform] = make_thread_post(db, user, parts=["one", "two"],
                                            social_connection_id=connection.id)
    as_caller(monkeypatch, db, user)
    return {"user": user, **drafts}


def _part_rows(db, post) -> dict:
    segment = sorted(post.segments, key=lambda s: s.position)[0]
    found = rows(db, post)
    return {1: [r for r in found if r.segment_id is None],
            2: [r for r in found if r.segment_id == segment.id]}


async def test_part_one_and_part_two_of_one_request_are_two_cards(db, threads3):
    """QA: X part 1 held the card, Threads/Bluesky part 2 joined it, and one
    PNG landed on their parts 1 AND 2 and nothing on X part 2."""
    order = [("x", 1), ("threads", 1), ("bluesky", 1), ("x", 2), ("threads", 2), ("bluesky", 2)]
    bodies = {key: await _call(post_id=str(threads3[key[0]].id), part=key[1]) for key in order}

    assert [bodies[k]["upload_card"] for k in order] == [True, False, False, True, False, False]
    assert bodies[("bluesky", 2)]["upload_card_post_id"] == str(threads3["x"].id)
    part1 = _mint_as_builder(threads3["x"].id, 1)
    part2 = _mint_as_builder(threads3["x"].id, 2)
    assert {t[1] for t in ops.authorize(part1, RateClass.READ).targets} == {1}
    assert {t[1] for t in ops.authorize(part2, RateClass.READ).targets} == {2}

    _upload(part1, encoded("PNG"), "first.png")
    _upload(part2, encoded("PNG", size=(12, 8)), "second.png")

    for platform in ("x", "threads", "bluesky"):
        by_part = _part_rows(db, threads3[platform])
        assert [r.file_name for r in by_part[1]] == ["first.png"], platform
        assert [r.file_name for r in by_part[2]] == ["second.png"], platform


async def test_a_card_covers_at_most_ten_drafts(db, three):
    from app.mcp import upload_tokens

    posts = [make_post(db, three["user"], social_connection_id=three["x"].social_connection_id)
             for _ in range(upload_tokens.MAX_TARGETS + 1)]
    bodies = [await _call(post_id=str(p.id)) for p in posts]

    assert [b["upload_card"] for b in bodies] == [True] + [False] * 9 + [True]
    token = _mint_as_builder(posts[0].id)
    assert len(ops.authorize(token, RateClass.READ).targets) == upload_tokens.MAX_TARGETS


async def test_showing_or_joining_the_card_costs_nothing(db, three, monkeypatch):
    """Only an upload that stores something new is charged; a call with files
    still pays one unit up front, as before."""
    from fastmcp.exceptions import ToolError

    from app.config import settings

    bodies, token = await _one_request(three)
    await _call(post_id=str(three["x"].id))  # a retry
    assert _media_spent(three["user"]) == 0 and bodies[0]["upload_card"] is True

    monkeypatch.setattr(settings, "mcp_media_per_minute", 1)
    _upload(token, encoded("PNG"), "shot.png")
    assert _media_spent(three["user"]) == 1
    # The budget is spent: no card is drawn that could not upload.
    with pytest.raises(ToolError) as refused:
        await _call(post_id=str(three["threads"].id))
    assert '"code":"rate_limited"' in str(refused.value)
    assert _media_spent(three["user"]) == 1


async def test_a_call_with_files_still_pays_one_unit(db, three, monkeypatch):
    from app.mcp.media_bodies import Fetched

    image = Fetched(data=encoded("PNG"), mime="image/png", ext="png", width=8, height=8)
    monkeypatch.setattr("app.mcp.media_fetch.fetch_media", lambda url, **kw: image)
    files = [{"download_url": "https://files.oaiusercontent.com/f?sig=S", "file_id": "f"}]

    body = await _call(post_id=str(three["x"].id), files=files)

    assert body["status"] == "attached" and _media_spent(three["user"]) == 1


async def test_the_card_still_draws_when_its_own_draft_is_deleted(db, three):
    _bodies, token = await _one_request(three)
    db.delete(three["x"])
    db.flush()

    state = ops.state(ops.authorize(token, RateClass.READ))
    assert [t["label"] for t in state["targets"]] == ["Bluesky", "Threads"]
    assert state["platform"] == "bluesky" and "X:" not in state["rules"]

    body = _upload(token, encoded("PNG"), "shot.png")
    labels = {r["label"]: r["status"] for r in body["results"]}
    assert labels == {"A draft": "refused", "Bluesky": "added", "Threads": "added"}


def test_a_spent_daily_cap_says_when_it_resets(monkeypatch):
    from datetime import datetime, timezone

    import app.mcp.ratelimit as ratelimit
    from app.mcp.ratelimit import RateClass as RC, _limited

    # A frozen clock at 10:00 UTC: the reset is 14 hours away on any run hour
    # (the real clock said "minutes" in the last 90 minutes before 00:00 UTC).
    frozen_now = datetime(2026, 11, 14, 10, 0, tzinfo=timezone.utc)

    class _Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return frozen_now

    monkeypatch.setattr(ratelimit, "datetime", _Frozen)
    today = int(frozen_now.timestamp() // 86400)
    refusal = _limited(RC.MEDIA, "d", 86400, today, 60, 60)
    text = str(refusal.message)
    assert "shortly" not in text and "00:00 UTC" in text and "14 hours" in text
