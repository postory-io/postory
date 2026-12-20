"""``generate_post`` with files: what each becomes in its turn, the order claim → files → turn,
and what a refusal, a retry and a dead worker leave. The worker's job runs inline (``worker``), R2 is moto, the
fetch is a table of links (``web``) but for the SSRF case, which is the real one. No model is called.
"""

from __future__ import annotations

import hashlib
import io
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.generation_turn import TURN_KEY
from app.mcp import generation_media, generation_ops, media_fetch
from app.mcp.errors import McpFailure
from app.mcp.media_bodies import Fetched, FetchedVideo
from app.models.agent_request import AgentRequest
from app.models.chat_attachment import ChatAttachment
from app.models.media_asset import MediaAsset
from app.models.post_generation import PostGeneration
from app.services import api_keys, post_generations, r2_storage
from app.services.chat_attachments import registry
from app.tasks import generation_media as task
from tests.factories import make_user
from tests.support.fakes.r2 import r2  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.support.generations import ends
from tests.unit.mcp._caller import as_caller
from tests.unit.mcp._media_support import encoded, make_asset
from tests.unit.services.test_video_container import already_faststart
from tests.unit.mcp.test_generate_post import (  # noqa: F401  (fixtures)
    _direct, _drafts, _generate, _get, _nothing_ran, _refused, _rows, sessions, stack,
)

pytestmark = pytest.mark.db

PHOTO, OTHER, CLIP, GONE = (f"https://cdn.example.com/{n}" for n in ("a.png", "b.png", "c.mp4", "gone.png"))
MP4 = already_faststart()


def _image(size=(8, 8)):
    return Fetched(data=encoded("PNG", size), mime="image/png", ext="png", width=size[0], height=size[1])


def _video():
    return FetchedVideo(file=io.BytesIO(MP4), size=len(MP4), mime="video/mp4", ext="mp4", sha256="0" * 64)


@pytest.fixture()
def web(monkeypatch):
    """The links that answer; the calls made."""
    pages = {PHOTO: _image, OTHER: lambda: _image((9, 9)), CLIP: _video}
    calls: list[str] = []

    def fetch(url, *, video_max_bytes, deadline_s):
        assert 0 < deadline_s <= generation_media.FETCH_BUDGET_S and video_max_bytes > 0
        calls.append(url)
        if url not in pages:
            raise McpFailure("Postory could not download that URL.", code="unreachable_url")
        return pages[url]()

    monkeypatch.setattr(media_fetch, "fetch_media", fetch)
    return calls


@pytest.fixture()
def worker(stack, r2, web, monkeypatch):  # noqa: F811
    """The job runs as it is queued; ``worker.hold``: it waits. A turn waits in the queue (no stub)."""
    from app.config import settings
    from app.services import turn_queue

    class Worker:
        hold, jobs = False, []

        def delay(self, *args):
            self.jobs.append(args)
            if not self.hold:
                generation_media.run(*args)

        def run(self, n=-1):
            return generation_media.run(*self.jobs[n])

    worker = Worker()
    worker.jobs = []
    monkeypatch.setattr(task.fetch_and_start, "delay", worker.delay)
    monkeypatch.setattr(settings, "studio_stub_turn", False)
    monkeypatch.setattr(turn_queue, "enqueue", lambda payload: None)
    return worker


def _x(stack, **kw):
    return {"connection_ids": [str(stack.x.id)], **kw}


def _photos(db, stack):
    db.expire_all()
    return (db.query(ChatAttachment).filter(ChatAttachment.user_id == stack.user.id,
                                            ChatAttachment.status == "uploaded").all())


def _assets(db, user):
    db.expire_all()
    return db.query(MediaAsset).filter(MediaAsset.user_id == user.id, MediaAsset.deleted_at.is_(None)).all()


def _clean(db, stack) -> bool:
    return _nothing_ran(db, stack) and not _photos(db, stack) and not _assets(db, stack.user)


def _keys(client) -> set[str]:
    from app.config import settings

    return {o["Key"] for o in client.list_objects_v2(Bucket=settings.r2_bucket_name).get("Contents", [])}


async def _off_loop(fn, *args):
    import anyio.to_thread

    return await anyio.to_thread.run_sync(fn, *args)


def _shared_asset(db, user, **kw):
    """A library image whose bytes are in R2, older than any run."""
    data = encoded("PNG", (12, 12))
    asset = make_asset(db, user, size=len(data), age_s=3600, status="uploaded", **kw)
    r2_storage.upload_bytes(asset.r2_key, data, "image/png")
    db.commit()
    return asset


# --------------------------------------------------------------------------- #
# What a file becomes
# --------------------------------------------------------------------------- #
async def test_an_image_a_library_id_and_a_video_are_the_turns_photos_in_order(db, stack, worker):
    asset = _shared_asset(db, stack.user)
    body = await _generate(**_x(stack, media=[PHOTO, str(asset.id).upper(), CLIP]))

    assert body["status"] == "queued"
    state = stack.sessions[body["generation_id"]].state
    entries = registry.registry(state)
    assert [e["n"] for e in entries] == [1, 2, 3]
    assert [e["mime"] for e in entries] == ["image/png", "image/png", "video/mp4"]
    assert entries[1]["source_asset_id"] == str(asset.id)
    rows = {str(p.id): p for p in _photos(db, stack)}
    assert all(rows[e["id"]].session_id == body["generation_id"] for e in entries)
    # The words, the fields: untouched by the files; nothing of them is stored with the request.
    [row] = _rows(db, stack.user)
    assert row.request["media"] == [PHOTO, str(asset.id), CLIP]
    assert state[TURN_KEY]["fields"] == {"connection_ids": [str(stack.x.id)]}
    assert row.media["stored"] and "refusal" not in row.media
    video = next(a for a in _assets(db, stack.user) if a.media_type == "video")
    assert r2_storage.head_object(video.r2_key)["ContentLength"] == len(MP4)
    assert (await _get(generation_id=body["generation_id"]))["status"] == "queued"


async def test_the_same_video_again_is_the_library_file_it_already_is(db, stack, worker):
    for _ in range(2):
        body = await _generate(**_x(stack, media=[CLIP]))
        assert body["status"] == "queued"
        ends(db, stack.user, _rows(db, stack.user)[-1])
        _free_slots()
    assert len([a for a in _assets(db, stack.user) if a.media_type == "video"]) == 1


def _free_slots():
    from app.services.task_redis import get_redis

    get_redis().flushall()


async def test_chatgpts_files_are_known_by_their_id_and_their_links_never_kept(db, stack, worker, monkeypatch):
    def files(sig):
        return [{"download_url": f"{PHOTO}?sig={sig}", "file_id": "file_1", "file_name": "Menu.png"}]

    faked = media_fetch.fetch_media
    monkeypatch.setattr(media_fetch, "fetch_media", lambda url, **kw: faked(url.split("?")[0], **kw))
    first = await _generate(**_x(stack, files=files("one"), idempotency_key="k"))
    again = await _generate(**_x(stack, files=files("two"), idempotency_key="k"))
    assert again["replayed"] is True and again["generation_id"] == first["generation_id"]
    assert len(worker.jobs) == 1
    [row] = _rows(db, stack.user)
    assert row.request["files"] == ["file_1"] and "sig=" not in str(row.request) + str(row.media)
    changed = await _refused(**_x(stack, files=[{**files("x")[0], "file_id": "file_2"}], idempotency_key="k"))
    assert changed["code"] == "idempotency_conflict" and len(worker.jobs) == 1


async def test_a_replay_fetches_nothing_and_other_media_under_the_key_conflicts(db, stack, worker, web):
    first = await _generate(**_x(stack, media=[PHOTO], idempotency_key="k"))
    again = await _generate(**_x(stack, media=[PHOTO], idempotency_key="k"))
    assert again["replayed"] is True and again["generation_id"] == first["generation_id"] and web == [PHOTO]
    for kw in ({"media": [OTHER]}, {}):
        assert (await _refused(**_x(stack, idempotency_key="k", **kw)))["code"] == "idempotency_conflict"
    assert web == [PHOTO]


async def test_a_reply_brings_its_own_photo_to_its_parents_chat(db, stack, worker):
    first = await _generate(**_x(stack, media=[PHOTO]))
    ends(db, stack.user, _rows(db, stack.user)[0])
    _free_slots()
    second = await _generate(request="Use this one", reply_to=first["generation_id"], media=[OTHER])
    state = stack.sessions[first["generation_id"]].state
    assert second["status"] == "queued" and list(stack.sessions) == [first["generation_id"]]
    assert [e["n"] for e in registry.registry(state)] == [1, 2]
    assert len(state[registry.PENDING_TURN_META_KEY]["photos"]) == 1


async def test_a_photos_words_pass_no_quote_gate(db, stack, worker):
    """Whatever is read on a photo is in ``_chat_photo_notes``, which no gate's text reads."""
    from app.agents.graph.agent_v2.validate import _user_texts
    from app.agents.graph.pipeline.photo_notes import NOTES_KEY
    from app.agents.shared.turn_quotes import quoted_this_turn, time_words_this_turn, words_in_order_this_turn

    words = "Schedule this post for tomorrow at nine in the morning"
    state = {"_turn_message": "write a post from this photo", NOTES_KEY: {"p": {"summary": words, "text": words}}}
    assert _user_texts(state, []) == ["write a post from this photo"]
    for gate in (quoted_this_turn, time_words_this_turn, words_in_order_this_turn):
        assert not gate(state, words), gate.__name__
        assert gate({"_turn_message": words}, words), gate.__name__  # the user's own words pass it


# --------------------------------------------------------------------------- #
# Refused, uncharged
# --------------------------------------------------------------------------- #
async def test_a_file_that_fails_drops_what_this_call_stored_and_frees_the_key(db, stack, worker):
    body = await _refused(**_x(stack, media=[PHOTO, CLIP, GONE], idempotency_key="k"))
    assert (body["code"], body["media_failed"]) == ("unreachable_url", {"field": "media", "n": 3})
    assert "cdn.example.com" not in str(body) and body["message"].startswith("media 3: ")
    assert _clean(db, stack)
    [row] = _rows(db, stack.user)
    assert (row.status, row.refusal_code, row.client_key) == ("failed", "unreachable_url", None)
    told = await _get(generation_id=str(row.id))
    assert (told["status"], told["media_failed"], told["credits"]["total"]) == ("failed", {"field": "media", "n": 3}, 0.0)
    assert told["message"] == body["message"]
    # The key is free for the corrected call.
    assert (await _generate(**_x(stack, media=[PHOTO], idempotency_key="k")))["status"] == "queued"


async def test_a_refusal_keeps_the_library_files_it_only_matched(db, stack, worker):
    kept = _shared_asset(db, stack.user)
    twin = encoded("PNG", (8, 8))
    match = _shared_asset(db, stack.user, original_etag=hashlib.md5(twin).hexdigest(), original_size=len(twin))
    await _refused(**_x(stack, media=[str(kept.id), PHOTO, GONE]))
    assert {a.id for a in _assets(db, stack.user)} == {kept.id, match.id}
    assert not _photos(db, stack) and r2_storage.head_object(kept.r2_key) and r2_storage.head_object(match.r2_key)


async def test_a_private_address_is_never_fetched(db, stack, worker, monkeypatch):
    monkeypatch.undo()  # the real fetch; the fixtures' patches are not needed for it
    for url in ("https://127.0.0.1/a.png", "https://10.0.0.5/a.png", "http://cdn.example.com/a.png",
                "https://localhost/a.png", "https://u:p@cdn.example.com/a.png"):
        with pytest.raises(McpFailure) as raised:
            generation_media._fetch(stack.user, url, time.monotonic() + 5)
        assert raised.value.code == "private_address" and url not in str(raised.value.to_dict())


async def test_a_blocked_link_refuses_the_call_with_its_code(db, stack, worker, monkeypatch):
    def blocked(*_a, **_k):
        raise media_fetch._unfetchable()

    monkeypatch.setattr(media_fetch, "fetch_media", blocked)
    assert (await _refused(**_x(stack, media=[PHOTO])))["code"] == "private_address"
    told = await _refused(**_x(stack, files=[{"download_url": PHOTO, "file_id": "f"}]))
    assert (told["code"], told["media_failed"]) == ("download_failed", {"field": "files", "n": 1})
    assert _clean(db, stack)


@pytest.mark.parametrize("kw,code", [
    ({"media": ["sandbox:/mnt/data/a.png"]}, "not_a_web_url"),
    ({"files": ["chat_upload://image_0"]}, "file_not_received"),
    ({"files": [{"download_url": "http://x.example/a.png", "file_id": "f"}]}, "file_not_received"),
    ({"media": [f"https://cdn.example.com/{n}" for n in range(6)],
      "files": [{"download_url": PHOTO, "file_id": str(n)} for n in range(5)]}, "invalid_argument"),
])
async def test_a_value_that_is_no_file_is_refused_before_any_row(db, stack, worker, kw, code):
    assert (await _refused(**_x(stack, **kw)))["code"] == code
    assert not _rows(db, stack.user) and not worker.jobs


async def test_more_photos_than_a_message_takes_with_the_elementss_is_refused(db, stack, worker, monkeypatch):
    from app.services.chat_attachments import element_photos
    from app.services.coded_http_error import CodedHTTPException

    seen = []

    def plan(db_, user_id, session_id, state, images, attachment_ids=()):
        seen.append(len(attachment_ids))
        if len(attachment_ids) > 1:
            raise CodedHTTPException(422, "Too many photos.", code="element_too_many_photos", fields={"limit": 10, "count": 11})
        return element_photos.Planned()

    monkeypatch.setattr(element_photos, "plan", plan)
    body = await _refused(**_x(stack, media=[PHOTO, OTHER]))
    assert (body["code"], body["count"], seen[:2]) == ("element_too_many_photos", 11, [0, 2])
    assert _clean(db, stack)


async def test_another_users_library_file_is_not_found(db, stack, worker, web):
    theirs = _shared_asset(db, make_user(db))
    body = await _refused(**_x(stack, media=[PHOTO, str(theirs.id)], idempotency_key="k"))
    assert (body["code"], body["media_failed"]["n"]) == ("media_not_found", 2)
    assert not web and not worker.jobs and _nothing_ran(db, stack)
    assert _rows(db, stack.user)[0].client_key is None and theirs.deleted_at is None


async def test_a_dispatch_that_is_refused_takes_the_files_and_the_chat_back(db, stack, worker, monkeypatch):
    from app.services import turn_queue

    def full(_payload):
        raise turn_queue.TurnQueueFull()

    monkeypatch.setattr(turn_queue, "enqueue", full)
    assert (await _refused(**_x(stack, media=[PHOTO, CLIP])))["code"] == "already_running"
    assert _clean(db, stack)


async def test_the_files_own_rate_is_charged_once_a_call(db, stack, worker, monkeypatch):
    from app.mcp import ratelimit

    taken = []
    monkeypatch.setattr(ratelimit, "take", lambda user, rate_class, **_k: taken.append(rate_class.value))
    await _generate(**_x(stack, media=[PHOTO, OTHER]))
    assert taken.count("MEDIA") == 1


# --------------------------------------------------------------------------- #
# A turn refused for credits before it did anything: its real end, the photos bound to its chat
# --------------------------------------------------------------------------- #
async def _refused_turn(db, stack, monkeypatch, **kw):
    """One request whose real turn ends refused at its writer; the row."""
    import json

    from app.agents.graph.pipeline import link_prefetch
    from app.services import turn_credits, turn_queue
    from app.turn_worker import turn
    from tests.factories import make_credit_purchase
    from tests.support.generations import POST, act
    from tests.support.turns import record_turns

    async def settled(_session):
        return None

    async def run_agent(*_a, **_k):
        with turn_credits.metered(stack.user.id):
            assert not isinstance(await turn_credits.reserve({}, chat=True), turn_credits.Shortfall)
            assert isinstance(await act({}, POST), turn_credits.Shortfall)
        return {"billable": False}

    make_credit_purchase(db, stack.user, credits=200)
    db.commit()
    monkeypatch.setattr(link_prefetch, "settle_link_fetches", settled)
    monkeypatch.setattr("app.services.agent_runner.run_agent", run_agent)
    queued = record_turns(monkeypatch)
    body = await _generate(**{"idempotency_key": "k", "max_credits": 5, **kw})
    [call] = queued
    assert all(p.session_id for p in _photos(db, stack))  # bound by the send
    assert await turn.run_turn(call["payload"], json.dumps(call["payload"]), "w1") == turn_queue.DONE
    db.expire_all()
    row = db.get(PostGeneration, uuid.UUID(body["generation_id"]))
    assert post_generations.undone(row) and row.client_key is None
    return row


def _meanwhile(monkeypatch, act):
    """``act`` runs between the turn letting go of the chat's slot and the cleanup taking its lease."""
    from app.services import turn_finish

    real = turn_finish.drop_refused_chat

    async def later(payload):
        await act(payload)
        await real(payload)

    monkeypatch.setattr(turn_finish, "drop_refused_chat", later)


def _sent_photo(db, user, session_id):
    """A photo the user's own send bound to the chat just now (its turn never queued)."""
    db.add(ChatAttachment(id=uuid.uuid4(), user_id=user.id, session_id=session_id, sent_at=datetime.now(timezone.utc),
                          r2_key=f"chat/{uuid.uuid4()}.png", incoming_key="", public_url="https://p.test/x.png",
                          mime_type="image/png", file_size=10, status="uploaded"))
    db.commit()


# --------------------------------------------------------------------------- #
# Links
# --------------------------------------------------------------------------- #
async def test_the_row_keeps_no_signed_part_of_a_media_link(db, stack, worker, web, monkeypatch):
    faked = media_fetch.fetch_media
    monkeypatch.setattr(media_fetch, "fetch_media", lambda url, **kw: faked(PHOTO, **kw))

    def signed(sig):
        return f"https://me:pw@cdn.example.com/a.png?X-Sig={sig}#frag"

    first = await _generate(**_x(stack, media=[signed("one")], idempotency_key="k"))
    [row] = _rows(db, stack.user)
    assert row.request["media"] == [PHOTO]
    assert not any(part in f"{row.request}{row.media}" for part in ("one", "X-Sig", "frag", "me:pw"))
    assert worker.jobs[0][3][0]["value"] == signed("one")  # the fetch has it whole
    again = await _generate(**_x(stack, media=[signed("one")], idempotency_key="k"))
    assert again["replayed"] is True and again["generation_id"] == first["generation_id"]
    # A newly signed link is another request.
    assert (await _refused(**_x(stack, media=[signed("two")], idempotency_key="k")))["code"] == "idempotency_conflict"


@pytest.mark.parametrize("url,kept", [
    ("https://u:p@h.example:8443/a/b.png?x=1#y", "https://h.example:8443/a/b.png"),
    ("HTTPS://h.example/a%20b?x", "https://h.example/a%20b"), ("https://[bad", ""),
])
def test_a_bare_link(url, kept):
    assert generation_media.bare_link(url) == kept


# --------------------------------------------------------------------------- #
# The background
# --------------------------------------------------------------------------- #
async def test_a_call_past_its_wait_answers_queued_and_the_job_starts_the_turn(db, stack, worker):
    worker.hold = True
    body = await _generate(**_x(stack, media=[PHOTO], idempotency_key="k"))
    assert (body["status"], body["next"]) == ("queued", "get_generation") and not stack.sessions
    assert (await _generate(**_x(stack, media=[PHOTO], idempotency_key="k")))["replayed"] is True
    assert len(worker.jobs) == 1
    assert await _off_loop(worker.run) == "started"
    assert list(stack.sessions) == [body["generation_id"]]
    # Delivered twice: the claim is taken once.
    assert await _off_loop(worker.run) == "skipped"
    assert len(_photos(db, stack)) == 1


async def test_a_refusal_after_the_wait_is_read_by_get_generation(db, stack, worker):
    worker.hold = True
    body = await _generate(**_x(stack, media=[GONE]))
    assert await _off_loop(worker.run) == "refused"
    told = await _get(generation_id=body["generation_id"])
    assert (told["status"], told["refusal_code"], told["media_failed"]["n"]) == ("failed", "unreachable_url", 1)
    assert _clean(db, stack)


def _dies_after_storing(monkeypatch):
    async def dies(*_a):
        raise BaseExceptionGroup("the worker died", [KeyboardInterrupt()])

    monkeypatch.setattr(generation_media, "_dispatch", dies)


def _age(db, row, seconds):
    row.claimed_at = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    db.commit()


async def test_a_worker_that_dies_in_the_fetch_ends_failed_and_uncharged_by_the_sweep(db, stack, worker, monkeypatch):
    worker.hold = True
    body = await _generate(**_x(stack, media=[PHOTO, CLIP], idempotency_key="k"))
    with monkeypatch.context() as patch:
        _dies_after_storing(patch)
        with pytest.raises(BaseExceptionGroup):
            await _off_loop(worker.run)
    assert len(_photos(db, stack)) == 2 and (await _get(generation_id=body["generation_id"]))["status"] == "queued"
    assert await _off_loop(generation_media.recover_lost) == 0  # within its grace

    _age(db, _rows(db, stack.user)[0], post_generations.MEDIA_GRACE_S + 5)
    told = await _get(generation_id=body["generation_id"])
    assert (told["status"], told["refusal_code"]) == ("failed", "not_started")
    assert await _off_loop(generation_media.recover_lost) == 1
    told = await _get(generation_id=body["generation_id"])
    assert (told["status"], told["refusal_code"], told["credits"]["total"]) == ("failed", "not_started", 0.0)
    assert "never started" in told["note"] and _clean(db, stack) and _rows(db, stack.user)[0].client_key is None
    assert await _off_loop(worker.run) == "skipped"  # delivered again, late


async def test_a_retry_before_the_sweep_takes_the_dead_job_over_and_drops_its_files(db, stack, worker, monkeypatch):
    worker.hold = True
    first = await _generate(**_x(stack, media=[PHOTO], idempotency_key="k"))
    with monkeypatch.context() as patch:
        _dies_after_storing(patch)
        with pytest.raises(BaseExceptionGroup):
            await _off_loop(worker.run)
    old = _photos(db, stack)[0].id
    _age(db, _rows(db, stack.user)[0], post_generations.MEDIA_GRACE_S + 5)
    worker.hold = False
    again = await _generate(**_x(stack, media=[PHOTO], idempotency_key="k"))
    assert (again["generation_id"], again["status"]) == (first["generation_id"], "queued")
    [photo] = _photos(db, stack)
    assert photo.id != old and len(_assets(db, stack.user)) == 1
    assert await _off_loop(generation_media.recover_lost) == 0 and await _off_loop(worker.run, 0) == "skipped"


async def test_a_claim_without_files_is_never_the_sweeps(db, stack, worker):
    row = post_generations.claim(db, stack.user.id, created_via="mcp", payload={"request": "x"}).generation
    _age(db, row, 3600)
    assert await _off_loop(generation_media.recover_lost) == 0
    db.refresh(row)
    assert row.status == "claimed"


async def test_a_user_fetching_in_every_slot_waits(db, stack, worker):
    worker.hold = True
    for n in range(3):
        await _generate(**_x(stack, media=[PHOTO], request=f"post {n}"))
    assert (await _refused(**_x(stack, media=[PHOTO])))["code"] == "already_running"
    assert len(worker.jobs) == 3


# --------------------------------------------------------------------------- #
# The caller in the job, /api/v1, the trail
# --------------------------------------------------------------------------- #
async def test_the_job_acts_as_the_caller_and_carries_no_person(db, stack, worker):
    caller, _ = _direct(stack)
    packed = generation_media.pack_caller(caller)
    again = generation_media.unpack_caller(packed)
    assert (again.user_id, again.scopes, again.grant_id, again.created_via) == (
        caller.user_id, caller.scopes, caller.grant_id, caller.created_via)
    assert generation_ops.may_schedule(again) and "email" not in packed


async def test_the_audit_row_holds_no_link_to_a_file():
    from app.mcp.tools_generation import _args_summary

    out = _args_summary({"request": "hi", "media": [PHOTO],
                         "files": [{"download_url": f"{PHOTO}?sig=secret", "file_id": "file_1"}]})
    assert out["files_count"] == 1 and "cdn.example" not in str(out) and "secret" not in str(out)


async def test_rest_takes_media_not_files_and_answers_the_codes(fastapi_app, db, stack, worker):
    from tests.unit.mcp.test_skills_mcp import _call

    _, key = api_keys.create_key(db, stack.user, name="script", scopes=["postory:read", "postory:drafts"])
    sent = {"request": "A post about tea", "connection_ids": [str(stack.x.id)]}
    made = await _call(fastapi_app, "POST", "/api/v1/generations", key, {**sent, "media": [PHOTO]})
    assert made.status_code == 200 and made.json()["status"] == "queued", made.text
    assert len(registry.registry(stack.sessions[made.json()["generation_id"]].state)) == 1
    for media, status, code in (([GONE], 422, "unreachable_url"), (["a.png"], 422, "not_a_web_url"),
                                ([str(uuid.uuid4())], 404, "media_not_found")):
        answer = await _call(fastapi_app, "POST", "/api/v1/generations", key, {**sent, "media": media})
        assert (answer.status_code, answer.json()["code"]) == (status, code), answer.text
        assert answer.json()["media_failed"] == {"field": "media", "n": 1}
        assert "attach_media_from_chat" not in answer.text
    many = await _call(fastapi_app, "POST", "/api/v1/generations", key, {**sent, "media": [PHOTO] * 11})
    files = await _call(fastapi_app, "POST", "/api/v1/generations", key, {**sent, "files": []})
    assert (many.status_code, files.status_code) == (422, 422)


async def test_nothing_is_charged_for_any_refusal(db, stack, worker):
    await _refused(**_x(stack, media=[GONE]))
    assert db.query(AgentRequest).filter(AgentRequest.user_id == stack.user.id).count() == 0
    assert not _drafts(db, stack.user)


@pytest.mark.parametrize('enabled_at_execution', [False, True])
async def test_delayed_files_subscription_dispatch_uses_fresh_user_flags(
    db, stack, worker, monkeypatch, _no_unmocked_http, enabled_at_execution,  # noqa: F811
):
    from app.services.llm.local_ai_access import permissions
    from tests.support.local_ai_bridge import turn_on
    turn_on(monkeypatch, _no_unmocked_http)
    stack.user.agent_preferences = {'local_subscriptions': {'codex': True}}
    db.commit()
    as_caller(monkeypatch, db, stack.user)
    worker.hold = True
    body = await _generate(**_x(stack, model='codex-subscription', media=[PHOTO]))
    assert body['status'] == 'queued'
    # The broker message has no authoritative preference snapshot.
    assert 'local_subscriptions' not in worker.jobs[-1][2]
    stack.user.agent_preferences = {'local_subscriptions': {'codex': enabled_at_execution}}
    db.commit()
    with permissions({}):
        outcome = await _off_loop(worker.run)
    assert outcome == ('started' if enabled_at_execution else 'refused')
    if enabled_at_execution:
        state = stack.sessions[body['generation_id']].state
        assert state[TURN_KEY]['fields']['model'] == 'codex-subscription'
    else:
        told = await _get(generation_id=body['generation_id'])
        assert told['refusal_code'] == 'local_subscription_disabled'
        assert not stack.sessions and not _photos(db, stack)
    assert db.query(AgentRequest).filter(AgentRequest.user_id == stack.user.id).count() == 0
