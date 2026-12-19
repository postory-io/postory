"""An edit re-adapts the post's per-network versions (``pipeline/edit_versions``),
and the staged update reaches the board through the one merge both the runner and
the rescue use (``sessions/post_updates.merge_post_update``).

Before, an EDIT rewrote the shared text only and the Threads / Bluesky versions
went out with the text from before the edit. The writer seam is a canned
``write=``: no test calls a model.
"""

from __future__ import annotations

from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.schemas import WriterOutput
from app.services.sessions.accounts import CONTEXTS_KEY, NETWORK_VERSIONS_KEY
from app.services.sessions.post_updates import merge_post_update
from tests.support.fakes.graph import FakeCtx

X1, TH, BS = "x-1", "threads-1", "bluesky-1"
CONTEXTS = {
    TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"},
    BS: {"platform": "bluesky", "username": "bs", "text_limit": 300, "thread_state": "available"},
}
OLD = {TH: {"target": True, "parts_override": ["Old Threads text."]}, BS: {"target": True, "parts_override": ["Old sky."]}}


def _state(*extra: str, update: dict | None = None) -> dict:
    post = {"id": "p1", "post": "Old text.", "parts": None, "is_thread": False, "per_connection_settings": OLD}
    state = {
        "social_connection_id": X1,
        "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1, *extra],
        CONTEXTS_KEY: {cid: CONTEXTS[cid] for cid in extra},
        "posts": [post],
    }
    if update is not None:
        state["_pending_update:p1"] = update
    return state


class Writer:
    def __init__(self):
        self.briefs: list[tuple[str, str]] = []

    async def __call__(self, brief, run_id, target):
        self.briefs.append((target.profile.platform, brief))
        return WriterOutput(text=f"New {target.profile.platform} take.")


async def _no_style(account_id, context, query):
    return ""


async def test_an_edit_rebuilds_every_networks_version_from_the_edited_text():
    writer = Writer()
    update = {"post_id": "p1", "content": "Edited text about the planner.", "parts": None}
    ctx = FakeCtx(state=_state(TH, BS, update=update))

    notes = await refresh_edited_versions(ctx, write=writer, style=_no_style)

    staged = ctx.state["_pending_update:p1"]
    assert staged["content"] == "Edited text about the planner."
    assert staged["per_connection_settings"] == {
        TH: {"target": True, "parts_override": ["New threads take."]},
        BS: {"target": True, "parts_override": ["New bluesky take."]},
    }
    assert all("Edited text about the planner." in brief for _platform, brief in writer.briefs)
    assert ctx.state[NETWORK_VERSIONS_KEY] == 2
    assert notes == []


async def test_a_single_account_chat_or_no_staged_edit_writes_nothing():
    async def never(*_a, **_k):
        raise AssertionError("no writer")

    single = FakeCtx(state=_state(update={"post_id": "p1", "content": "Edited.", "parts": None}))
    assert await refresh_edited_versions(single, write=never, style=_no_style) == []
    assert "per_connection_settings" not in single.state["_pending_update:p1"]
    idle = FakeCtx(state=_state(TH))
    assert await refresh_edited_versions(idle, write=never, style=_no_style) == []
    assert NETWORK_VERSIONS_KEY not in idle.state


def test_the_merge_takes_the_text_the_versions_and_the_parts():
    current = {"id": "p1", "post": "Old text.", "parts": None, "is_thread": False,
               "per_connection_settings": OLD, "updated_at": "then"}
    fresh = {TH: {"target": True, "parts_override": ["New."]}}
    merged = merge_post_update(current, {"content": "One", "parts": ["One", "Two"], "per_connection_settings": fresh}, "now")
    assert merged["post"] == "One" and merged["parts"] == ["One", "Two"] and merged["is_thread"] is True
    assert merged["per_connection_settings"] == fresh and merged["updated_at"] == "now"
    kept = merge_post_update(current, {"content": "Two", "updated_at": "stamp"}, "now")
    assert kept["per_connection_settings"] == OLD and kept["parts"] is None and kept["updated_at"] == "stamp"


async def test_a_version_equal_to_the_new_shared_text_clears_the_old_one():
    """Bluesky's adapter answers with the edited shared text itself — its old
    "Friday" version must not survive the edit (nor a legacy content_override)."""
    class Echo:
        async def __call__(self, brief, run_id, target):
            if target.profile.platform == "bluesky":
                return WriterOutput(text="Launch Monday.")
            return WriterOutput(text="Launch Monday, on Threads.")

    state = _state(TH, BS, update={"post_id": "p1", "content": "Launch Monday.", "parts": None})
    state["posts"][0]["per_connection_settings"] = {
        TH: {"target": True, "parts_override": ["Launch Friday, on Threads."]},
        BS: {"target": True, "parts_override": ["Launch Friday."], "content_override": "Launch Friday."},
    }
    ctx = FakeCtx(state=state)

    await refresh_edited_versions(ctx, write=Echo(), style=_no_style)

    assert ctx.state["_pending_update:p1"]["per_connection_settings"] == {
        TH: {"target": True, "parts_override": ["Launch Monday, on Threads."]},
        BS: {"target": True},
    }


async def test_a_thread_edit_in_place_rebuilds_the_versions_on_the_board_post():
    """THREAD_EDIT writes the board post directly and stages no update; the
    post it changed (``direct_ids``) gets its versions rebuilt from its new parts and
    written onto the board post itself."""
    writer = Writer()
    state = _state(TH, BS)
    state["posts"][0].update({"post": "New part one.", "parts": ["New part one.", "New part two."], "is_thread": True})
    ctx = FakeCtx(state=state)

    notes = await refresh_edited_versions(ctx, write=writer, style=_no_style, direct_ids=["p1"])

    assert ctx.state["posts"][0]["per_connection_settings"] == {
        TH: {"target": True, "parts_override": ["New threads take."]},
        BS: {"target": True, "parts_override": ["New bluesky take."]},
    }
    assert all("New part two." in brief for _platform, brief in writer.briefs)
    assert ctx.state[NETWORK_VERSIONS_KEY] == 2 and notes == []
    assert not [k for k in ctx.state if str(k).startswith("_pending_update:")]


def test_changed_since_names_the_posts_an_edit_touched():
    from app.agents.graph.pipeline.edit_versions import board_revisions, changed_since

    state = {"posts": [{"id": "a", "updated_at": "1"}, {"id": "b", "updated_at": "1"}]}
    before = board_revisions(state)
    state["posts"][1] = {**state["posts"][1], "updated_at": "2"}
    state["posts"].append({"id": "c", "updated_at": "2"})
    assert changed_since(state, before) == ["b"]


async def test_a_translation_the_edit_added_gets_every_networks_version():
    """11-16 QA: an X + Bluesky chat's "Add Ukrainian translation" staged copies with no
    versions, so X would get Bluesky's 284-character text. A translation is a new post:
    it takes the shared text on every other network, split by code where over that network's limit (
    no rewrite per network by default; was a writer's version fitted to the limit)."""
    class Fit:
        async def __call__(self, brief, run_id, target):
            return WriterOutput(text="x" * (target.profile.limit - 10))

    state = {
        "social_connection_id": BS,
        "social_connection_platform": "bluesky",
        "_social_connection_data": {"text_limit": 300},
        "social_connection_ids": [BS, X1],
        CONTEXTS_KEY: {X1: {"platform": "x", "username": "xx", "text_limit": 280, "thread_state": "available"}},
        "posts": [{"id": "p1", "post": "Source post.", "parts": None, "is_thread": False}],
        "_pending_post:t1": {"id": "t1", "post": "у" * 284, "parts": None, "is_thread": False,
                             "translated_from": "p1", "translation_language": "uk"},
        # A post saved this turn (create_place._mark_saved) is no translation: left alone.
        "_pending_post:p1": {"id": "p1", "post": "Source post.", "saved_draft_id": "d1"},
    }
    ctx = FakeCtx(state=state)

    await refresh_edited_versions(ctx, write=Fit(), style=_no_style)

    staged = ctx.state["_pending_post:t1"]
    assert staged["post"] == "у" * 284 and staged["translated_from"] == "p1"
    x_parts = staged["per_connection_settings"][X1]["parts_override"]
    assert len(x_parts) == 2 and "".join(x_parts).replace(" ", "") == "у" * 284  # split by code, not rewritten
    assert "per_connection_settings" not in ctx.state["_pending_post:p1"]
    assert not ctx.state.get(NETWORK_VERSIONS_KEY)


async def test_an_edited_thread_gives_a_linkedin_account_part_1():
    """(was the joined one post): X main, LinkedIn beside it; a thread edit leaves a
    thread on the board. LinkedIn gets no version — it goes out with part 1 — and no writer runs for it; its
    older adapted version goes, so it never keeps the text from before the edit."""
    class Parts:
        calls = 0

        async def __call__(self, brief, run_id, target):
            Parts.calls += 1
            return WriterOutput(text="One.", parts=["One for LinkedIn.", "Two for LinkedIn."])

    li = "linkedin-1"
    state = _state()
    state["social_connection_ids"] = [X1, li]
    state[CONTEXTS_KEY] = {li: {"platform": "linkedin", "username": "Li", "text_limit": 3000,
                                "thread_state": "unsupported"}}
    state["posts"][0].update({"post": "Part one.", "parts": ["Part one.", "Part two."], "is_thread": True,
                              "per_connection_settings": {li: {"target": True, "parts_override": ["Old."]}}})
    ctx = FakeCtx(state=state)

    notes = await refresh_edited_versions(ctx, write=Parts(), style=_no_style, direct_ids=["p1"])

    assert ctx.state["posts"][0]["per_connection_settings"] == {li: {"target": True}}
    assert Parts.calls == 0 and not ctx.state.get(NETWORK_VERSIONS_KEY)
    assert any("only part 1 goes out there" in note for note in notes)


async def test_an_edited_thread_keeps_linkedins_own_one_post_version():
    """"Make it one post for LinkedIn" set an own version (marked): an edit of the shared thread keeps it."""
    from app.services.sessions.post_updates import OWN_VERSIONS_KEY

    li = "linkedin-1"
    state = _state()
    state["social_connection_ids"] = [X1, li]
    state[CONTEXTS_KEY] = {li: {"platform": "linkedin", "username": "Li", "text_limit": 3000}}
    state["posts"][0].update({"post": "Part one.", "parts": ["Part one.", "Part two."], "is_thread": True,
                              "per_connection_settings": {li: {"target": True, "parts_override": ["All as one."]}},
                              OWN_VERSIONS_KEY: [li]})
    state["_pending_update:p1"] = {"post_id": "p1", "content": "Part one, edited.",
                                   "parts": ["Part one, edited.", "Part two."]}
    ctx = FakeCtx(state=state)

    await refresh_edited_versions(ctx, write=Writer(), style=_no_style)

    assert ctx.state["_pending_update:p1"]["per_connection_settings"][li]["parts_override"] == ["All as one."]


async def test_a_shared_text_edit_keeps_a_one_text_version_and_sets_no_title():
    """"replace only its shared text" dropped the Threads text typed on the card (a one-text
    ``content_override``, read as no version) and filled a YouTube title and tags the post lacked."""
    yt = "youtube-1"
    writer = Writer()
    state = _state(TH, BS, update={"post_id": "p1", "content": "The lantern is beside the window.", "parts": None})
    state[CONTEXTS_KEY][yt] = {"platform": "youtube", "username": "chan", "thread_state": "unsupported"}
    state["social_connection_ids"].append(yt)
    state["posts"][0]["per_connection_settings"] = {
        TH: {"target": True, "content_override": "Threads typed on the card."},
        BS: {"target": True, "parts_override": ["Old sky."]},
        yt: {"target": True, "privacy_status": "unlisted"},
    }

    async def titled(brief, run_id, target):
        writer.briefs.append((target.profile.platform, brief))
        return WriterOutput(text=f"New {target.profile.platform} take.", title="A lantern", tags=["lantern"])

    notes = await refresh_edited_versions(FakeCtx(state=state), write=titled, style=_no_style)

    settings = state["_pending_update:p1"]["per_connection_settings"]
    assert settings[TH] == {"target": True, "content_override": "Threads typed on the card."}
    assert settings[BS] == {"target": True, "parts_override": ["New bluesky take."]}
    # YouTube showed the shared text: it takes the edited one by code, Bluesky's own is rewritten.
    assert settings[yt] == {"target": True, "privacy_status": "unlisted"}
    assert [platform for platform, _brief in writer.briefs] == ["bluesky"]
    assert any("keeps its own text" in note for note in notes)
