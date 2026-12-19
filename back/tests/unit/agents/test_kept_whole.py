"""One post of the user's exact text over a network's limit is saved as written.

Qa on Home (X free + LinkedIn): "use this text exactly as one single post, even though it exceeds 280
characters" came back as 4 of its 8 sentences on both networks. Now code saves it, LinkedIn gets it whole,
X holds it as a by-hand over-limit draft, and the reply says so once with the two ways out. An extra account it is
over keeps it whole only where one post was asked (``single_post``); else code splits it there, losing no word.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.agents.graph.agent_v2.actions import CreateAction, ThreadAction
from app.agents.graph.agent_v2.adapters import post_plan
from app.agents.graph.agent_v2.edit_adapters import thread_plan
from app.agents.graph.pipeline import blocker_line, versions
from app.agents.graph.pipeline.dispatch import run_one_post
from app.agents.graph.pipeline.fit_facts import FIT_KEY, text_digest
from app.agents.graph.pipeline.held_text import over_line
from app.agents.graph.pipeline.kept_words import keeps_whole
from app.agents.graph.pipeline.network_rules import no_thread_refusal
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.thread_edits import thread_apply_node
from app.agents.graph.pipeline.thread_saves import save_whole
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.pipeline.turn_notes import soft_accept_notes
from app.agents.shared.constants import TURN_RECORD_KEY
from app.services.post_length import post_length
from app.services.sessions.accounts import CONTEXTS_KEY, NETWORK_VERSIONS_KEY
from tests.support.fakes.graph import FakeCtx
from tests.test_graph_dispatch_node import _offline_batch_guard  # noqa: F401  (autouse: no embedding call)
from tests.unit.agents.test_char_limit_fit import _pending, _pinned_model_config  # noqa: F401

SLUG = "sonnet"
TEXT = ("Our Garden course opens on 4 March in Lviv. The first lesson starts at 9 AM and seats 20 people. "
        "We will cover soil, seeds, and a plan for the whole spring. Bring gloves and one question about your yard. "
        "Tickets cost 30 euros. Lunch is included. The last lesson ends with a walk through the old botanical garden. "
        "Write to us by 1 March and we will keep a seat for you.\n\nSee you there!")
KEEP, ONE = "use this text exactly", "as one single post"
ASK = f"Post 1 for both LinkedIn and X: {KEEP} {ONE}, even though it exceeds 280 characters: {TEXT}"
X, LI, BS, YT = "x-1", "linkedin-1", "bluesky-1", "yt-1"
FREE = {"platform": "x", "username": "me", "verified_type": "none", "subscription_type": "None"}
CONTEXTS = {
    X: FREE,
    LI: {"platform": "linkedin", "username": "Me", "text_limit": 3000, "thread_state": "unsupported"},
    BS: {"platform": "bluesky", "username": "bs", "text_limit": 300, "thread_state": "available"},
    YT: {"platform": "youtube", "username": "chan", "thread_state": "unsupported"},
}
HELD = ("Your text is over X's 280 characters, so it stays as written there and can't go out on X until it's "
        "shortened or made a thread — ask for either.")
#: On an account that is not the main one the ask names its network: a plain "make it a thread" is the main one's.
HELD_EXTRA = ("Your text is over X's 280 characters, so it stays as written there and can't go out on X — ask to "
              "shorten it or make it a thread for X.")


def _state(*accounts: str, message: str = ASK, **extra):
    main = accounts[0]
    return {"mode": {"name": "Auto", "slug": "auto"}, "posts": [], "post_type": {"name": "Post", "slug": "post"},
            "_turn_message": message, TURN_RECORD_KEY: {"task_id": "t1"},
            "social_connection_id": main, "social_connection_platform": CONTEXTS[main]["platform"],
            "_social_connection_data": CONTEXTS[main], "social_connection_ids": list(accounts),
            CONTEXTS_KEY: {a: CONTEXTS[a] for a in accounts[1:]}, **extra}


def _norm(state, **plan):
    return normalize_plan(state, PostPlan(**{
        "brief": "the user's text as a post", "sub_mode": "FROM_TEXT", "source_text": TEXT, "count": 1,
        "count_explicit": True, "keep_wording": True, "keep_wording_quote": KEEP, **plan}))


async def _run(state, norm):
    ctx = FakeCtx(state, responses=[])  # a writer call has no answer
    result = await run_one_post(ctx, SLUG, "BASE", norm, 0)
    assert ctx.run_calls == []
    [post] = _pending(state)
    return result, post


def _texts(post):
    return {a: (e or {}).get("parts_override") for a, e in (post.get("per_connection_settings") or {}).items()}


async def test_the_exact_text_is_saved_for_both_networks_and_the_reply_says_x_holds_it():
    assert 280 < post_length("x", TEXT) < 3000
    state = _state(X, LI)
    result, post = await _run(state, _norm(state))
    assert post["post"] == TEXT and not post["parts"]
    assert _texts(post) == {LI: None}  # on the shared text, no version
    assert result["fit_note"] == HELD and "words_note" not in result and "versions_note" not in result
    assert soft_accept_notes([result]) == [HELD]
    assert post[FIT_KEY] == {"digest": text_digest([TEXT]), "note": HELD}  # an AI app's answer reads it
    assert not state.get(NETWORK_VERSIONS_KEY)


@pytest.mark.parametrize("asked", (True, False))
async def test_linkedin_first_keeps_it_whole_on_x_only_when_one_post_was_asked(asked):
    state = _state(LI, X)
    norm = _norm(state, single_post=asked, single_post_quote=ONE if asked else "")
    assert norm.single_post is asked
    ctx = FakeCtx(state, responses=[])
    result = await versions.add_network_versions(ctx, SLUG, norm, save_whole(ctx, SLUG, norm, 0), style=None)
    [post] = _pending(state)
    assert post["post"] == TEXT and "fit_note" not in result  # it fits LinkedIn
    if asked:
        assert _texts(post) == {X: None} and result["versions_note"] == HELD_EXTRA
    else:
        assert len(_texts(post)[X]) > 1 and "X thread to fit 280" in result["versions_note"]
        assert " ".join(_texts(post)[X]).split() == TEXT.split()  # lossless
    assert not state.get(NETWORK_VERSIONS_KEY)


async def test_an_extra_network_that_is_over_too_says_its_own_line():
    state = _state(X, BS)
    result, post = await _run(state, _norm(state, single_post=True, single_post_quote=ONE))
    assert _texts(post) == {BS: None}
    assert result["fit_note"] == HELD and "over Bluesky's 300 characters" in result["versions_note"]


async def test_an_x_account_of_unread_tier_is_not_said_to_be_refused():
    state = _state(X, LI)
    state["_social_connection_data"] = {**FREE, "verified_type": None, "subscription_type": None}
    result, post = await _run(state, _norm(state))
    assert post["post"] == TEXT
    assert result["fit_note"] == ("Your text is over X's 280 characters, so it stays as written there and can go out "
                                  "only from a paid X account — otherwise ask to shorten it or make it a thread.")


async def test_a_network_with_no_threads_offers_only_shortening():
    state = _state(LI)
    long = " ".join([TEXT.replace("\n\n", " ")] * 9)
    state["_turn_message"] = f"{KEEP}: {long}"
    result, post = await _run(state, _norm(state, source_text=long))
    assert post["post"] == long
    assert result["fit_note"].endswith("can't go out on LinkedIn until it's shortened — just ask.")


def test_what_is_not_kept_whole_goes_the_way_it_did():
    state = _state(X, LI)
    assert keeps_whole(state, _norm(state)) is True
    assert keeps_whole(state, _norm(state, keep_wording=False, keep_wording_quote="")) is False  # not kept text
    assert keeps_whole(state, _norm(state, source_text="Short and theirs.")) is False  # fits
    assert keeps_whole(state, _norm(state, is_thread=True, thread_parts=3)) is False
    assert keeps_whole({**state, "char_limit": 280}, _norm(state)) is False  # the chat's own Length
    assert keeps_whole({**state, "char_limit": 2000}, _norm(state)) is True  # it keeps that one: X's is over
    named = _state(X, LI, message=ASK + " Under 200 characters.")
    assert keeps_whole(named, _norm(named, user_char_limit=200, char_limit_quote="Under 200 characters",
                                    length_counts="post_characters")) is False
    several = _state(X, LI, message=ASK + " Make two posts.")
    assert keeps_whole(several, _norm(several, count=2, count_quote="two posts")) is False
    paste = _state(X, LI, message=f"Make a post: {TEXT}")
    assert keeps_whole(paste, _norm(paste)) is False  # no words of theirs ask to keep it


async def test_a_format_keeps_its_split_on_x():
    state = _state(LI, X)
    norm = _norm(state, sub_mode="FORMAT", single_post=True, single_post_quote=ONE)
    ctx = FakeCtx(state, responses=[])
    result = await versions.add_network_versions(ctx, SLUG, norm, save_whole(ctx, SLUG, norm, 0), style=None)
    assert len(_texts(_pending(state)[0])[X]) > 1 and "X thread to fit 280" in result["versions_note"]


# --- said once: the Heads-up leaves out what the note said -------------------------------------
def _issue(account, code="text_too_long"):
    return {"account_id": account, "code": code, "field": "parts[0].text", "kind": "text", "message": "m"}


async def test_the_heads_up_never_says_too_long_again_for_the_held_account(monkeypatch):
    state = _state(X, LI, _user_id="u1")
    state["_connected_accounts"] = [{"id": X, "platform": "x", "username": "me"},
                                    {"id": LI, "platform": "linkedin", "username": "Me"}]
    _result, post = await _run(state, _norm(state))
    issues = [[_issue(X)]]
    monkeypatch.setattr(blocker_line, "read_blockers", lambda *a: issues)
    assert await blocker_line.create_line(state) == ""
    issues[0] = [_issue(X), _issue(LI, "reconnect_required") | {"kind": "reconnect"}]
    line = await blocker_line.create_line(state)
    assert "LinkedIn" in line and "too long" not in line
    # Another account, and the next turn, are said as before.
    issues[0] = [_issue(LI)]
    assert "too long" in await blocker_line.blockers_for(state, [post])
    issues[0] = [_issue(X)]
    state[TURN_RECORD_KEY] = {"task_id": "t2"}
    assert "X @me (too long)" in await blocker_line.blockers_for(state, [post])


# --- it is never sent cut: the existing gate refuses it with its real reason --------------------
def test_publish_on_x_is_refused_by_the_existing_length_gate():
    from app.services.networks.registry import get_provider

    x = get_provider("x")
    limit = x.text.publish_limit(FREE)
    [issue] = x.part_text_issues(TEXT, 0, limit)
    assert limit == 280 and issue.code == "text_too_long"
    assert get_provider("linkedin").part_text_issues(TEXT, 0, 3000) == []


# --- chat v2: exact also where the text fits ------------------------------------------------------
def _v2_norm(state, text=TEXT, **action):
    plan = post_plan(state, CreateAction.model_validate({
        "kind": "create", "brief": "their text as a post", "source": "my_text", "my_text": text,
        "keep_wording": True, "keep_wording_quote": KEEP, **action}))
    return normalize_plan(state, PostPlan.model_validate(plan))


@pytest.mark.parametrize("one", (True, False))
async def test_v2_saves_the_exact_text_on_linkedin_first_and_on_x_only_one_post_asked_is_whole(one):
    state = _state(LI, X)
    result, post = await _run(state, _v2_norm(state, **({"single_post": True, "single_post_quote": ONE} if one else {})))
    assert post["post"] == TEXT and not post["parts"] and "fit_note" not in result and "words_note" not in result
    if one:
        assert _texts(post) == {X: None} and result["versions_note"] == HELD_EXTRA
    else:
        assert len(_texts(post)[X]) > 1 and " ".join(_texts(post)[X]).split() == TEXT.split()
        assert result["versions_note"] == "Your text was split into a X thread to fit 280 characters a post."
    assert not state.get(NETWORK_VERSIONS_KEY)


async def test_a_thread_on_x_kept_whole_on_linkedin_says_what_happened():
    """Qa round 2: create (exact text) + a thread of "$1" — X kept 400 characters whole under "LinkedIn takes no
    threads"; X is the split thread, and the thread action's line says so."""
    state = _state(LI, X)
    _result, post = await _run(state, _v2_norm(state))
    board = {**state, "posts": [post]}
    first, second = _texts(post)[X][0], " ".join(_texts(post)[X][1:])
    action = ThreadAction.model_validate({"kind": "thread", "target": "$1", "ops": [
        {"op": "edit", "part": 1, "text": first}, {"op": "add", "text": second}]})
    plan = ThreadEditPlan.model_validate(thread_plan(action, post["id"], [TEXT])[0])
    ctx = FakeCtx(board, responses=[])  # no re-plan: as the live batch, the split reaches the refusal with no model
    event = await thread_apply_node(ctx, plan)
    assert ctx.run_calls == [] and (event.output["updated"], event.output["error"]) == (
        0, "The post is a thread on X; LinkedIn takes no threads, so there it stays one post.")
    [kept] = board["posts"]
    assert kept["post"] == TEXT and not kept["parts"] and _texts(kept) == _texts(post)
    # X on the shared text (held whole there, or it fits): no thread anywhere to name.
    whole = {**state, "posts": [{**post, "per_connection_settings": {X: {"target": True}}}]}
    assert no_thread_refusal(whole, plan) == "LinkedIn takes no threads, so the post stays one post."


def test_the_held_line_of_an_extra_x_of_unread_tier_names_x_too():
    line = over_line("x", 280, {"platform": "x"}, 400, extra=True)
    assert line.endswith("only from a paid X account — otherwise ask to shorten it or make it a thread for X.")
    assert over_line("linkedin", 3000, CONTEXTS[LI], 4000, extra=True).endswith("— ask to shorten it for LinkedIn.")


async def test_v2_keeps_every_character_of_a_text_that_fits_everywhere():
    text = "Two  spaces, a tab\there —  and one line. Then the next one!\n\n- a list\n  indented :)"
    state = _state(X, LI, message=f"{KEEP}: {text}")
    result, post = await _run(state, _v2_norm(state, text=text))
    assert post["post"] == text and _texts(post) == {LI: None}
    assert not {"fit_note", "words_note", "versions_note"} & set(result)


def test_a_layout_ask_and_the_old_graph_stay_the_writers():
    state = _state(LI, X)
    assert keeps_whole(state, _v2_norm(state)) is True
    assert keeps_whole(state, _v2_norm(state, layout=True)) is False
    assert keeps_whole(state, _norm(state)) is False  # the old planner sets no exact_text …
    assert "exact_text" not in PostPlan.model_json_schema()["properties"]  # … and is not asked for one


def test_what_v2_does_not_save_exactly():
    state = _state(LI, X)
    assert keeps_whole(state, _v2_norm(state, keep_wording=False, keep_wording_quote="")) is False
    thread = _state(X, LI)  # LinkedIn takes no thread: there its post is one
    assert keeps_whole(thread, _v2_norm(thread, thread_parts=3)) is False
    assert keeps_whole({**state, "char_limit": 200}, _v2_norm(state)) is False
    named = _state(LI, X, message=ASK + " Under 200 characters. Make two posts. 3 slides.")
    assert keeps_whole(named, _v2_norm(named, char_limit=200, char_limit_quote="Under 200 characters")) is False
    assert keeps_whole(named, _v2_norm(named, count=2, count_quote="two posts")) is False
    assert keeps_whole(named, _v2_norm(named, slides=3, slides_quote="3 slides", slide_media="text")) is False
    assert keeps_whole(named, _v2_norm(named, char_limit=2000, char_limit_quote="")) is True  # it fits their number
    link = _state(LI, X, message=ASK + " Add my link https://a.io/b")
    assert keeps_whole(link, _v2_norm(link, link="include", link_quote="Add my link")) is False
    assert keeps_whole(state, _v2_norm(state).model_copy(update={"combine_source_texts": ["a", "b"]})) is False


async def test_a_thread_asked_with_linkedin_first_is_still_xs_split():
    state = _state(LI, X, message=ASK + " Make it a thread.")
    norm = _v2_norm(state, thread_parts=0)
    result, post = await _run(state, norm)
    assert norm.version_thread and post["post"] == TEXT and len(_texts(post)[X]) > 1


async def test_layout_keeps_the_words_and_the_writers_line_breaks():
    state = _state(LI)
    laid_out = TEXT.replace(". ", ".\n\n")
    ctx = FakeCtx(state, responses=[json.dumps({"text": laid_out, "parts": None})])
    result = await run_one_post(ctx, SLUG, "BASE", _v2_norm(state, layout=True), 0)
    assert len(ctx.run_calls) == 1 and _pending(state)[0]["post"] == laid_out and "words_note" not in result


@pytest.mark.parametrize("main, extra", ((YT, LI), (X, YT)))
async def test_a_title_network_gets_the_writers_title_and_tags_beside_the_exact_text(main, extra):
    state = _state(main, extra)
    out = json.dumps({"text": "Other words.", "parts": None, "title": "Garden course", "tags": ["garden"]})
    ctx = FakeCtx(state, responses=[out])
    await run_one_post(ctx, SLUG, "BASE", _v2_norm(state, single_post=True, single_post_quote=ONE), 0)
    [post] = _pending(state)
    assert len(ctx.run_calls) == 1 and post["post"] == TEXT and not post["parts"]
    entry = post["per_connection_settings"][YT]
    assert (entry["title"], entry["tags"], entry.get("parts_override")) == ("Garden course", ["garden"], None)


async def test_a_failed_title_never_loses_the_text():
    state = _state(YT)
    ctx = FakeCtx(state, responses=["not json", "not json"])
    result = await run_one_post(ctx, SLUG, "BASE", _v2_norm(state), 0)
    assert result["success"] is True and _pending(state)[0]["post"] == TEXT and len(ctx.run_calls) == 2


async def test_generate_post_answers_the_full_text_with_its_fit_note():
    from app.mcp.generation_ops import _fit_fields

    state = _state(X, LI)
    _result, post = await _run(state, _norm(state))  # an AI app's generation runs the old graph (agent_v2_turn)
    saved = SimpleNamespace(content=post["post"], segments=[])
    assert _fit_fields(post[FIT_KEY], saved, [{"own_text": False}]) == {"fit_note": HELD}
