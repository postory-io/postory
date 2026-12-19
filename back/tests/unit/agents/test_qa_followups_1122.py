"""Two follow-ups of the targeted-version edit.

1. "Rewrite the Bluesky version" on a post with no Bluesky account is guidance — what would
   give the post that version — never "Failed: …"; decided by the op's ``failure_kind``.
2. A whole-post edit that made the post shorter gives no version longer than it was: "Make
   it shorter" took X 227→220 and the re-adapted Threads version 190→194.

No test calls a model.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.graph import finalize
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions, shortened_caps
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from tests.support.fakes.graph import FakeCtx

X1, TH = "x-1", "threads-9"
THREADS_CONTEXT = {"platform": "threads", "username": "me_th", "text_limit": 500, "thread_state": "available"}
OLD_THREADS = "T" * 190
REASON = ("you have no Bluesky account connected, so this post has no Bluesky version. "
          "Connect one on Channels, then ask again and I will write it.")


# --- 1. a missing network version is guidance -----------------------------------------------


@pytest.fixture
def english(monkeypatch):
    async def same(state, text, *a, **k):
        return text

    monkeypatch.setattr(finalize, "localize_reply", same)


def _text(event) -> str:
    return event.message.parts[0].text


async def test_a_missing_network_version_reads_as_guidance_not_failed(english):
    ctx = SimpleNamespace(state={"posts": []})
    summary = {"updated": 0, "created": 0, "failed": 1, "failures": [REASON], "guidance": [REASON]}

    message = _text(await finalize.edit_finalize_node(ctx, summary))

    assert message.startswith("You have no Bluesky account connected")
    assert "Failed" not in message


async def test_any_other_failure_still_says_failed(english):
    ctx = SimpleNamespace(state={"posts": []})
    summary = {"updated": 0, "created": 0, "failed": 1, "failures": ["the AI model failed to respond."],
               "guidance": []}

    assert _text(await finalize.edit_finalize_node(ctx, summary)).startswith("Failed: ")


async def test_an_edit_beside_a_missing_version_names_no_failure(english):
    ctx = SimpleNamespace(state={"posts": []})
    summary = {"updated": 1, "created": 0, "failed": 1, "failures": [REASON], "guidance": [REASON]}

    message = _text(await finalize.edit_finalize_node(ctx, summary))

    assert "failed" not in message.lower() and "You have no Bluesky account connected" in message


# --- 2. a shortening edit's re-adaptation never grows a version ------------------------------


def _post() -> dict:
    return {"id": "p1", "post": "X" * 227, "parts": None, "is_thread": False, "social_connection_id": X1,
            "per_connection_settings": {TH: {"target": True, "parts_override": [OLD_THREADS]}}}


def _state(edited: str) -> dict:
    return {
        "social_connection_id": X1, "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None, "username": "me"},
        "social_connection_ids": [X1],
        CONNECTED_ACCOUNTS_KEY: [{"id": X1, "platform": "x", "username": "me"},
                                 {"id": TH, "platform": "threads", "username": "me_th"}],
        "posts": [_post()],
        "_turn_message": "Make it shorter",
        "_pending_update:p1": {"post_id": "p1", "content": edited, "parts": None},
    }


@pytest.fixture(autouse=True)
def threads_context(monkeypatch):
    from app.agents.graph.pipeline import destination_account

    monkeypatch.setattr(destination_account, "_load_context", lambda state, account_id: dict(THREADS_CONTEXT))


class Writer:
    """Writes the lengths given, one per attempt (the last repeated)."""

    def __init__(self, *lengths: int):
        self.lengths, self.briefs = list(lengths), []

    async def __call__(self, brief, run_id, target):
        self.briefs.append(brief)
        length = self.lengths[min(len(self.briefs), len(self.lengths)) - 1]
        return WriterOutput(text="t" * length)


async def _no_style(*_a):
    return ""


def _threads(state) -> list[str]:
    return state["_pending_update:p1"]["per_connection_settings"][TH]["parts_override"]


async def test_a_shortened_post_gets_a_version_no_longer_than_it_was():
    state = _state("X" * 220)
    writer = Writer(194, 180)

    await refresh_edited_versions(FakeCtx(state=state), write=writer, style=_no_style)

    assert "at most 190 characters: the creator made the post shorter" in writer.briefs[0]
    assert "Too long: part 1 is 194" in writer.briefs[1]
    assert len(_threads(state)[0]) == 180


async def test_the_shortest_fitting_attempt_is_kept_when_none_holds_the_cap():
    state = _state("X" * 220)

    await refresh_edited_versions(FakeCtx(state=state), write=Writer(200, 194), style=_no_style)

    assert len(_threads(state)[0]) == 194  # under Threads' 500: never split, never the stale text


async def test_a_longer_post_puts_no_cap_on_its_versions():
    state = _state("X" * 260)
    writer = Writer(240)

    await refresh_edited_versions(FakeCtx(state=state), write=writer, style=_no_style)

    assert len(writer.briefs) == 1 and "made the post shorter" not in writer.briefs[0]
    assert len(_threads(state)[0]) == 240


def test_caps_read_each_versions_own_text_else_the_shared_one():
    before = {"post": "a" * 100, "parts": None,
              "per_connection_settings": {TH: {"parts_override": ["b" * 40, "b" * 70]}}}
    accounts = [(X1, "x", {}), (TH, "threads", {}), ("bs-1", "bluesky", {})]

    assert shortened_caps(before, {"post": "a" * 90}, accounts) == {TH: 70, "bs-1": 100}
    assert shortened_caps(before, {"post": "a" * 100}, accounts) == {}
