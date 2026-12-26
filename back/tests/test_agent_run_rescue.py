"""Partial-result rescue for chat runs that die before the post-run merge.

A cancelled / timed-out / crashed run used to be total data loss: every finished
draft lives only as a `_pending_post:*` state delta (not flushed to the DB until
a later node event) plus a Redis mirror that the runner's `finally` deleted
unconditionally — and no node writes a user-facing message on those paths, so the
transcript just stopped mid-turn, leaving the user waiting on a run that had
already been cancelled.

What is pinned here:
  * the drain folds the Redis mirror into `posts` and is idempotent against work
    the normal merge already did (it can and will run over merged state),
  * a post the run itself archived is never resurrected by the drain,
  * the terminal message always exists and names what survived,
  * that message is a real chat bubble to the FE's existing transcript poll,
  * the runner hands the stores to the rescue instead of deleting them.

Redis is `fakeredis`, so the in-progress stores run for real; the ADK session
service is faked.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.agents.tools import in_progress
from app.services import agent_run_rescue
from app.services.agent_runner import (
    RESCUE_CANCELLED,
    RESCUE_FAILED,
    RESCUE_TIMEOUT,
    build_rescue_delta,
    format_rescue_message,
    rescue_incomplete_run,
)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.unit

SID, UID = "sess-rescue", uuid.uuid4()


def a_post(pid: str, **over) -> dict:
    return {
        "id": pid,
        "post": f"body-{pid}",
        "parts": None,
        "is_thread": False,
        "created_at": "2026-01-01T00:00:00",
        "updated_at": "2026-01-01T00:00:00",
        "archived_at": None,
        "model": "sonnet",
        **over,
    }


def drain(state, posts=(), updates=(), archived=()) -> tuple[dict, dict]:
    return build_rescue_delta(state, list(posts), list(updates), set(archived))


@pytest.fixture(autouse=True)
def _redis(fake_redis):  # the in-progress stores run for real against this
    return fake_redis


# --------------------------------------------------------------------------- #
# The drain: finished drafts
# --------------------------------------------------------------------------- #
def test_drafts_that_exist_only_in_the_redis_mirror_are_kept():
    """The whole point. On a cancelled fan-out the DB state has no
    `_pending_post:*` at all — the mirror is the only copy of the finished work,
    and this is the write that turns it into real posts."""
    delta, counts = drain({"posts": [a_post("p0")]}, posts=[a_post("p1"), a_post("p2")])

    assert [p["id"] for p in delta["posts"]] == ["p0", "p1", "p2"]
    assert counts["posts_kept"] == 2


def test_rescue_keeps_batch_ordinals_despite_reverse_keys_and_finish_order():
    state = {
        "posts": [a_post("existing")],
        "_pending_post:a": a_post("third", planned_ordinal=2),
        "_pending_post:b": a_post("first", planned_ordinal=0),
    }
    mirror = [a_post("third", planned_ordinal=2), a_post("second", planned_ordinal=1)]

    delta, counts = drain(state, posts=mirror)

    assert counts["posts_kept"] == 3
    assert [p["id"] for p in delta["posts"]] == [
        "existing", "first", "second", "third",
    ]


def test_a_post_already_merged_is_not_duplicated():
    """Idempotency #1: the run may have reached the merge and died after it, and
    the rescue may itself be retried. Matching on `id` is what stops the board
    filling with copies of the same draft."""
    state = {"posts": [a_post("p1")]}

    delta, counts = drain(state, posts=[a_post("p1")])

    assert counts["posts_kept"] == 0
    assert delta == {}  # nothing changed => nothing written


def test_a_draft_present_in_both_state_and_the_mirror_is_kept_once():
    """The two sources overlap by design (`persist_new_post` writes both), so the
    same post arrives twice on any run that got far enough to flush state."""
    post = a_post("p1")
    state = {"posts": [], "_pending_post:p1": post}

    delta, counts = drain(state, posts=[post])

    assert counts["posts_kept"] == 1
    assert [p["id"] for p in delta["posts"]] == ["p1"]
    # The staged slot must be released or the next turn re-merges it.
    assert delta["_pending_post:p1"] is None
    assert delta["_pending_post_count"] == 0


def test_a_post_the_run_archived_is_not_resurrected():
    """Created and then archived inside the same dead run. The mirror still holds
    the create; replaying it would undo a deletion the user asked for."""
    delta, counts = drain({"posts": []}, posts=[a_post("p1")], archived=["p1"])

    assert counts["posts_kept"] == 0
    assert "posts" not in delta


def test_malformed_mirror_entries_are_skipped():
    """The store is JSON from another process — a truncated entry must not take
    the whole rescue down with it."""
    delta, counts = drain({"posts": []}, posts=[{}, {"id": None}, a_post("p1")])

    assert counts["posts_kept"] == 1
    assert [p["id"] for p in delta["posts"]] == ["p1"]


# --------------------------------------------------------------------------- #
# The drain: edits
# --------------------------------------------------------------------------- #
def test_a_finished_edit_is_applied_with_its_undo_snapshot():
    """Edit history is the user's only undo; a rescued edit must carry the same
    archived copy the normal merge would have written."""
    state = {"posts": [a_post("p1", post="old")]}
    update = {"post_id": "p1", "content": "new", "updated_at": "2026-02-02T00:00:00"}

    delta, counts = drain(state, updates=[update])

    assert counts["updates_applied"] == 1
    assert delta["posts"][0]["post"] == "new"
    assert delta["posts"][0]["updated_at"] == "2026-02-02T00:00:00"
    snapshot = delta["archived_posts"][0]
    assert (snapshot["post"], snapshot["original_post_id"]) == ("old", "p1")
    assert snapshot["id"] != "p1"


def test_rescued_changed_edit_persists_new_explicit_post_limit():
    state = {"posts": [a_post("p1", post="old", requested_char_limit=300)]}
    update = {"post_id": "p1", "content": "new", "requested_char_limit": 400}

    delta, counts = drain(state, updates=[update])

    assert counts["updates_applied"] == 1
    assert delta["posts"][0]["requested_char_limit"] == 400


def test_rescued_limit_only_edit_persists_without_duplicate_history():
    post = a_post("p1", post="same text", requested_char_limit=300)
    update = {"post_id": "p1", "content": "same text", "requested_char_limit": 400}

    delta, counts = drain({"posts": [post]}, updates=[update])

    assert counts["updates_applied"] == 1
    assert delta["posts"][0]["requested_char_limit"] == 400
    assert delta["archived_posts"] == []

    repeat_delta, repeat_counts = drain({"posts": delta["posts"]}, updates=[update])
    assert repeat_counts["updates_applied"] == 0
    assert repeat_delta == {}


def test_rescued_platform_only_edit_persists_without_duplicate_history():
    post = a_post("p1", post="same text")
    update = {"post_id": "p1", "content": "same text", "content_platform": "bluesky"}
    delta, counts = drain({"posts": [post]}, updates=[update])
    assert counts["updates_applied"] == 1
    assert delta["posts"][0]["content_platform"] == "bluesky"
    assert delta["archived_posts"] == []


def test_an_edit_already_applied_is_not_reapplied():
    """Idempotency #2: re-applying would archive a *second* identical snapshot and
    pollute the version history of a post that never changed."""
    state = {"posts": [a_post("p1", post="new")]}

    delta, counts = drain(state, updates=[{"post_id": "p1", "content": "new"}])

    assert counts["updates_applied"] == 0
    assert delta == {}


def test_a_thread_edit_recomputes_the_thread_flag():
    """`is_thread` decides single-post vs multi-part publishing on X/Threads."""
    state = {"posts": [a_post("p1", parts=["old"], is_thread=False)]}
    update = {"post_id": "p1", "content": "a", "parts": ["a", "b", "c"]}

    delta, counts = drain(state, updates=[update])

    merged = delta["posts"][0]
    assert (merged["parts"], merged["is_thread"]) == (["a", "b", "c"], True)
    assert counts["updates_applied"] == 1


def test_an_edit_targeting_a_missing_post_clears_its_slot_without_writing():
    """Same drop the normal merge does — but the staged key must still be released."""
    state = {"posts": [a_post("p1")], "_pending_update:ghost": {"post_id": "ghost", "content": "x"}}

    delta, counts = drain(state)

    assert counts["updates_applied"] == 0
    assert delta["_pending_update:ghost"] is None
    assert delta["_has_pending_update"] is False
    assert "posts" not in delta


# --------------------------------------------------------------------------- #
# The drain: archives and selection
# --------------------------------------------------------------------------- #
def test_posts_the_run_archived_move_to_the_archive():
    """The GET endpoint already hid these ids for the duration of the run; leaving
    them active would make them pop back into the board when the store expires."""
    state = {"posts": [a_post("p1"), a_post("p2")], "archived_posts": []}

    delta, counts = drain(state, posts=[a_post("p3")], archived=["p1"])

    assert [p["id"] for p in delta["posts"]] == ["p2", "p3"]
    assert [p["id"] for p in delta["archived_posts"]] == ["p1"]
    assert delta["archived_posts"][0]["archived_at"] is not None
    assert counts["posts_archived"] == 1


def test_an_archive_that_already_landed_is_a_no_op():
    """Idempotency #3: once the post has left `posts` there is nothing to move,
    so a second rescue cannot archive it twice."""
    state = {"posts": [a_post("p2")], "archived_posts": [a_post("p1", archived_at="x")]}

    delta, counts = drain(state, archived=["p1"])

    assert counts["posts_archived"] == 0
    assert delta == {}


def test_the_rescued_replacement_takes_an_emptied_selection_slot():
    """`archive_all_posts` + regenerate clears the selection and asks the merge to
    promote the replacement. On a dead run nothing else ever does it."""
    state = {"posts": [], "selected_post_id": None, "_selection_replace_pending": True}
    new = a_post("new", created_at="2026-02-01T00:00:00")

    delta, _ = drain(state, posts=[new])

    assert delta["selected_post_id"] == "new"
    assert delta["_selection_replace_pending"] is False


def test_several_rescued_drafts_take_no_selection():
    """Several new posts are new, none selected (only one replacement takes the slot)."""
    state = {"posts": [], "selected_post_id": None, "_selection_replace_pending": True}
    old = a_post("old", created_at="2026-01-01T00:00:00")
    new = a_post("new", created_at="2026-02-01T00:00:00")

    delta, _ = drain(state, posts=[old, new])

    assert delta["selected_post_id"] is None
    assert delta["_selection_replace_pending"] is False


def test_rescued_drafts_end_a_one_post_boards_hidden_selection():
    """The board grows from one post to several, so its old selection goes."""
    state = {"posts": [a_post("p1")], "selected_post_id": "p1"}

    delta, _ = drain(state, posts=[a_post("n1"), a_post("n2")])

    assert delta["selected_post_id"] is None
    assert delta["selected_post_ids"] == []


def test_a_selection_this_rescue_archived_is_cleared():
    """A selected_post_id pointing into the archive makes every later turn act on
    a post that is not on the board."""
    state = {"posts": [a_post("p1")], "selected_post_id": "p1"}

    delta, _ = drain(state, archived=["p1"])

    assert delta["selected_post_id"] is None


def test_a_fully_merged_state_produces_nothing_to_write():
    """The rescue runs on paths where the merge may already have completed; it has
    to be safe to call unconditionally."""
    state = {
        "posts": [a_post("p1")],
        "archived_posts": [],
        "_pending_post:p1": None,
        "_has_pending_update": False,
        "_selection_replace_pending": False,
        "selected_post_id": "p1",
    }

    delta, counts = drain(state)

    assert delta == {}
    assert counts == {"posts_kept": 0, "updates_applied": 0, "posts_archived": 0, "posts_edited": []}


# --------------------------------------------------------------------------- #
# The terminal message
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("reason", [RESCUE_CANCELLED, RESCUE_TIMEOUT, RESCUE_FAILED])
def test_every_ending_produces_a_non_empty_message(reason):
    """"The transcript just stops" is the failure being fixed — there is no branch
    that may return nothing."""
    assert format_rescue_message(reason, {}).strip()


def test_the_message_names_how_many_drafts_survived():
    """The user has to know the work is on the board, or they retype the request."""
    text = format_rescue_message(RESCUE_CANCELLED, {"posts_kept": 3})
    assert "3 posts" in text and "kept" in text
    assert "Nothing had been generated" not in text


def test_a_single_survivor_reads_as_singular():
    text = format_rescue_message(RESCUE_TIMEOUT, {"posts_kept": 1})
    assert "1 post that was already finished has been kept" in text


def test_an_empty_run_says_plainly_that_nothing_was_saved():
    text = format_rescue_message(RESCUE_FAILED, {"posts_kept": 0})
    assert "Nothing had been generated yet" in text


def test_cancelling_does_not_tell_the_user_to_try_again():
    """They pressed stop on purpose; a retry nudge reads as the app ignoring them."""
    assert "try again" not in format_rescue_message(RESCUE_CANCELLED, {}).lower()
    assert "try again" in format_rescue_message(RESCUE_TIMEOUT, {}).lower()


def test_the_message_reports_archived_posts_so_the_board_change_is_explained():
    text = format_rescue_message(RESCUE_FAILED, {"posts_kept": 1, "posts_archived": 2})
    assert "2 earlier posts" in text and "archive" in text


# --------------------------------------------------------------------------- #
# rescue_incomplete_run: the write, the ordering, the cleanup
# --------------------------------------------------------------------------- #
class FakeService:
    """ADK session service stand-in returning one scripted state."""

    def __init__(self, state):
        self.state = state

    async def get_session(self, *, app_name, user_id, session_id, config=None):
        return None if self.state is None else SimpleNamespace(state=self.state)


@pytest.fixture()
def appended(monkeypatch):
    """Capture what `rescue_incomplete_run` writes to the session."""
    calls: list[dict] = []

    async def _append(user_id, session_id, text, state_delta=None, **_kw):
        calls.append({"user_id": user_id, "session_id": session_id,
                      "text": text, "delta": state_delta})
        return True

    monkeypatch.setattr(agent_run_rescue, "append_assistant_message", _append)
    return calls


async def test_the_rescue_writes_the_drafts_and_the_message_in_one_event(monkeypatch, appended):
    """One append carries both: a second write would be a second chance to lose
    half of it, and would render as two bubbles."""
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService({"posts": []}))
    in_progress.add_in_progress_post(SID, a_post("p1"))
    in_progress.add_in_progress_post(SID, a_post("p2"))

    result = await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert len(appended) == 1
    assert [p["id"] for p in appended[0]["delta"]["posts"]] == ["p1", "p2"]
    assert "2 posts" in appended[0]["text"]
    assert result["counts"]["posts_kept"] == 2


async def test_a_stopped_chat_v2_turn_keeps_its_setup_change_undoable(monkeypatch, appended):
    """A Stop after a settings action of a chat v2 batch: that change is the turn's undo record,
    the executor's ledger folded in; a post no longer on the board is left out."""
    from app.agents.graph.agent_v2.executor import LEDGER_KEY
    from app.agents.shared.constants import TURN_RECORD_KEY
    from app.agents.tools.post_undo import LAST_CHANGE_KEY

    row = {"post_id": "p1", "before": {"community_id": None}, "cancelled": []}
    state = {"posts": [{"id": "p1"}], TURN_RECORD_KEY: {"task_id": "t1"},
             LEDGER_KEY: {"turn": "t1", "done": {"1": {"ok": True}},
                          "setup": [row, {**row, "post_id": "gone"}]}}
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(state))

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert appended[0]["delta"][LAST_CHANGE_KEY] == {"added": [], "edited": [], "removed": [], "setup": [row]}


async def test_the_mirror_is_dropped_only_after_the_write_lands(monkeypatch, appended):
    """Leaving it would double-show the posts in the live view; dropping it first
    would lose them if the write failed."""
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService({"posts": []}))
    in_progress.add_in_progress_post(SID, a_post("p1"))
    in_progress.add_in_progress_update(SID, {"post_id": "p1", "content": "x"})
    in_progress.add_in_progress_archived_ids(SID, ["p9"])

    await rescue_incomplete_run(SID, UID, RESCUE_FAILED)

    assert in_progress.get_in_progress_posts(SID) == []
    assert in_progress.get_in_progress_updates(SID) == []
    assert in_progress.get_in_progress_archived_ids(SID) == set()


async def test_a_failed_write_keeps_the_drafts_visible_instead_of_deleting_them(monkeypatch):
    """If the append explodes, the session view still merges the store, so the user
    can at least read and copy the drafts until the TTL expires. Clearing here
    would reproduce the exact bug this file exists for."""
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService({"posts": []}))

    async def _boom(*_a, **_kw):
        raise RuntimeError("db gone")

    monkeypatch.setattr(agent_run_rescue, "append_assistant_message", _boom)
    in_progress.add_in_progress_post(SID, a_post("p1"))

    with pytest.raises(RuntimeError):
        await rescue_incomplete_run(SID, UID, RESCUE_FAILED)

    assert [p["id"] for p in in_progress.get_in_progress_posts(SID)] == ["p1"]


async def test_the_rescue_writes_through_a_busy_flag_without_clearing_it(
    monkeypatch, appended, fake_redis
):
    """The rescue must land its message even with the flag set — and must not
    clear it.

    It used to clear the flag unconditionally, on the theory that a killed worker
    leaves one behind. But cancellation is fast: by the time a revoked run's
    rescue runs, the user's REPLACEMENT run may already own that flag, and
    clearing it sent every inline edit during that run down the direct-append
    path the flag exists to prevent. The clear was never needed anyway —
    `append_assistant_message` bypasses the busy queue by design, because a
    queued entry is a bare state dict that cannot carry message text.
    """
    from app.services.adk_session import _busy_key, mark_session_busy

    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService({"posts": []}))
    mark_session_busy(SID, "the-replacement-run")

    await rescue_incomplete_run(SID, UID, RESCUE_TIMEOUT)

    assert len(appended) == 1
    assert fake_redis.get(_busy_key(SID)) == "the-replacement-run"


async def test_a_session_deleted_mid_run_is_not_written_to(monkeypatch, appended):
    """Nothing to attach the message to; the mirror is dropped so it cannot leak
    into a recreated session with the same id."""
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(None))
    in_progress.add_in_progress_post(SID, a_post("p1"))

    result = await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert appended == [] and result["rescued"] is False
    assert in_progress.get_in_progress_posts(SID) == []


# --------------------------------------------------------------------------- #
# the user's message survives a run that died before the runner
# wrote it, and a failure is worded once, from its code
# --------------------------------------------------------------------------- #
class TurnService:
    """State, plus the events since a `after_timestamp` read (what the restore asks)."""

    def __init__(self, state, events=()):
        self.state, self.events, self.after = state, list(events), []

    async def get_session(self, *, app_name, user_id, session_id, config=None):
        after = getattr(config, "after_timestamp", None)
        if after is None:
            return SimpleNamespace(state=self.state)
        self.after.append(after)
        return SimpleNamespace(state=self.state, events=[e for e in self.events if e.timestamp >= after])


@pytest.fixture()
def written(monkeypatch):
    """Both writes, in order: the restored user message and the closing line."""
    order: list[tuple[str, str]] = []

    async def _user(user_id, session_id, text, state_delta=None, timestamp=None, **_kw):
        order.append(("user", text))
        sent_at.append(timestamp)
        return True

    async def _closing(user_id, session_id, text, state_delta=None, **_kw):
        order.append(("agent", text))
        return True

    monkeypatch.setattr(agent_run_rescue, "append_user_message", _user)
    monkeypatch.setattr(agent_run_rescue, "append_assistant_message", _closing)
    sent_at.clear()
    return order


sent_at: list[float | None] = []


TURN = {"_turn": {"message": "write three posts about tea", "started_at": 1000.0}}


async def test_a_run_stopped_before_the_runner_started_keeps_the_users_message(monkeypatch, written):
    """Stop in the first seconds: the worker was still starting, so ADK never wrote
    the message. It comes back from the turn record, ABOVE the closing line."""
    service = TurnService(dict(TURN), events=[SimpleNamespace(author="postory_root", timestamp=1000.1)])
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert written[0] == ("user", "write three posts about tea")
    assert written[1][0] == "agent" and written[1][1].startswith("Stopped.")
    assert service.after == [1000.0]
    assert sent_at == [1000.0]  # dated when it was sent, not at the Stop


async def test_a_message_the_runner_already_wrote_is_not_written_twice(monkeypatch, written):
    service = TurnService(dict(TURN), events=[SimpleNamespace(author="user", timestamp=1002.0)])
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_FAILED)

    assert [kind for kind, _ in written] == ["agent"]


async def test_a_session_from_before_the_turn_record_is_left_as_it_was(monkeypatch, written):
    service = TurnService({"posts": []})
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert [kind for kind, _ in written] == ["agent"] and service.after == []


async def test_a_first_turn_stopped_before_routing_closes_in_the_uis_language(monkeypatch, written):
    """No reply language yet: the uk UI reads the Ukrainian line."""
    service = TurnService({**TURN, "_ui_locale": "uk"})
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert written[-1][1].startswith("Генерацію зупинено.")


@pytest.mark.parametrize("state,headline", [
    # An English command from the uk UI left the reply language
    # English; the uk UI still reads the Ukrainian line.
    ({"_ui_locale": "uk", "_reply_language": "English"}, "Сталася помилка"),
    ({"_ui_locale": "en", "_reply_language": "Ukrainian"}, "Сталася помилка"),
    ({"_ui_locale": "en", "_reply_language": "English"}, "Something went wrong"),
    ({"_reply_language": "English"}, "Something went wrong"),
])
async def test_the_closing_line_is_ukrainian_on_the_uk_ui_or_a_ukrainian_reply(
    monkeypatch, written, state, headline,
):
    service = TurnService({**TURN, **state})
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_FAILED)

    assert written[-1][1].startswith(headline)


# A kept reply language other than English or Ukrainian gets
# the English line translated (localize_reply: best-effort; no real model here).
@pytest.fixture()
def translator(monkeypatch):
    from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

    script = SimpleNamespace(reply="Execução cancelada. Nada foi gerado ainda, então nada foi salvo.", raises=None)

    def answer(call):
        if script.raises:
            raise script.raises
        return script.reply

    script.calls = install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient(answer, repeat_last=True)
    ).calls
    return script


async def test_the_closing_line_follows_another_kept_reply_language(monkeypatch, written, translator):
    service = TurnService({**TURN, "_ui_locale": "pt", "_reply_language": "Portuguese"})
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    result = await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert written[-1][1] == translator.reply == result["message"]
    assert len(translator.calls) == 1
    assert "Portuguese" in translator.calls[0].prompt
    assert "Nothing had been generated yet" in translator.calls[0].prompt


async def test_a_failed_translation_keeps_the_english_line(monkeypatch, written, translator):
    from app.services.llm import LLMUnavailableError

    translator.raises = LLMUnavailableError("down")
    service = TurnService({**TURN, "_reply_language": "Portuguese"})
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert written[-1][1].startswith("Stopped.")


@pytest.mark.parametrize("state,headline", [
    ({"_reply_language": "English"}, "Stopped."),
    ({"_reply_language": "Ukrainian"}, "Генерацію зупинено."),
    ({"_ui_locale": "uk", "_reply_language": "Portuguese"}, "Генерацію зупинено."),
    ({}, "Stopped."),
])
async def test_english_and_ukrainian_lines_make_no_model_call(monkeypatch, written, translator, state, headline):
    service = TurnService({**TURN, **state})
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert written[-1][1].startswith(headline) and translator.calls == []


async def test_a_language_the_caller_names_is_not_translated(monkeypatch, written, translator):
    service = TurnService({**TURN, "_reply_language": "Portuguese"})
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: service)

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED, language="en")

    assert written[-1][1].startswith("Stopped.") and translator.calls == []


def test_a_failure_code_never_rewords_a_stop():
    assert format_rescue_message(RESCUE_CANCELLED, {}, "en", "service_unavailable") == (
        format_rescue_message(RESCUE_CANCELLED, {}, "en")
    )


# --------------------------------------------------------------------------- #
# The message really renders in the transcript the FE polls
# --------------------------------------------------------------------------- #
async def test_the_appended_event_renders_as_an_assistant_bubble(monkeypatch):
    """End of the chain: `append_assistant_message` builds an ADK event, and the
    session transcript endpoint (already polled every 2s by the FE) has to turn it
    into a chat message. Authoring it as internal plumbing, or omitting the
    content, would make the rescue invisible — the user would still see silence.
    """
    from app.api.routes.sessions import _parse_events_to_messages
    from app.schemas.session import MessageType
    from app.services import adk_session

    captured: list = []

    class _Svc:
        async def get_session(self, *, app_name, user_id, session_id, config=None):
            return SimpleNamespace(state={})

        async def append_event(self, session, event):
            captured.append(event)

    monkeypatch.setattr(adk_session, "get_session_service", lambda: _Svc())

    ok = await adk_session.append_assistant_message(
        UID, SID, "Stopped. The 2 posts ... have been kept.", {"posts": []}
    )

    assert ok is True
    event = captured[0]
    assert event.actions.state_delta == {"posts": []}

    messages, _ = _parse_events_to_messages([event])
    assert [m.type for m in messages] == [MessageType.agent]
    assert messages[0].content.startswith("Stopped.")


async def test_a_missing_session_reports_failure_instead_of_raising(monkeypatch):
    """The caller is already handling a failure; this one must not mask it."""
    from app.services import adk_session

    class _Svc:
        async def get_session(self, **_kw):
            return None

    monkeypatch.setattr(adk_session, "get_session_service", lambda: _Svc())

    assert await adk_session.append_assistant_message(UID, SID, "hi") is False


# --------------------------------------------------------------------------- #
# a Stop after the image model got the turn's skills (the image kept and
# charged) keeps the turn's skills-used entry: state never flushed it, the mirror does
# --------------------------------------------------------------------------- #
QUOTE_CARD = {"id": "s-quote", "slug": "quote-card", "name": "Quote card", "kind": "image",
              "instructions": "4:5 quote card", "auto": False}


def _record_in_dead_run(monkeypatch, task_id: str) -> None:
    """``record_used`` as the draw's cancel branch calls it: the entry lives only in the
    run's in-memory state (and the mirror)."""
    from app.agents.shared import turn_skills
    from app.services import skills

    monkeypatch.setattr(skills, "mark_used", lambda db, ids: None)
    state = {"_session_id": SID, "_turn": {"task_id": task_id},
             turn_skills.ACTIVE_SKILLS_KEY: [QUOTE_CARD]}
    turn_skills.record_used(state, turn_skills.IMAGE_KINDS)


async def test_a_stopped_turns_applied_skills_ride_on_the_closing_line(monkeypatch, appended):
    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY

    earlier = {"turn_id": "t-0", "skills": [{"id": "s-hook", "slug": "hook", "name": "Hook", "auto": False}]}
    stored = {"posts": [], "_turn": {"task_id": "t-1"}, SKILLS_USED_LOG_KEY: [earlier]}
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(stored))
    _record_in_dead_run(monkeypatch, "t-1")

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    log = appended[0]["delta"][SKILLS_USED_LOG_KEY]
    assert log[0] == earlier
    assert log[1]["turn_id"] == "t-1" and [s["slug"] for s in log[1]["skills"]] == ["quote-card"]
    assert appended[0]["delta"]["_reply_meta"] == {"turn_id": "t-1"}
    assert in_progress.get_in_progress_skills(SID) is None


async def test_a_failed_turn_that_made_nothing_names_no_skill(monkeypatch, appended):
    """"Skill /money-mistake" under "Something went wrong… Nothing had been generated"."""
    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY

    earlier = {"turn_id": "t-0", "skills": [{"id": "s-hook", "slug": "hook", "name": "Hook", "auto": False}]}
    flushed = {"turn_id": "t-1", "skills": [{"id": "s-m", "slug": "money", "name": "Money", "auto": True}]}
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(
        {"posts": [], "_turn": {"task_id": "t-1"}, SKILLS_USED_LOG_KEY: [earlier, flushed]}))
    _record_in_dead_run(monkeypatch, "t-1")

    await rescue_incomplete_run(SID, UID, RESCUE_FAILED)

    assert appended[0]["delta"][SKILLS_USED_LOG_KEY] == [earlier]


async def test_a_stopped_turn_on_a_one_off_model_hands_the_chat_its_own_back(monkeypatch, appended):
    own = {"slug": "chatgpt", "name": "ChatGPT", "picked": True}
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(
        {"posts": [], "_turn": {"task_id": "t-1"}, "models": {"slug": "grok", "name": "Grok"},
         "_models_before_one_off": own}))

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert appended[0]["delta"]["models"] == own and appended[0]["delta"]["_models_before_one_off"] is None


async def test_a_stop_mid_action_drops_what_its_words_named(monkeypatch, appended):
    """The chat's own model and post type were never swapped; only the action's key goes."""
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(
        {"posts": [], "_turn": {"task_id": "t-1"}, "models": {"slug": "sonnet"}, "post_type": {"slug": "thread"},
         "_v2_action_settings": {"model": "grok", "post_type": "one_liner"}}))

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    delta = appended[0]["delta"]
    assert delta["_v2_action_settings"] is None and "models" not in delta and "post_type" not in delta


async def test_another_turns_mirrored_skills_never_reach_the_closing_line(monkeypatch, appended):
    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY

    monkeypatch.setattr(agent_run_rescue, "get_session_service",
                        lambda: FakeService({"posts": [], "_turn": {"task_id": "t-2"}}))
    _record_in_dead_run(monkeypatch, "t-1")

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert SKILLS_USED_LOG_KEY not in appended[0]["delta"]


async def test_an_entry_the_run_already_flushed_is_not_rewritten(monkeypatch, appended):
    from app.agents.shared.turn_skills import SKILLS_USED_LOG_KEY

    _record_in_dead_run(monkeypatch, "t-1")
    flushed = in_progress.get_in_progress_skills(SID)
    monkeypatch.setattr(agent_run_rescue, "get_session_service",
                        lambda: FakeService({"posts": [], "_turn": {"task_id": "t-1"}, SKILLS_USED_LOG_KEY: [flushed]}))

    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)

    assert SKILLS_USED_LOG_KEY not in appended[0]["delta"]


# --------------------------------------------------------------------------- #
# fix round 2: an older cancelled turn closed after a newer one ran
# --------------------------------------------------------------------------- #
NEWER = {"_turn": {"message": "B: write about coffee", "started_at": 2000.0, "task_id": "B"},
         "posts": [{"id": "pB"}]}


@pytest.fixture()
def calls(monkeypatch):
    out: list[tuple] = []

    async def _user(user_id, session_id, text, state_delta=None, timestamp=None, **kw):
        out.append(("user", text, timestamp, kw.get("once"), state_delta))
        return True

    async def _closing(user_id, session_id, text, state_delta=None, **kw):
        out.append(("agent", text, kw.get("timestamp"), kw.get("once"), state_delta))
        return True

    monkeypatch.setattr(agent_run_rescue, "append_user_message", _user)
    monkeypatch.setattr(agent_run_rescue, "append_assistant_message", _closing)
    return out


async def test_an_older_cancelled_turn_closed_late_restores_its_own_message_and_leaves_the_newer_alone(
        monkeypatch, calls):
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: TurnService(dict(NEWER)))
    in_progress.add_in_progress_post(SID, a_post("pB-progress"))  # the newer turn's

    result = await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED, task_id="A",
                                         own_turn={"message": "A: write about tea", "sent_at": 1000.0})

    user, closing = calls
    assert user[:4] == ("user", "A: write about tea", 1000.0, ("_restored_turn", "A"))
    assert closing[0] == "agent" and closing[1].startswith("Stopped.")
    assert closing[2] > 1000.0 and closing[3] == ("_rescued_turn", "A")
    # Bound to A; no posts, nothing of B's.
    assert closing[4] == {"_reply_meta": {"turn_id": "A"}, "_rescued_turn": "A"}
    assert [p["id"] for p in in_progress.read_in_progress(SID)[0]] == ["pB-progress"]  # untouched
    assert result["superseded"] and result["photos_read"] is False


async def test_an_older_turn_with_no_message_of_its_own_writes_nothing(monkeypatch, calls):
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: TurnService(dict(NEWER)))
    result = await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED, task_id="A", own_turn={"message": ""})
    assert calls == [] and result["rescued"] is False


async def test_the_turns_own_rescue_restores_its_message_once_per_task(monkeypatch, calls):
    own = {"_turn": {"message": "A: write about tea", "started_at": 1000.0, "task_id": "A"}}
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: TurnService(own))
    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED, task_id="A")
    assert calls[0][3] == ("_restored_turn", "A") and calls[1][3] == ("_rescued_turn", "A")


# --------------------------------------------------------------------------- #
# What a died turn had already saved
# --------------------------------------------------------------------------- #
def test_an_edit_already_on_the_board_is_named_by_its_number_and_writes_nothing():
    """A thread edit writes the board itself before the turn dies: the rescue reapplies nothing, but it was saved."""
    state = {"posts": [a_post("p1"), a_post("p2", post="new", parts=["a", "new"])]}

    delta, counts = drain(state, updates=[{"post_id": "p2", "content": "new", "parts": ["a", "new"]}])

    assert delta == {} and counts["updates_applied"] == 0
    assert counts["posts_edited"] == [2]


def test_the_line_names_the_saved_edits_and_drafts_instead_of_nothing_saved():
    text = format_rescue_message(RESCUE_FAILED, {"posts_edited": [2]})
    assert "Your edit to post 2 is saved." in text and "Nothing had been generated" not in text
    text = format_rescue_message(RESCUE_FAILED, {"posts_edited": [1, 2, 3], "drafts_saved": [4]})
    assert "Your edits to posts 1–3 are saved." in text and "Post 4 is saved to your drafts." in text
    uk = format_rescue_message(RESCUE_FAILED, {"posts_edited": [2]}, "uk")
    assert "Правку допису 2 збережено." in uk and "Нічого ще не було створено" not in uk


async def test_a_turn_that_died_after_a_thread_edit_says_the_edit_is_saved(monkeypatch, appended):
    """V1: "reword part 2" saved part 2, then the turn crashed; the closing line said nothing was saved."""
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(
        {"posts": [a_post("p1", post="one", parts=["one", "two (reworded)"], is_thread=True)],
         "_turn": {"task_id": "t-1"}}))
    in_progress.add_in_progress_update(SID, {"post_id": "p1", "content": "one", "parts": ["one", "two (reworded)"]})

    result = await rescue_incomplete_run(SID, UID, RESCUE_FAILED)

    assert "Your edit to post 1 is saved." in appended[0]["text"]
    assert "Nothing had been generated" not in appended[0]["text"]
    assert result["counts"]["posts_edited"] == [1]
    assert "posts" not in (appended[0]["delta"] or {})  # nothing rewritten


async def test_a_generation_turns_line_says_what_its_receipts_say(monkeypatch, appended):
    """A generation's answer and bill read its receipts; the rescue's line names the same posts, not the board's."""
    from app.services import post_generation_receipts

    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(
        {"posts": [a_post("p1", saved_draft_id="d1"), a_post("p2", post="new", saved_draft_id="d2"),
                   a_post("p3", post="mine", saved_draft_id="d3")],
         "_turn": {"task_id": "t-1", "mcp_run": True, "generation_id": "g-1"}}))
    monkeypatch.setattr(post_generation_receipts, "made", lambda gid: {"d1": "created", "d2": "updated"})
    # p3 matches an update too, but no receipt of this generation holds it.
    in_progress.add_in_progress_update(SID, {"post_id": "p3", "content": "mine"})

    result = await rescue_incomplete_run(SID, UID, RESCUE_FAILED)

    text = appended[0]["text"]
    assert "Post 1 is saved to your drafts." in text and "Your edit to post 2 is saved." in text
    assert "post 3" not in text and "Nothing had been generated" not in text
    assert (result["counts"]["posts_edited"], result["counts"]["drafts_saved"]) == ([2], [1])


async def test_subscription_failure_is_persisted_on_draw_closings_and_never_translated(monkeypatch, appended):
    from app.agents.graph.pipeline.image_draw import closing_message
    IMAGE_MODEL_ID = "codex-subscription-image"

    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService({"posts": []}))
    fact = {"provider": "codex", "code": "logged_out", "resets_at": None}
    card = {"model": IMAGE_MODEL_ID, "generation": {"status": "running"}}
    async def draws(user_id, state, delta, closing):
        card["closing"] = closing
        return closing_message(closing, [card])
    async def no_translation(*a, **k):
        raise AssertionError("a subscription refusal must not call a model to translate")
    monkeypatch.setattr(agent_run_rescue, "_rescue_draws", draws)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", no_translation)
    result = await rescue_incomplete_run(SID, UID, RESCUE_FAILED, failure="subscription_logged_out",
                                        subscription_failure=fact)
    assert card["closing"]["subscription_failure"] == fact
    assert "Your Codex subscription isn't logged in." in result["message"]
    assert "Connect your account under Settings → General or in the model menu" in result["message"]
    assert appended[-1]["text"] == result["message"]
    # The GET/poll reconstruction reads saved structure, after the job finishes too.
    card["generation"] = {"status": "failed", "error_code": "cancelled"}
    assert "Your Codex subscription isn't logged in." in closing_message(card["closing"], [card])


async def test_already_rescued_old_task_reads_its_checkpoint_and_never_the_new_tasks_photos(monkeypatch, appended):
    from app.services import turn_queue
    from app.services.task_redis import get_redis
    from app.services.turn_subscription import checkpoint

    turn_queue.enqueue(turn_queue.make_payload('old-task', SID, str(UID), 'old', 'codex-subscription'))
    get_redis().set(f'task:session:{SID}', 'old-task')
    assert turn_queue.claim_start('old-task', SID, 'worker') == 'claimed'
    facts = {'task_id': 'old-task', 'sequence': 1, 'model_slug': 'codex-subscription',
             'chat_provider': 'codex', 'calls': {'opaque': 1}}
    assert checkpoint(facts, str(UID), SID)
    state = {'_turn': {'task_id': 'new-task'}, agent_run_rescue.RESCUED_TURN_KEY: 'old-task',
             'models': {'slug': 'sonnet'}, '_photos_read': {'turn': 'new-task'},
             '_turn_charges': {'photo:new': {'part': 'photos'}}}
    monkeypatch.setattr(agent_run_rescue, 'get_session_service', lambda: FakeService(state))
    result = await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED, task_id='old-task')
    assert result['already'] and result['photos_read'] == 0 and result['photo_acts'] == {}
    assert result['billing'] == facts
    assert appended == []


async def test_disabled_subscription_closing_keeps_settings_line_without_any_model(monkeypatch, appended):
    from app.services.llm import local_ai
    from app.services.llm.local_ai_access import permissions
    line = 'Enable this subscription in Settings > General before using it.'
    monkeypatch.setattr(agent_run_rescue, 'get_session_service', lambda: FakeService({'posts': []}))
    async def no_model(*args, **kwargs):
        pytest.fail('A disabled subscription refusal must not call a paid localization/helper model')
    monkeypatch.setattr('app.agents.graph.reply_language.localize_reply', no_model)
    monkeypatch.setattr('app.services.llm.client.LLMClient.complete_result', no_model)
    with permissions({}):
        result = await rescue_incomplete_run(SID, UID, RESCUE_FAILED,
                                             failure=local_ai.SourceValidationError.code, failure_line=line)
    assert line in result['message'] and line in appended[-1]['text']


@pytest.mark.parametrize('case', [
    'early_stop', 'missing_claim', 'orphan', 'disabled', 'package_absent',
    'saved_chat_provider',
])
async def test_subscription_rescue_without_viable_source_never_localizes_through_api(
    monkeypatch, appended, _no_unmocked_http, case,
):
    from contextlib import ExitStack

    from app.services.llm import local_ai, local_ai_access
    from tests.support.local_ai_bridge import turn_on

    # Match the booted worker: initialize the shared executor while consent is off,
    # before measuring this rescue's provider/model operations.
    with local_ai_access.permissions({}):
        __import__('app.agents.graph.agent_v2.executor')
    bridge = turn_on(monkeypatch, _no_unmocked_http)
    state = {'posts': [], 'models': {'slug': 'claude-subscription'},
             '_reply_language': 'Portuguese', '_turn': {'task_id': 'dead-turn'}}
    if case.startswith('saved_'):
        # A restored model cannot erase the source of the interrupted turn's output.
        state['models'] = {'slug': 'sonnet'}
        state['_turn_billing'] = {'task_id': 'dead-turn', 'model_slug': 'sonnet',
                                 'chat_provider': 'claude'}
    monkeypatch.setattr(agent_run_rescue, 'get_session_service', lambda: FakeService(state))

    async def no_model(*args, **kwargs):
        pytest.fail('Uninitialized/disabled subscription rescue must not attempt paid localization')

    monkeypatch.setattr('app.agents.graph.reply_language.localize_reply', no_model)
    monkeypatch.setattr('app.services.llm.client.LLMClient.complete_result', no_model)
    with ExitStack() as scopes:
        if case in ('early_stop', 'disabled', 'package_absent'):
            scopes.enter_context(local_ai.turn())
            if case != 'early_stop':
                local_ai.rebind(state)
            else:
                assert local_ai.act_engine() is None  # Stop before child bind_history.
        if case in ('disabled', 'package_absent'):
            if case == 'disabled':
                scopes.enter_context(local_ai_access.permissions({}))
            else:
                monkeypatch.setattr(local_ai_access, 'available', lambda: False)

            def no_adapter(*args, **kwargs):
                pytest.fail('Disabled/absent subscription rescue must not load optional runtime')

            monkeypatch.setattr(local_ai, '_module', no_adapter)
        result = await rescue_incomplete_run(
            SID, UID, RESCUE_CANCELLED,
            task_id=None if case == 'orphan' else 'dead-turn',
        )

    assert result['message'].startswith('Stopped.')
    assert appended[-1]['text'] == result['message']
    assert result['billing']['chat_provider'] == 'claude'
    assert bridge.requests == []


@pytest.mark.parametrize('case', ['api', 'initialized_subscription', 'paid_chat', 'api_with_subscription_calls'])
async def test_rescue_localization_preserves_api_and_initialized_subscription_contexts(
    monkeypatch, appended, _no_unmocked_http, case,
):
    from app.services.llm import local_ai
    from tests.support.local_ai_bridge import turn_on

    bridge = turn_on(monkeypatch, _no_unmocked_http)
    subscription = case == 'initialized_subscription'
    state = {'posts': [], 'models': {'slug': 'claude-subscription' if subscription else 'sonnet'},
             '_reply_language': 'Portuguese', '_turn': {'task_id': 'dead-turn'}}
    if case in ('paid_chat', 'api_with_subscription_calls'):
        state['_turn_billing'] = {'task_id': 'dead-turn', 'model_slug': 'claude-subscription',
                                 'chat_provider': 'claude', 'paid_chat': True,
                                 'call_providers': {'claude': {'opaque-model': 1}}}
        if case == 'api_with_subscription_calls':
            state['_turn_billing'].update(model_slug='sonnet', chat_provider=None, paid_chat=False)
    monkeypatch.setattr(agent_run_rescue, 'get_session_service', lambda: FakeService(state))
    calls = []

    async def localized(saved, message):
        assert saved == state
        assert local_ai.act_engine() == ('claude' if subscription else None)
        if subscription:
            from local_ai import runtime

            runtime._answered('claude', 'rescued-helper', 'localization proof')
        calls.append(message)
        return 'Execução cancelada.'

    async def no_model(*args, **kwargs):
        pytest.fail('Regression tests must not make live model calls')

    async def no_state_write(*args, **kwargs):
        pass

    monkeypatch.setattr('app.agents.graph.reply_language.localize_reply', localized)
    monkeypatch.setattr('app.services.llm.client.LLMClient.complete_result', no_model)
    monkeypatch.setattr('app.services.adk_session.update_session_state', no_state_write)
    with local_ai.turn():
        local_ai.rebind(state)
        if subscription:
            await local_ai.bind_history(state, str(UID), SID)
        result = await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED, task_id='dead-turn')
    assert result['message'] == appended[-1]['text'] == 'Execução cancelada.'
    assert len(calls) == 1 and bridge.requests == []
    if subscription:
        assert result['billing']['calls'] == {'rescued-helper': 1}
        assert appended[-1]['delta']['_turn_billing'] == result['billing']


# --------------------------------------------------------------------------- #
# "undo" after a stopped turn takes back that turn's work, never an older change
# --------------------------------------------------------------------------- #
TURN_AT = 1_767_225_600.0  # 2026-01-01T00:00:00Z
OLDER = {"added": [], "edited": [{"post_id": "p1", "version_id": "v-old"}], "removed": []}


def _turn_state(*posts, archived=(), **over) -> dict:
    """A board mid-turn: the last change on record is an older turn's edit of p1."""
    return {"posts": list(posts), "_turn": {"task_id": "t-1", "started_at": TURN_AT},
            "archived_posts": [a_post("v-old", original_post_id="p1", archived_at="2025-12-31T10:00:00+00:00"),
                               *archived],
            "_last_change": OLDER, **over}


async def _rescued(monkeypatch, appended, state) -> tuple[dict, dict]:
    """The delta of the state's rescue, and the state it leaves."""
    monkeypatch.setattr(agent_run_rescue, "get_session_service", lambda: FakeService(state))
    await rescue_incomplete_run(SID, UID, RESCUE_CANCELLED)
    delta = appended[-1]["delta"]
    return delta, {**state, **delta}


def _action(**result) -> dict:
    return {"results": [{"op": "schedule", "ok": True, "code": "scheduled", "params": {}, "post_id": None,
                         "session_post_id": None, "scheduled_post_ids": [], "connection_ids": [], "at": None,
                         "issues": [], **result}]}


async def test_undo_after_a_stopped_edit_reverts_that_edit_with_its_versions(monkeypatch, appended):
    """The report: post 1 shortened, then posts 2 and 3 being rewritten, Stop after post 2: "undo" gave post 1
    its long text back and left post 2 rewritten."""
    from app.agents.tools.post_undo import undo_targets

    versions = {"x-1": {"content_override": "for X, before"}}
    state = _turn_state(a_post("p1"), a_post("p2", per_connection_settings=versions), a_post("p3"))
    in_progress.add_in_progress_update(SID, {
        "post_id": "p2", "content": "rewritten",
        "per_connection_settings": {"x-1": {"content_override": "for X, rewritten"}}})

    delta, after = await _rescued(monkeypatch, appended, state)

    [(post_id, version)] = undo_targets(after)["revert"]
    assert (post_id, version["post"], version["per_connection_settings"]) == ("p2", "body-p2", versions)
    assert undo_targets(after)["archive"] == [] == undo_targets(after)["restore"]


async def test_undo_after_a_stopped_new_post_archives_it(monkeypatch, appended):
    in_progress.add_in_progress_post(SID, a_post("new"))

    delta, _ = await _rescued(monkeypatch, appended, _turn_state(a_post("p1")))

    assert delta["_last_change"] == {"added": ["new"], "edited": [], "removed": []}


@pytest.mark.parametrize("flushed", [False, True])
async def test_undo_after_a_stopped_archive_brings_the_post_back(monkeypatch, appended, flushed):
    """The archive may have reached the stored board already, or live in the progress mirror alone."""
    moved = a_post("p2", archived_at="2026-01-01T00:01:00+00:00")
    state = _turn_state(a_post("p1"), archived=[moved]) if flushed else _turn_state(a_post("p1"), a_post("p2"))
    in_progress.add_in_progress_archived_ids(SID, ["p2"])

    delta, _ = await _rescued(monkeypatch, appended, state)

    assert delta["_last_change"] == {"added": [], "edited": [], "removed": ["p2"]}


async def test_undo_after_a_stop_reverts_a_thread_edit_already_on_the_board(monkeypatch, appended):
    snapshot = a_post("v-new", post="one", parts=["one", "two"], original_post_id="p2",
                      archived_at="2026-01-01T00:01:00+00:00")
    state = _turn_state(a_post("p1"), a_post("p2", post="one", parts=["one", "TWO"], is_thread=True),
                        archived=[snapshot])
    in_progress.add_in_progress_update(SID, {"post_id": "p2", "content": "one", "parts": ["one", "TWO"]})

    delta, _ = await _rescued(monkeypatch, appended, state)

    assert delta["_last_change"] == {"added": [], "removed": [], "edited": [{"post_id": "p2", "version_id": "v-new"}]}


async def test_a_stopped_turn_that_did_nothing_keeps_the_older_record(monkeypatch, appended):
    delta, _ = await _rescued(monkeypatch, appended, _turn_state(a_post("p1")))

    assert "_last_change" not in delta


async def test_a_rescue_of_a_merged_turn_keeps_the_record_it_wrote(monkeypatch, appended):
    """The worker died between its merge and dropping the progress mirror."""
    state = _turn_state(a_post("p1", post="edited"), a_post("new"),
                        archived=[a_post("p2", archived_at="2026-01-01T00:01:00+00:00")],
                        _turn_outcome={"task_id": "t-1"})
    in_progress.add_in_progress_post(SID, a_post("new"))
    in_progress.add_in_progress_update(SID, {"post_id": "p1", "content": "edited"})
    in_progress.add_in_progress_archived_ids(SID, ["p2"])

    delta, _ = await _rescued(monkeypatch, appended, state)

    assert "_last_change" not in delta


async def test_undo_after_a_stop_cancels_every_delivery_the_turn_queued(monkeypatch, appended):
    """One account's delivery reached the state's record and the mirror, the other only the mirror: the Stop
    landed between its commit and its record."""
    state = _turn_state(a_post("p1"), _turn_scheduled=[{"post_id": "p1", "scheduled_post_ids": ["row-x"]}])
    for row, account in (("row-x", "x-1"), ("row-b", "b-1")):
        in_progress.add_in_progress_action(SID, _action(
            session_post_id="p1", post_id="d1", scheduled_post_ids=[row], connection_ids=[account],
            at="2026-02-01T10:00:00+00:00"))

    delta, _ = await _rescued(monkeypatch, appended, state)

    assert delta["_last_change"]["scheduled"] == [{"post_id": "p1", "scheduled_post_ids": ["row-x", "row-b"]}]
    assert delta["_turn_scheduled"] is None  # folded: the next turn never folds it again


async def test_undo_after_a_stop_puts_the_turns_media_back(monkeypatch, appended):
    row = {"post_id": "p1", "card": "c1", "before": [], "after": [{"id": "m1"}]}

    delta, _ = await _rescued(monkeypatch, appended, _turn_state(a_post("p1"), _turn_media_undo=[row]))

    assert delta["_last_change"]["media"] == [row]
    assert delta["_turn_media_undo"] is None


def _opened(pid="cal-1") -> dict:
    return _action(op="open", code="opened", session_post_id=pid, post_id="d1",
                   params={"_board_posts": [a_post(pid, saved_draft_id="d1")]})


async def test_an_interrupted_open_never_offers_the_users_own_post_to_the_archive(monkeypatch, appended):
    in_progress.add_in_progress_action(SID, _opened())

    delta, after = await _rescued(monkeypatch, appended, _turn_state(a_post("p1")))

    assert [p["id"] for p in after["posts"]] == ["p1", "cal-1"]
    assert "_last_change" not in delta


async def test_an_open_and_a_duplicate_in_one_stopped_turn_archive_only_the_copy(monkeypatch, appended):
    in_progress.add_in_progress_action(SID, _opened())
    in_progress.add_in_progress_action(SID, _action(
        op="duplicate", code="duplicated", session_post_id="copy", post_id="d2",
        params={"_board_posts": [a_post("copy", saved_draft_id="d2")]}))

    delta, _ = await _rescued(monkeypatch, appended, _turn_state(a_post("p1")))

    assert delta["_last_change"] == {"added": ["copy"], "edited": [], "removed": []}
