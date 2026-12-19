"""A new post is written in the language its account posts in, and
its link goes in a reply under it.

A Ukrainian chat asked for an X post for an account that posts in English and got a
Ukrainian post with its repo link as the last line. The
account's posting language is now a structured fact on the connection, read by a
model once and reused, and ``plan_language`` uses it after every language the user
named; the writer returns the link as ``link_reply`` and code places it under the post
(on X, the first reply).
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.agents.graph.finalize import create_finalize_node
from app.agents.graph.pipeline import account_language as al
from app.agents.graph.pipeline import post_runs
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.link_reply import LINK_IN_POST_NOTE, place_link_reply
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.post_runs import MAX_ATTEMPTS, run_one_post
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.writers import parse_writer_output
from app.agents.graph.reply_language import REPLY_LANGUAGE_KEY, TURN_LANGUAGE_KEY
from app.agents.shared.constants import UI_LOCALE_KEY

from tests.support.fakes.graph import FakeCtx
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

pytestmark = pytest.mark.unit

POST_TYPE = {"name": "Post", "slug": "post"}
URL = "https://github.com/someone/tool"


def _state(posting_language="English", **extra):
    """A uk chat with an X account selected whose posts are in ``posting_language``."""
    state = {
        "mode": {"name": "Auto", "slug": "auto"}, "posts": [], "post_type": POST_TYPE,
        "language": [], "_turn_message": "напиши пост про мій інструмент",
        TURN_LANGUAGE_KEY: "Ukrainian", REPLY_LANGUAGE_KEY: "Ukrainian", UI_LOCALE_KEY: "en",
        "social_connection_id": "00000000-0000-0000-0000-000000000001",
        "social_connection_platform": "x", "social_connection_username": "someone",
        "_social_connection_data": {
            "posting_language": posting_language,
            "posting_language_at": datetime.now(timezone.utc).isoformat(),
        },
    }
    state.update(extra)
    return state


def _norm(state, **plan):
    return normalize_plan(state, PostPlan(brief="b", **plan))


# --------------------------------------------------------------------------- #
# 1. Output-language precedence
# --------------------------------------------------------------------------- #
class TestPrecedence:
    @pytest.mark.parametrize("sub_mode", ["CREATE", "FROM_LINK", "FROM_TEXT"])
    def test_a_new_post_is_in_the_accounts_language(self, sub_mode):
        norm = _norm(_state(), sub_mode=sub_mode, source_text="мій текст")
        assert norm.languages == ["English"]

    def test_format_keeps_the_users_own_texts_language(self):
        norm = _norm(_state(), sub_mode="FORMAT", source_text="мій текст")
        assert norm.languages == [None]

    def test_the_session_config_wins(self):
        norm = _norm(_state(language=[{"name": "German"}]))
        assert norm.languages == ["German"]
        assert norm.sticky_language is None

    def test_a_language_asked_this_turn_wins(self):
        state = _state(_turn_message="напиши пост українською")
        norm = _norm(state, output_language="Ukrainian", output_language_quote="українською")
        assert norm.languages == ["Ukrainian"]
        assert norm.sticky_account is None

    def test_a_remembered_chat_language_wins(self):
        norm = _norm(_state(_chat_output_language="Spanish"))
        assert norm.languages == ["Spanish"]
        assert norm.sticky_account is None

    def test_a_recreate_keeps_the_posts_own_language(self):
        state = _state(
            posts=[{"id": "p1", "post": "Мій пост"}], selected_post_id="p1",
            _turn_message="інший варіант",
        )
        norm = _norm(state, archive_first="selected")
        assert norm.languages == [None]  # the writer reads the source post
        assert norm.recreate_source_text == "Мій пост"

    @pytest.mark.parametrize("posting_language", ["", None])
    def test_an_unread_or_split_account_falls_to_the_uk_ru_tie(self, posting_language):
        assert _norm(_state(posting_language)).languages == ["Ukrainian"]

    def test_no_account_follows_the_chat(self):
        state = _state(social_connection_id=None, social_connection_platform=None,
                       _social_connection_data=None)
        assert _norm(state).languages == ["Ukrainian"]
        state[TURN_LANGUAGE_KEY] = "English"
        assert _norm(state).languages == [None]


class TestSwitchLine:
    def test_named_when_the_account_language_differs_from_the_command(self):
        norm = _norm(_state())
        assert (norm.sticky_language, norm.sticky_account) == ("English", "someone")

    def test_silent_when_the_command_is_in_that_language(self):
        norm = _norm(_state(**{TURN_LANGUAGE_KEY: "English"}))
        assert norm.languages == ["English"]
        assert norm.sticky_language is None and norm.sticky_account is None

    def test_the_ui_language_stands_in_for_an_empty_router_read(self):
        norm = _norm(_state(**{TURN_LANGUAGE_KEY: "", UI_LOCALE_KEY: "uk"}))
        assert norm.sticky_account == "someone"

    def test_the_line_names_the_account_and_the_switch(self, monkeypatch):
        install_fake_openrouter(monkeypatch, FakeOpenRouterClient(lambda c: c.prompt, repeat_last=True))
        ctx = FakeCtx({REPLY_LANGUAGE_KEY: "English"})
        event = asyncio.run(create_finalize_node(ctx, {
            "created": 1, "failed": 0, "sticky_language": "English", "sticky_account": "someone",
        }))
        assert event.content.parts[0].text == (
            "Created!\n\nWritten in English, the language of your @someone posts — "
            'say "in English" to switch.'
        )


# --------------------------------------------------------------------------- #
# 1b. The detector: read once, stored, reused
# --------------------------------------------------------------------------- #
class TestDetector:
    def test_majority(self):
        assert al.majority_language(["english"] * 8 + ["Ukrainian"] * 2 + [None] * 5) == "English"
        assert al.majority_language(["English"] * 5 + ["Ukrainian"] * 5) == ""
        assert al.majority_language(["English"] * 4) == ""

    def test_due(self):
        now = datetime.now(timezone.utc)
        assert al.language_due({}) is True
        assert al.language_due({"posting_language_at": now.isoformat()}) is False
        assert al.language_due({"posting_language_at": (now - timedelta(days=31)).isoformat()}) is True
        assert al.language_due(None) is False

    def _wire(self, monkeypatch, texts, answer):
        stored = []
        monkeypatch.setattr(al, "_corpus_texts", lambda cid: texts)
        monkeypatch.setattr(al, "_store", lambda cid, lang: stored.append(lang) or "2026-11-03T00:00:00+00:00")
        llm = install_fake_openrouter(monkeypatch, FakeOpenRouterClient(answer))
        return stored, llm

    def test_read_and_stored(self, monkeypatch):
        stored, llm = self._wire(monkeypatch, ["post"] * 6, {"languages": ["English"] * 6})
        assert asyncio.run(al.detect_posting_language("c1")) == ("English", "2026-11-03T00:00:00+00:00")
        assert stored == ["English"]
        assert llm.calls[0].purpose == al.PURPOSE and llm.calls[0].schema is not None

    def test_no_clear_majority_is_stored_as_empty(self, monkeypatch):
        stored, _ = self._wire(monkeypatch, ["p"] * 6, {"languages": ["English"] * 3 + ["Ukrainian"] * 3})
        assert asyncio.run(al.detect_posting_language("c1"))[0] == ""
        assert stored == [""]

    def test_too_few_posts_make_no_call(self, monkeypatch):
        stored, llm = self._wire(monkeypatch, ["p"] * 4, {"languages": []})
        assert asyncio.run(al.detect_posting_language("c1")) is None
        assert stored == [] and llm.calls == []

    def test_a_failure_is_unknown_and_not_stored(self, monkeypatch):
        stored, _ = self._wire(monkeypatch, ["p"] * 6, RuntimeError("down"))
        assert asyncio.run(al.detect_posting_language("c1")) is None
        assert stored == []

    def _ctx(self, data):
        return FakeCtx({"social_connection_id": "c1", "_session_id": "s1", "_social_connection_data": data})

    def test_a_fresh_fact_starts_nothing(self, monkeypatch):
        monkeypatch.setattr(al, "detect_posting_language", lambda cid: pytest.fail("no read"))
        ctx = self._ctx({"posting_language": "English",
                         "posting_language_at": datetime.now(timezone.utc).isoformat()})
        al.start_account_language(ctx)
        asyncio.run(al.settle_account_language(ctx))
        assert ctx.state["_social_connection_data"]["posting_language"] == "English"

    def test_a_due_fact_is_read_beside_the_turn_and_put_in_state(self, monkeypatch):
        async def detect(cid):
            return "English", "2026-11-03T00:00:00+00:00"
        monkeypatch.setattr(al, "detect_posting_language", detect)
        ctx = self._ctx({"verified_type": None})

        async def turn():
            al.start_account_language(ctx)
            await al.settle_account_language(ctx)
        asyncio.run(turn())
        assert ctx.state["_social_connection_data"] == {
            "verified_type": None, "posting_language": "English",
            "posting_language_at": "2026-11-03T00:00:00+00:00",
        }
        assert al.account_posting_language(ctx.state) == "English"

    @pytest.mark.parametrize("outcome", ["late", "failed"])
    def test_a_late_or_failed_read_is_unknown_this_turn(self, monkeypatch, outcome):
        async def detect(cid):
            if outcome == "late":
                await asyncio.sleep(1)
            return None
        monkeypatch.setattr(al, "detect_posting_language", detect)
        monkeypatch.setattr(al, "WAIT_BUDGET_S", 0.05)
        ctx = self._ctx({})

        async def turn():
            al.start_account_language(ctx)
            await al.settle_account_language(ctx)
        asyncio.run(turn())
        assert ctx.state["_social_connection_data"] == {}
        assert al.account_posting_language(ctx.state) is None

    def test_the_session_state_carries_the_fact(self, monkeypatch):
        import app.services.session_connection_state as scs
        import app.services.voice_corpus as vc

        monkeypatch.setattr(vc, "voice_corpus_counts", lambda db, conn: (0, 0))
        monkeypatch.setattr(scs, "get_resolved_bio", lambda conn: "bio")
        monkeypatch.setattr(scs, "has_feature", lambda user, feature: False)
        at = datetime(2026, 11, 3, tzinfo=timezone.utc)
        conn = SimpleNamespace(
            enriched_bio=None, writer_instructions=None, voice_matching_enabled=False,
            verified_type=None, posting_language="English", posting_language_at=at,
            posting_language_source=None,
        )
        data = scs.build_social_connection_state(None, conn, object())
        assert (data["posting_language"], data["posting_language_at"]) == ("English", at.isoformat())


# --------------------------------------------------------------------------- #
# 3. The link goes in a reply part
# --------------------------------------------------------------------------- #
class TestLinkMode:
    def test_on_for_a_new_post_on_a_thread_platform(self):
        for platform in ("x", "threads", "bluesky", None):
            assert _norm(_state(social_connection_platform=platform)).link_reply is True

    def test_off_where_the_platform_cannot_thread(self):
        assert _norm(_state(social_connection_platform="linkedin")).link_reply is False

    def test_off_for_format_and_a_recreate(self):
        assert _norm(_state(), sub_mode="FORMAT", source_text="x").link_reply is False
        state = _state(posts=[{"id": "p1", "post": "A"}], selected_post_id="p1")
        assert _norm(state, archive_first="selected").link_reply is False

    def test_the_users_ask_keeps_it_in_the_post(self):
        state = _state(_turn_message="напиши пост, залиш посилання в пості")
        norm = _norm(state, link_in_post=True, link_in_post_quote="залиш посилання в пості")
        assert (norm.link_reply, norm.link_in_post) == (False, True)
        assert "goes inside `text`" in build_brief(state, norm, 0, 1, "English", "", "", "", "")

    def test_an_unquoted_ask_is_not_the_users(self):
        norm = _norm(_state(), link_in_post=True, link_in_post_quote="keep the link in the post")
        assert (norm.link_reply, norm.link_in_post) == (True, False)

    def test_the_brief_states_eligibility_and_platform_placement(self):
        on = build_brief(_state(), _norm(_state()), 0, 1, "English", "", "", "", "")
        # The reply placement is the writer's standing policy (its system instruction), not the brief's.
        from app.agents.graph.pipeline.writers import writer_instruction

        assert "## The link" not in on and '"link_reply" (code publishes it as a reply' in writer_instruction("create")
        off_state = _state(social_connection_platform="linkedin")
        off = build_brief(off_state, _norm(off_state), 0, 1, "English", "", "", "", "")
        assert "## The link" in off and "goes inside `text`" in off


class TestPlacement:
    def _n(self, **kw):
        return _norm(_state(), **kw)

    def test_a_single_post_becomes_two_parts(self):
        assert place_link_reply(self._n(), "Post", None, f"Free:\n{URL}", eligible=True) == (
            "Post", ["Post", f"Free:\n{URL}"])

    def test_an_x_thread_gets_a_first_reply(self):
        assert place_link_reply(self._n(is_thread=True), "A", ["A", "B"], URL, eligible=True)[1] == ["A", URL, "B"]

    def test_a_fixed_part_count_is_kept(self):
        norm = self._n(is_thread=True, thread_parts=2)
        assert place_link_reply(norm, "A", ["A", "B"], URL, eligible=True)[1] == ["A", f"B\n\n{URL}"]

    def test_without_link_mode_it_ends_the_post(self):
        norm = _norm(_state(social_connection_platform="linkedin"))
        assert place_link_reply(norm, "Post", None, URL, eligible=True) == (f"Post\n\n{URL}", None)

    def test_no_reply_changes_nothing(self):
        assert place_link_reply(self._n(), "Post", None, None) == ("Post", None)


class TestWriterLoop:
    def _script(self, monkeypatch, outputs):
        calls = []

        async def attempt(ctx, slug, brief, run_id):
            calls.append(brief)
            return outputs[min(len(calls), len(outputs)) - 1]
        monkeypatch.setattr(post_runs, "run_writer_attempt", attempt)
        return calls

    def _saved(self, state):
        return next(v for k, v in state.items() if k.startswith("_pending_post:"))

    def test_the_link_reply_is_saved_as_the_first_reply(self, monkeypatch):
        self._script(monkeypatch, [WriterOutput(link_purpose="promotional", text="Cuts tokens 20-50%.", link_reply=f"Free:\n{URL}")])
        state = _state()
        result = asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", _norm(state), 0))
        post = self._saved(state)
        assert result["success"] and post["is_thread"] is True
        assert post["parts"] == ["Cuts tokens 20-50%.", f"Free:\n{URL}"]

    def test_a_url_left_in_the_post_is_retried(self, monkeypatch):
        calls = self._script(monkeypatch, [
            WriterOutput(link_purpose="promotional", text=f"Cuts tokens 20-50%.\n{URL}"),
            WriterOutput(link_purpose="promotional", text="Cuts tokens 20-50%.", link_reply=URL),
        ])
        state = _state()
        asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", _norm(state), 0))
        assert len(calls) == 2 and "link_reply" in calls[1]
        assert self._saved(state)["parts"] == ["Cuts tokens 20-50%.", URL]

    def test_a_writer_that_never_moves_it_still_gives_a_post_with_a_note(self, monkeypatch):
        self._script(monkeypatch, [WriterOutput(link_purpose="promotional", text=f"Post {URL}")])
        state = _state()
        result = asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", _norm(state), 0))
        assert result == {"success": True, "post_id": result["post_id"], "note": LINK_IN_POST_NOTE}
        assert self._saved(state)["post"] == f"Post {URL}"

    def test_an_unrequested_product_name_is_not_a_link(self, monkeypatch):
        calls = self._script(monkeypatch, [WriterOutput(text="Claude.ai wrote it.")])
        state = _state()
        asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", _norm(state), 0))
        assert len(calls) == 1

    def test_the_link_part_counts_against_the_limit(self, monkeypatch):
        # X weighs a link 23: a lead plus a link under the cap passes; a long lead fails.
        self._script(monkeypatch, [
            WriterOutput(link_purpose="promotional", text="Post", link_reply="L" * 300 + f"\n{URL}"),
            WriterOutput(link_purpose="promotional", text="Post", link_reply=f"Free:\n{URL}"),
        ])
        state = _state()
        asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", _norm(state), 0))
        assert self._saved(state)["parts"][1] == f"Free:\n{URL}"

    def test_a_platform_without_threads_keeps_one_post(self, monkeypatch):
        self._script(monkeypatch, [WriterOutput(link_purpose="promotional", text=f"Post\n{URL}")])
        state = _state(social_connection_platform="linkedin")
        asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", _norm(state), 0))
        assert self._saved(state)["is_thread"] is False

    def test_a_fixed_part_count_holds(self, monkeypatch):
        self._script(monkeypatch, [WriterOutput(link_purpose="promotional", text="A", parts=["A", "B", "C"], link_reply=URL)])
        state = _state()
        norm = _norm(state, is_thread=True, thread_parts=3)
        asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", norm, 0))
        assert self._saved(state)["parts"] == ["A", f"B\n\n{URL}", "C"]

    def test_max_attempts_is_unchanged(self):
        assert MAX_ATTEMPTS == 5


def test_the_writer_json_carries_link_reply():
    out = parse_writer_output('{"text": "Post", "parts": null, "language": "English", "link_reply": "Go:\\nhttps://a.io/x"}')
    assert out.link_reply == "Go:\nhttps://a.io/x"
    assert parse_writer_output({"text": "Post", "link_reply": "null"}).link_reply is None


def test_the_planner_prompt_knows_link_in_post_and_keeps_the_language_note():
    from app.agents.graph.pipeline.planner_prompt import _PLANNER_INSTRUCTION
    assert "## link_in_post" in _PLANNER_INSTRUCTION
    assert "NEVER infer the output language from the creator's name" in _PLANNER_INSTRUCTION


def test_the_line_names_the_account_the_post_is_written_for(monkeypatch):
    """A Threads post written in its account's language named the chat's
    main X handle — the language is the account the post is written for, so is the handle."""
    from app.agents.graph.pipeline import planner
    from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY

    def _threads(state, redone, plan):
        state[TURN_DESTINATION_ACCOUNT_KEY] = {
            "id": "00000000-0000-0000-0000-000000000002", "platform": "threads", "username": "other",
            "status": "picked", "context": {"posting_language": "English",
                                            "posting_language_at": datetime.now(timezone.utc).isoformat()}}

    monkeypatch.setattr(planner, "resolve_destination_account", _threads)
    norm = _norm(_state())
    assert (norm.sticky_language, norm.sticky_account) == ("English", "other")
