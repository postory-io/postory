"""Per-network versions of a Studio post (agents/graph/pipeline/versions.py).

The writer seam is patched (``write=``, or ``versions.run_writer_attempt``):
no test calls a model. Covers the profile dedupe, the over-limit retry and its
fallbacks, the ``parts_override`` / ``target`` mapping, the price counter and the
hook in ``run_one_post``.
"""

from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import versions
from app.agents.graph.pipeline.schemas import WriterOutput
from app.plans import CREDIT_COST_NETWORK_VERSION
from app.services.post_length import post_length
from app.services.sessions.accounts import CONTEXTS_KEY, MAX_CHAT_ACCOUNTS, NETWORK_VERSIONS_KEY
from tests.support.fakes.graph import FakeCtx

X1, X2, XP, TH, BS, LI = "x-1", "x-2", "x-premium", "threads-1", "bluesky-1", "linkedin-1"

CONTEXTS = {
    X2: {"platform": "x", "username": "two", "verified_type": None, "thread_state": "available"},
    XP: {"platform": "x", "username": "paid", "verified_type": "blue", "thread_state": "available"},
    TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"},
    BS: {"platform": "bluesky", "username": "bs", "text_limit": 300, "thread_state": "available"},
    # LinkedIn takes no threads (its registry ``thread`` capability).
    LI: {"platform": "linkedin", "username": "Li Name", "text_limit": 3000, "thread_state": "unsupported"},
}


def chat_state(*extra: str, post: dict | None = None) -> dict:
    state = {
        "social_connection_id": X1,
        "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1, *extra],
        CONTEXTS_KEY: {cid: CONTEXTS[cid] for cid in extra},
    }
    if post is not None:
        state[f"_pending_post:{post['id']}"] = post
    return state


def a_post(text: str = "Shipping today: the new planner.", parts=None) -> dict:
    return {"id": "p1", "post": text, "parts": parts, "is_thread": bool(parts)}


class ScriptedWriter:
    """Answers per platform from a script; records every call."""

    def __init__(self, script: dict[str, list]):
        self.script = {k: list(v) for k, v in script.items()}
        self.calls: list[tuple[str, str]] = []

    async def __call__(self, brief, run_id, target):
        platform = target.profile.platform
        self.calls.append((platform, brief))
        answers = self.script[platform]
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            return None  # nothing usable
        if isinstance(answer, list):
            return WriterOutput(text=answer[0], parts=answer)
        return WriterOutput(text=answer)


def accounts_of(state):
    return versions.chat_accounts(state)


async def test_one_adaptation_per_distinct_profile():
    """Two free X accounts share the main one's profile; a Premium X is its own."""
    state = chat_state(X2, XP, TH, BS)
    primary, targets, extra = versions.plan_targets(accounts_of(state), ["base"])
    assert primary == versions.Profile("x", 280)
    assert extra == [X2, XP, TH, BS]
    assert [(t.profile, t.account_ids) for t in targets] == [
        (versions.Profile("x", 25000), [XP]),
        (versions.Profile("threads", 500), [TH]),
        (versions.Profile("bluesky", 300), [BS]),
    ]


async def test_versions_map_to_parts_override_and_targets():
    writer = ScriptedWriter({"threads": ["Threads take on it."], "bluesky": ["Bluesky take."]})
    state = chat_state(X2, TH, BS)
    outcome = await versions.build_versions(a_post(), accounts_of(state), write=writer, per_network=True)

    assert outcome.settings == {
        X2: {"target": True},  # same profile as the main account: the shared text
        TH: {"target": True, "parts_override": ["Threads take on it."]},
        BS: {"target": True, "parts_override": ["Bluesky take."]},
    }
    assert X1 not in outcome.settings  # the main account's text is the shared text
    assert outcome.charged == 2 and outcome.notes == []
    assert sorted(p for p, _ in writer.calls) == ["bluesky", "threads"]


async def test_brief_carries_the_registry_rules_and_the_accounts_style():
    writer = ScriptedWriter({"bluesky": ["ok"]})
    seen = {}

    async def style(account_id, context, query):
        seen["account"] = account_id
        return "1. a past Bluesky post"

    await versions.build_versions(a_post(), accounts_of(chat_state(BS)), write=writer, style=style, per_network=True)
    brief = writer.calls[0][1]
    assert seen["account"] == BS
    assert "at most 300 characters" in brief and "graphemes" in brief
    assert "Shipping today: the new planner." in brief
    assert "a past Bluesky post" in brief and "@bs" in brief


async def test_a_version_identical_to_the_shared_text_is_not_stored_or_charged():
    writer = ScriptedWriter({"bluesky": ["Shipping today: the new planner."]})
    outcome = await versions.build_versions(a_post(), accounts_of(chat_state(BS)), write=writer)
    assert outcome.settings == {BS: {"target": True}}
    assert outcome.charged == 0


async def test_over_the_limit_retries_once_then_fits():
    long = "word " * 80  # 400 characters, over Bluesky's 300
    writer = ScriptedWriter({"bluesky": [long, "Short enough."]})
    outcome = await versions.build_versions(a_post(), accounts_of(chat_state(BS)), write=writer, per_network=True)
    assert outcome.settings[BS]["parts_override"] == ["Short enough."]
    assert len(writer.calls) == 2
    assert "PREVIOUS ATTEMPT REJECTED" in writer.calls[1][1] and "at most 300" in writer.calls[1][1]


async def test_still_over_after_the_retry_splits_into_a_thread():
    long = "A sentence that keeps going. " * 15  # ~435 characters
    writer = ScriptedWriter({"bluesky": [long]})
    outcome = await versions.build_versions(a_post(), accounts_of(chat_state(BS)), write=writer, per_network=True)
    parts = outcome.settings[BS]["parts_override"]
    assert len(parts) > 1 and all(post_length("bluesky", p) <= 300 for p in parts)
    assert len(writer.calls) == versions.MAX_VERSION_ATTEMPTS
    assert outcome.charged == 1
    assert "split into a thread" in outcome.notes[0]


async def test_no_thread_and_no_fit_keeps_the_shared_text_with_a_note():
    long = "word " * 700  # 3,500 characters: over LinkedIn's 3,000
    state = chat_state(LI)
    writer = ScriptedWriter({"linkedin": [long]})
    outcome = await versions.build_versions(a_post(long), accounts_of(state), write=writer)
    assert outcome.settings == {LI: {"target": True}}
    assert outcome.charged == 0
    assert "keeps the shared text" in outcome.notes[0]


async def test_writer_errors_fall_back_silently_when_the_shared_text_fits():
    writer = ScriptedWriter({"threads": [RuntimeError("provider said key sk-123")]})
    outcome = await versions.build_versions(a_post(), accounts_of(chat_state(TH)), write=writer)
    assert outcome.settings == {TH: {"target": True}}
    assert outcome.notes == [] and outcome.charged == 0


async def test_a_thread_base_keeps_its_parts_per_network():
    writer = ScriptedWriter({"threads": [["One for Threads.", "Two for Threads."]]})
    outcome = await versions.build_versions(
        a_post("One.", ["One.", "Two."]), accounts_of(chat_state(TH)), write=writer, per_network=True)
    assert outcome.settings[TH]["parts_override"] == ["One for Threads.", "Two for Threads."]


async def test_the_users_own_words_are_split_by_code_never_rewritten():
    long = "My own words, kept. " * 20  # 400 characters
    writer = ScriptedWriter({"bluesky": [AssertionError("no writer for the user's own words")]})
    outcome = await versions.build_versions(
        a_post(long), accounts_of(chat_state(TH, BS)), write=writer, adapt=False)
    assert outcome.settings[TH] == {"target": True}  # fits Threads as written
    parts = outcome.settings[BS]["parts_override"]
    assert " ".join(p.strip() for p in parts).split() == long.split()
    assert outcome.charged == 0 and writer.calls == []


async def test_hook_is_a_no_op_for_a_single_account_or_a_failed_post(monkeypatch):
    async def never(*a, **k):
        raise AssertionError("no writer")

    monkeypatch.setattr(versions, "run_writer_attempt", never)
    post = a_post()
    single = FakeCtx(state=chat_state(post=post))
    assert await versions.add_network_versions(
        single, "s", None, {"success": True, "post_id": "p1"}) == {"success": True, "post_id": "p1"}
    assert "per_connection_settings" not in single.state["_pending_post:p1"]
    failed = FakeCtx(state=chat_state(TH, post=post))
    assert await versions.add_network_versions(failed, "s", None, {"success": False}) == {"success": False}


async def test_hook_note_reaches_the_turn_notes(monkeypatch):
    from app.agents.graph.pipeline.turn_notes import soft_accept_notes

    async def too_long(ctx, slug, brief, run_id, *, brief_only=False):
        return WriterOutput(text="word " * 700)

    monkeypatch.setattr(versions, "run_writer_attempt", too_long)
    state = chat_state(LI, post=a_post("word " * 700))
    result = await versions.add_network_versions(
        FakeCtx(state=state), "s", None, {"success": True, "post_id": "p1"}, style=None)
    assert any("keeps the shared text" in line for line in soft_accept_notes([result]))


def test_request_schemas_cap_the_accounts_at_the_chat_maximum():
    from app.schemas.session import CreateSessionRequest, SendMessageRequest
    from uuid import uuid4

    for schema in (CreateSessionRequest, SendMessageRequest):
        schema(message="m", social_connection_ids=[uuid4() for _ in range(MAX_CHAT_ACCOUNTS)])
        with pytest.raises(ValueError):
            schema(message="m", social_connection_ids=[uuid4() for _ in range(MAX_CHAT_ACCOUNTS + 1)])


def test_the_stub_turn_never_runs_in_production():
    from app.config import Settings

    assert Settings.model_fields["studio_stub_turn"].default is False


async def test_stub_writer_takes_the_retry_and_fits():
    from app.services.sessions.stub_turn import _canned_writer

    outcome = await versions.build_versions(
        a_post(), accounts_of(chat_state(TH, BS)), write=_canned_writer, per_network=True)
    for cid, limit, platform in ((TH, 500, "threads"), (BS, 300, "bluesky")):
        parts = outcome.settings[cid]["parts_override"]
        assert len(parts) == 1 and post_length(platform, parts[0]) <= limit
    assert outcome.charged == 2


# ─── A network with no threads gets part 1 of a shared thread (was the join) ──

THREAD = ["Part one about tea.", "Part two about water.", "Part three about leaves."]
YT, TT, FB = "youtube-1", "tiktok-1", "facebook-1"


def _mixed_state(*ids: str) -> dict:
    state = chat_state(*[i for i in ids if i in CONTEXTS])
    extra = {YT: {"platform": "youtube", "username": "chan", "thread_state": "unsupported"},
             TT: {"platform": "tiktok", "username": "tok", "thread_state": "unsupported"},
             FB: {"platform": "facebook", "username": "page", "thread_state": "available"}}
    for cid in ids:
        if cid in extra:
            state["social_connection_ids"].append(cid)
            state[CONTEXTS_KEY][cid] = extra[cid]
    return state


async def test_a_shared_thread_writes_no_version_for_a_no_thread_network():
    """Rule: LinkedIn, YouTube and TikTok go out with part 1 of a thread — no version
    written, nothing charged; Threads keeps its thread version; Facebook (parts as comments) is adapted as a
    thread."""
    writer = ScriptedWriter({"threads": [["One for Threads.", "Two for Threads."]],
                             "facebook": [["One for Facebook.", "Two for Facebook."]],
                             "linkedin": [AssertionError("no LinkedIn writer")],
                             "youtube": [AssertionError("no YouTube writer")],
                             "tiktok": [AssertionError("no TikTok writer")]})
    state = _mixed_state(TH, LI, YT, TT, FB)
    outcome = await versions.build_versions(a_post(THREAD[0], THREAD), accounts_of(state), write=writer, per_network=True)
    assert {call[0] for call in writer.calls} <= {"threads", "facebook"}
    fb_brief = next(brief for platform, brief in writer.calls if platform == "facebook")
    assert "a thread stays a thread" in fb_brief  # live 11-29: Facebook's version came back one post
    for cid in (LI, YT, TT):
        assert outcome.settings[cid] == {"target": True}
    assert outcome.settings[TH]["parts_override"] == ["One for Threads.", "Two for Threads."]
    assert outcome.settings[FB]["parts_override"] == ["One for Facebook.", "Two for Facebook."]
    assert outcome.charged == 2
    assert outcome.notes == ["LinkedIn, YouTube and TikTok take no multi-part posts, so only part 1 goes out "
                             "there — ask for one post there to get the whole thread as one post."]
    assert sorted(outcome.thread_note_said) == ["linkedin", "tiktok", "youtube"]


async def test_the_part_one_line_is_said_once_per_chat():
    state = _mixed_state(LI, YT)
    outcome = await versions.build_versions(a_post(THREAD[0], THREAD), accounts_of(state),
                                            write=ScriptedWriter({}), thread_note_said=["linkedin"])
    assert outcome.notes == ["YouTube takes no multi-part posts, so only part 1 goes out there — ask for one "
                             "post there to get the whole thread as one post."]
    again = await versions.build_versions(a_post(THREAD[0], THREAD), accounts_of(state),
                                          write=ScriptedWriter({}), thread_note_said=["linkedin", "youtube"])
    assert again.notes == []


async def test_a_shared_thread_clears_an_older_adapted_version_of_a_no_thread_network():
    """A single post split into a thread: LinkedIn's adapted one-post version (no own mark) goes, so the
    account follows part 1 of the thread rather than the text from before the split."""
    post = a_post(THREAD[0], THREAD)
    post["per_connection_settings"] = {LI: {"target": True, "parts_override": ["Old LinkedIn post."]}}
    outcome = await versions.build_versions(post, accounts_of(chat_state(LI)), write=ScriptedWriter({}))
    assert outcome.settings[LI] == {"target": True}
    assert outcome.charged == 0


async def test_a_kept_own_one_post_version_stays_on_a_thread_edit():
    """"Make it one post for LinkedIn" made an own version: a later re-adapt of the shared thread keeps it."""
    post = a_post(THREAD[0], THREAD)
    post["per_connection_settings"] = {LI: {"target": True, "parts_override": ["The whole thread, one post."]}}
    outcome = await versions.build_versions(post, accounts_of(chat_state(LI)), write=ScriptedWriter({}),
                                            keep={LI: ["The whole thread, one post."]})
    assert outcome.settings[LI]["parts_override"] == ["The whole thread, one post."]


async def test_a_single_shared_post_goes_to_linkedin_as_written():
    """"…" — was a LinkedIn rewrite of every post."""
    writer = ScriptedWriter({"linkedin": [["One for LinkedIn.", "Two for LinkedIn."]]})
    outcome = await versions.build_versions(a_post(), accounts_of(chat_state(LI)), write=writer)
    assert LI not in outcome.settings or "parts_override" not in outcome.settings[LI]
    assert writer.calls == [] and outcome.charged == 0 and outcome.notes == []


async def test_by_default_every_network_takes_the_shared_text_free(monkeypatch):
    """X, Threads and Bluesky picked — the same post on each, no writer call, nothing charged."""
    async def no_writer(*_a, **_k):
        raise AssertionError("no version is written by default")

    monkeypatch.setattr(versions, "run_writer_attempt", no_writer)
    ctx = FakeCtx(state=chat_state(TH, BS, post=a_post()))
    norm = SimpleNamespace(keep_wording=False, plan=SimpleNamespace(per_network=False, brief=""))
    await versions.add_network_versions(ctx, "sonnet", norm, {"success": True, "post_id": "p1"}, style=None)
    settings = ctx.state["_pending_post:p1"].get("per_connection_settings") or {}
    assert all("parts_override" not in settings.get(a, {}) for a in (TH, BS))
    assert not ctx.state.get(NETWORK_VERSIONS_KEY)


async def test_a_shared_text_over_a_networks_limit_is_split_there_by_code():
    long = "Shipping today: the new planner. " * 10  # 330 characters: over Bluesky's 300, inside Threads' 500
    writer = ScriptedWriter({})
    outcome = await versions.build_versions(a_post(long.strip()), accounts_of(chat_state(TH, BS)), write=writer)
    parts = outcome.settings[BS]["parts_override"]
    assert len(parts) == 2 and " ".join(parts).split() == long.split()
    assert "parts_override" not in outcome.settings.get(TH, {}) and writer.calls == [] and outcome.charged == 0
    assert outcome.notes == ["The post was split into a Bluesky thread to fit 300 characters a post."]


async def test_an_account_with_its_own_instructions_gets_its_own_version():
    writer = ScriptedWriter({"threads": ["Threads take."]})
    outcome = await versions.build_versions(
        a_post(), accounts_of(chat_state(TH, BS)), write=writer,
        account_only=lambda aid, _ctx: "Write in lowercase." if aid == TH else "")
    assert outcome.settings[TH]["parts_override"] == ["Threads take."]
    assert "parts_override" not in outcome.settings.get(BS, {}) and [p for p, _ in writer.calls] == ["threads"]


async def test_the_users_own_thread_writes_no_version_for_a_no_thread_network():
    writer = ScriptedWriter({"linkedin": [AssertionError("no writer for the user's own words")]})
    outcome = await versions.build_versions(
        a_post(THREAD[0], THREAD), accounts_of(chat_state(LI)), write=writer, adapt=False)
    assert outcome.settings[LI] == {"target": True}
    assert writer.calls == [] and outcome.charged == 0


async def test_the_last_guard_joins_a_multi_part_version_of_a_no_thread_network(monkeypatch):
    async def leaky(target, brief, write, run_id):
        return ["a", "b"], None, True

    monkeypatch.setattr(versions, "_adapt", leaky)
    outcome = await versions.build_versions(a_post(), accounts_of(chat_state(LI)), write=ScriptedWriter({}), per_network=True)
    assert outcome.settings[LI]["parts_override"] == ["a\n\nb"]


def test_account_threads_is_the_registry_rule():
    """One rule with delivery and the composer (``post_variants.takes_parts``): a reconnect does not make an
    account one-part; Facebook and Instagram take parts as comments."""
    assert versions.account_threads("threads", {"thread_state": "needs_reconnect"})
    assert versions.account_threads("facebook", {}) and versions.account_threads("instagram", {})
    assert not versions.account_threads("linkedin", {"thread_state": "available"})
    assert not versions.account_threads("youtube", None)


async def test_linkedin_main_with_a_wanted_thread_briefs_x_for_a_thread():
    """LinkedIn is the main account: the shared text is one post, and the X version
    is the thread the user asked for (``NormalizedPlan.version_thread``)."""
    state = {
        "social_connection_id": LI, "social_connection_platform": "linkedin",
        "_social_connection_data": {"text_limit": 3000},
        "social_connection_ids": [LI, X2],
        CONTEXTS_KEY: {X2: CONTEXTS[X2]},
    }
    writer = ScriptedWriter({"x": [["1/ Tea.", "2/ Water.", "3/ Leaves.", "4/ Done."]]})
    outcome = await versions.build_versions(
        a_post("One LinkedIn post about tea."), accounts_of(state), write=writer,
        thread_wanted=True, thread_parts=4)
    brief = writer.calls[0][1]
    assert "Write it as a thread of 4 parts" in brief and "LinkedIn takes none" in brief
    assert "Keep the single post's shape" not in brief
    assert outcome.settings[X2]["parts_override"] == ["1/ Tea.", "2/ Water.", "3/ Leaves.", "4/ Done."]
    assert outcome.notes == ["The X version is a thread of 4 parts."]
    assert outcome.charged == 1


async def test_hook_passes_the_wanted_thread_to_the_versions(monkeypatch):
    seen = {}

    async def fake_build(post, accounts, **kwargs):
        seen.update(kwargs)
        return versions.VersionsOutcome(settings={})

    monkeypatch.setattr(versions, "build_versions", fake_build)
    post = a_post()
    ctx = FakeCtx(state=chat_state(TH, post=post))
    norm = SimpleNamespace(keep_wording=False, version_thread=True, version_thread_parts=3)
    await versions.add_network_versions(ctx, "s", norm, {"success": True, "post_id": "p1"}, style=None)
    assert seen["thread_wanted"] is True and seen["thread_parts"] == 3
