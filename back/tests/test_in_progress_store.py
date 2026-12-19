"""In-progress stores must bridge processes via Redis.

The chat run executes in the Celery worker while the FE polls GET
/sessions/{id} served by the FastAPI process — a module-level dict cannot
bridge the two, so posts/updates/archives created mid-run were invisible
until the run finished. These tests pin the Redis-backed behavior (with an
in-process fallback when Redis is down).
"""

import uuid
from unittest.mock import MagicMock, patch

import pytest

from app.agents.tools import in_progress
from tests.support.fakes.redis import fake_redis  # noqa: F401


class _PipeRecorder:
    """Records the ops a pipeline receives, in order, and forwards them.

    ``_push_json`` must issue the write AND the TTL through ONE pipeline: a
    separate round-trip could land the rpush and lose the expire (crashed
    worker, connection reset), and the key would then outlive the run forever.
    """

    def __init__(self, inner, ops):
        self._inner = inner
        self._ops = ops

    def rpush(self, key, value):
        self._ops.append(("rpush", key))
        return self._inner.rpush(key, value)

    def sadd(self, key, *members):
        self._ops.append(("sadd", key, members))
        return self._inner.sadd(key, *members)

    def expire(self, key, ttl):
        self._ops.append(("expire", key, ttl))
        return self._inner.expire(key, ttl)

    def execute(self):
        self._ops.append(("execute",))
        return self._inner.execute()


class _RecordingRedis:
    """Redis client proxy that records pipeline op order."""

    def __init__(self, inner):
        self._inner = inner
        self.ops: list[tuple] = []

    def pipeline(self):
        return _PipeRecorder(self._inner.pipeline(), self.ops)

    def __getattr__(self, name):
        return getattr(self._inner, name)


class _DeleteRaises:
    """Redis client proxy whose DEL always fails (the only op ``clear_*`` uses)."""

    def __init__(self, inner):
        self._inner = inner

    def delete(self, *_keys):
        raise RuntimeError("redis DEL failed")

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.fixture()
def recording_redis(fake_redis, monkeypatch):
    """``in_progress.get_redis`` -> a proxy that records every pipeline op."""
    rec = _RecordingRedis(fake_redis)
    monkeypatch.setattr(in_progress, "get_redis", lambda: rec)
    return rec


def _wipe_local_dicts():
    """Simulate reading from ANOTHER process: the module-level fallback dicts
    of that process are empty — only Redis is shared."""
    for fallback in (
        in_progress._fallback_posts,
        in_progress._fallback_archived,
        in_progress._fallback_updates,
    ):
        fallback.clear()


def _sid() -> str:
    return f"test-{uuid.uuid4().hex[:8]}"


def test_posts_visible_across_processes(fake_redis):
    sid = _sid()
    in_progress.add_in_progress_post(sid, {"id": "p1", "post": "hello"})
    _wipe_local_dicts()
    posts = in_progress.get_in_progress_posts(sid)
    assert [p["id"] for p in posts] == ["p1"]


def test_updates_visible_across_processes(fake_redis):
    sid = _sid()
    in_progress.add_in_progress_update(sid, {"post_id": "p1", "content": "new"})
    _wipe_local_dicts()
    updates = in_progress.get_in_progress_updates(sid)
    assert updates and updates[0]["content"] == "new"


def test_archived_ids_visible_across_processes(fake_redis):
    sid = _sid()
    in_progress.add_in_progress_archived_ids(sid, ["p1", "p2"])
    _wipe_local_dicts()
    assert in_progress.get_in_progress_archived_ids(sid) == {"p1", "p2"}


def test_clear_removes_redis_entries(fake_redis):
    sid = _sid()
    in_progress.add_in_progress_post(sid, {"id": "p1", "post": "hello"})
    in_progress.add_in_progress_archived_ids(sid, ["p2"])
    in_progress.add_in_progress_update(sid, {"post_id": "p1", "content": "x"})
    in_progress.clear_in_progress_posts(sid)
    in_progress.clear_in_progress_archived_ids(sid)
    in_progress.clear_in_progress_updates(sid)
    _wipe_local_dicts()
    assert in_progress.get_in_progress_posts(sid) == []
    assert in_progress.get_in_progress_archived_ids(sid) == set()
    assert in_progress.get_in_progress_updates(sid) == []


def test_falls_back_in_process_when_redis_down():
    sid = _sid()
    with patch.object(
        in_progress, "get_redis", side_effect=RuntimeError("redis unavailable")
    ):
        in_progress.add_in_progress_post(sid, {"id": "p1", "post": "hello"})
        posts = in_progress.get_in_progress_posts(sid)
        assert [p["id"] for p in posts] == ["p1"]
        in_progress.clear_in_progress_posts(sid)
        assert in_progress.get_in_progress_posts(sid) == []


# --------------------------------------------------------------------------- #
# the TTL rides in the SAME pipeline as the write.
# --------------------------------------------------------------------------- #
def test_post_push_sets_ttl_in_the_same_pipeline(recording_redis, fake_redis):
    """A leaked key outlives a crashed worker forever.

    ``agent_runner`` only clears these stores in its ``finally:``; if the worker
    is SIGKILLed the TTL is the ONLY thing that reclaims the key, and it has to
    be issued atomically with the write or a dropped connection strands it.
    """
    sid = _sid()
    key = in_progress._POSTS_KEY_PREFIX + sid

    in_progress.add_in_progress_post(sid, {"id": "p1", "post": "hello"})

    assert recording_redis.ops == [
        ("rpush", key),
        ("expire", key, 900),
        ("execute",),
    ]
    assert fake_redis.ttl(key) == in_progress._TTL_SECONDS


def test_update_push_and_archived_add_set_the_same_ttl(recording_redis, fake_redis):
    """Updates and the archived SET need the same reclaim guarantee as posts."""
    sid = _sid()
    in_progress.add_in_progress_update(sid, {"post_id": "p1", "content": "x"})
    in_progress.add_in_progress_archived_ids(sid, ["p1"])

    updates_key = in_progress._UPDATES_KEY_PREFIX + sid
    archived_key = in_progress._ARCHIVED_KEY_PREFIX + sid
    assert ("expire", updates_key, 900) in recording_redis.ops
    assert ("expire", archived_key, 900) in recording_redis.ops
    assert fake_redis.ttl(updates_key) == in_progress._TTL_SECONDS
    assert fake_redis.ttl(archived_key) == in_progress._TTL_SECONDS


# --------------------------------------------------------------------------- #
# empty archive list must not reach Redis at all.
# --------------------------------------------------------------------------- #
def test_empty_archived_ids_never_touches_redis():
    """``SADD key`` with zero members is a Redis syntax error.

    ``archive_all_posts_core`` calls this with the ids it archived, which is
    ``[]`` whenever the session had no posts — the guard is what keeps that
    no-op from raising through the tool contract.
    """
    client = MagicMock()
    with patch.object(in_progress, "get_redis", return_value=client) as get_redis:
        in_progress.add_in_progress_archived_ids(_sid(), [])
    assert get_redis.call_count == 0
    assert client.pipeline.call_count == 0


# --------------------------------------------------------------------------- #
# Redis flapped mid-run: both stores are read, nothing is duplicated.
# --------------------------------------------------------------------------- #
def test_reads_merge_fallback_and_redis_without_duplicates(fake_redis):
    """``get_in_progress_*`` reads Redis AND the fallback and concatenates them.

    A run that starts while Redis is down writes locally and, once Redis is
    back, writes remotely — the union must contain each post exactly once, or
    the FE shows the same post twice mid-run.
    """
    sid = _sid()
    with patch.object(
        in_progress, "get_redis", side_effect=RuntimeError("redis unavailable")
    ):
        in_progress.add_in_progress_post(sid, {"id": "p-down", "post": "written offline"})
        in_progress.add_in_progress_update(sid, {"post_id": "p-down", "content": "a"})
        in_progress.add_in_progress_archived_ids(sid, ["arch-down"])
    try:
        # Redis is back.
        in_progress.add_in_progress_post(sid, {"id": "p-up", "post": "written online"})
        in_progress.add_in_progress_update(sid, {"post_id": "p-up", "content": "b"})
        in_progress.add_in_progress_archived_ids(sid, ["arch-up"])

        post_ids = [p["id"] for p in in_progress.get_in_progress_posts(sid)]
        update_ids = [u["post_id"] for u in in_progress.get_in_progress_updates(sid)]
        assert sorted(post_ids) == ["p-down", "p-up"]
        assert len(post_ids) == len(set(post_ids))
        assert sorted(update_ids) == ["p-down", "p-up"]
        assert in_progress.get_in_progress_archived_ids(sid) == {"arch-down", "arch-up"}
    finally:
        _wipe_local_dicts()


# --------------------------------------------------------------------------- #
# a failing DEL must not escape, and must not skip the local cleanup.
# --------------------------------------------------------------------------- #
def test_clear_survives_a_failing_redis_delete(fake_redis, monkeypatch):
    """``clear_*`` runs in ``agent_runner``'s ``finally:``.

    An exception there would replace the user's real result (or the real error)
    with a Redis stack trace, and the in-process fallback would keep leaking
    stale posts into every later poll of this session.
    """
    sid = _sid()
    # Redis down during the writes -> everything lands in the fallback dicts.
    with patch.object(
        in_progress, "get_redis", side_effect=RuntimeError("redis unavailable")
    ):
        in_progress.add_in_progress_post(sid, {"id": "p1", "post": "hello"})
        in_progress.add_in_progress_update(sid, {"post_id": "p1", "content": "x"})
        in_progress.add_in_progress_archived_ids(sid, ["p2"])
    assert sid in in_progress._fallback_posts

    # Redis back, but DEL fails.
    monkeypatch.setattr(in_progress, "get_redis", lambda: _DeleteRaises(fake_redis))
    try:
        in_progress.clear_in_progress_posts(sid)
        in_progress.clear_in_progress_updates(sid)
        in_progress.clear_in_progress_archived_ids(sid)

        assert sid not in in_progress._fallback_posts
        assert sid not in in_progress._fallback_updates
        assert sid not in in_progress._fallback_archived
        assert in_progress.get_in_progress_posts(sid) == []
        assert in_progress.get_in_progress_updates(sid) == []
        assert in_progress.get_in_progress_archived_ids(sid) == set()
    finally:
        _wipe_local_dicts()


# --------------------------------------------------------------------------- #
# session isolation (P0).
# --------------------------------------------------------------------------- #
def test_sessions_are_isolated_in_redis(fake_redis):
    """Two chats of the SAME user run concurrently (CHAT_MAX_CONCURRENT > 1).

    Every store is keyed by session id only; drop the id from a key prefix and
    one chat's posts appear — and get archived — in the other one's window.
    """
    sid_a, sid_b = _sid(), _sid()

    in_progress.add_in_progress_post(sid_a, {"id": "a1", "post": "A"})
    in_progress.add_in_progress_update(sid_a, {"post_id": "a1", "content": "A2"})
    in_progress.add_in_progress_archived_ids(sid_a, ["a-arch"])

    in_progress.add_in_progress_post(sid_b, {"id": "b1", "post": "B"})
    in_progress.add_in_progress_update(sid_b, {"post_id": "b1", "content": "B2"})
    in_progress.add_in_progress_archived_ids(sid_b, ["b-arch"])

    _wipe_local_dicts()

    assert [p["id"] for p in in_progress.get_in_progress_posts(sid_a)] == ["a1"]
    assert [p["id"] for p in in_progress.get_in_progress_posts(sid_b)] == ["b1"]
    assert [u["content"] for u in in_progress.get_in_progress_updates(sid_a)] == ["A2"]
    assert [u["content"] for u in in_progress.get_in_progress_updates(sid_b)] == ["B2"]
    assert in_progress.get_in_progress_archived_ids(sid_a) == {"a-arch"}
    assert in_progress.get_in_progress_archived_ids(sid_b) == {"b-arch"}


def test_sessions_are_isolated_in_the_fallback_dicts():
    """Same isolation, but on the Redis-down path (separate dicts, same keying)."""
    sid_a, sid_b = _sid(), _sid()
    with patch.object(
        in_progress, "get_redis", side_effect=RuntimeError("redis unavailable")
    ):
        try:
            in_progress.add_in_progress_post(sid_a, {"id": "a1", "post": "A"})
            in_progress.add_in_progress_post(sid_b, {"id": "b1", "post": "B"})
            in_progress.add_in_progress_archived_ids(sid_a, ["a-arch"])
            in_progress.add_in_progress_archived_ids(sid_b, ["b-arch"])

            assert [p["id"] for p in in_progress.get_in_progress_posts(sid_a)] == ["a1"]
            assert [p["id"] for p in in_progress.get_in_progress_posts(sid_b)] == ["b1"]
            assert in_progress.get_in_progress_archived_ids(sid_a) == {"a-arch"}
            assert in_progress.get_in_progress_archived_ids(sid_b) == {"b-arch"}

            # Clearing one session must not clear the other.
            in_progress.clear_in_progress_posts(sid_a)
            assert in_progress.get_in_progress_posts(sid_a) == []
            assert [p["id"] for p in in_progress.get_in_progress_posts(sid_b)] == ["b1"]
        finally:
            _wipe_local_dicts()


# --------------------------------------------------------------------------- #
# archived ids come back as `str`, which is what sessions.py compares.
# --------------------------------------------------------------------------- #
def test_archived_ids_are_str_and_compare_to_session_post_ids(fake_redis):
    """``sessions.get_posts_from_state`` does ``post.id not in archived_during_run``.

    ``SessionPost.id`` is a ``str``; the client is built with
    ``decode_responses=True``, so ``smembers`` must yield ``str`` too. A byte-mode
    client here would silently make EVERY membership test false and un-hide
    every post the agent just archived.
    """
    sid = _sid()
    post_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    in_progress.add_in_progress_archived_ids(sid, post_ids)
    _wipe_local_dicts()

    got = in_progress.get_in_progress_archived_ids(sid)
    assert isinstance(got, set)
    assert all(isinstance(i, str) for i in got)
    assert got == set(post_ids)
    assert post_ids[0] in got  # the exact expression sessions.py evaluates
