"""The agent reads the chat card's issues from the server's own gates.

``services/sessions/card_issues`` runs ``publish/preflight`` per ticked account over an unsaved Post built
from the board post. Its parity contract with the browser's popover (``front/.../sessionPostIssues.ts``) is
the same verdict: the same accounts blocked, each for the same kind, the browser's one row per account among
the server's. The case table below is the one in ``sessionPostIssues.test.ts`` too; ghost on a thread is the
named exception (the browser greys the switch, the server refuses it). The SCHEDULE ops ``show_issues`` and
``explain_failure`` read the same facts and are worded from their codes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.models.post import Post
from app.services.sessions.card_issues import card_facts, card_issues, issue_kind
from tests.factories import make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_bluesky_connection, make_connection, make_threads_connection

pytestmark = pytest.mark.db

LONG = ("Most teams do not need another planning meeting. They need one shared list, a clear owner for each item, "
        "and a weekly fifteen minute check where anything stuck gets unstuck on the spot. We cut our standups to "
        "that format in March and shipped more in the next quarter than in the two quarters before it combined.")
assert 300 < len(LONG) < 500


def _card(main, *targets, text="A short post", parts=None, **extra) -> dict:
    return {"id": "p1", "post": text, "parts": parts, "social_connection_id": str(main.id) if main else None,
            "accounts_set": True, "updated_at": "2026-11-27T08:00:00+00:00",
            "per_connection_settings": {str(t.id): {"target": True} for t in targets}, **extra}


def _verdict(issues) -> dict[str | None, set[str]]:
    out: dict[str | None, set[str]] = {}
    for issue in issues:
        out.setdefault(issue["account_id"], set()).add(issue["kind"])
    return out


@pytest.fixture()
def user(db):
    u = make_user(db)
    db.commit()
    return u


def test_the_parity_case_table(db, user):
    """Each case: the accounts blocked and the kind each is blocked for — the browser's verdict."""
    x = make_x_connection(db, user, platform_username="me_x")
    bsky = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    threads = make_threads_connection(db, user, platform_username="me_th")
    stale = make_threads_connection(db, user, platform_username="old_th", token_status="expired")
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt", auth_version="oauth2")
    pin = make_connection(db, user, platform="pinterest", platform_username="me_pin", auth_version="oauth2")
    ig = make_connection(db, user, platform="instagram", platform_username="me_ig", auth_version="oauth2")
    db.commit()
    state = {"social_connection_id": str(x.id), "_user_id": str(user.id)}
    cases = [
        ("an over-limit version", _card(x, bsky, text=LONG), {str(bsky.id): {"text"}}),
        ("a YouTube draft missing title, privacy and made-for-kids", _card(yt), {str(yt.id): {"settings", "media"}}),
        ("a Pinterest board", _card(pin), {str(pin.id): {"settings", "media"}}),
        ("ghost on a thread", _card(threads, parts=["One", "Two"],
                                    per_connection_settings={str(threads.id): {"is_ghost": True}}),
         {str(threads.id): {"settings"}}),
        ("Instagram with no media", _card(ig), {str(ig.id): {"media"}}),
        ("a reconnect", _card(x, stale), {str(stale.id): {"reconnect"}}),
        ("no channel", _card(None, accounts_cleared=True), {None: {"accounts"}}),
    ]
    for name, post, expected in cases:
        assert _verdict(card_issues(db, user, state, post)) == expected, name


def test_every_missing_youtube_choice_is_named_with_its_title(db, user):
    """The server names every missing setting (the browser its first), each as its schema titles it."""
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt", auth_version="oauth2")
    db.commit()
    issues = card_issues(db, user, {"_user_id": str(user.id)}, _card(yt))
    settings = sorted(i["field"] for i in issues if i["kind"] == "settings")
    assert settings == ["settings.made_for_kids", "settings.privacy_status", "settings.title"]
    assert {i["message"] for i in issues if i["field"] == "settings.privacy_status"} == {
        "choose its Privacy Status in its settings"}


def test_the_heads_up_names_what_a_youtube_description_breaks(db, user):
    """Media, "its text", a title — the text was YouTube's own description gate."""
    from app.agents.graph.pipeline.blocker_line import line_for

    yt = make_connection(db, user, platform="youtube", platform_username="me_yt", auth_version="oauth2")
    db.commit()
    state = {"_user_id": str(user.id),
             "_connected_accounts": [{"id": str(yt.id), "platform": "youtube", "username": "me_yt"}]}

    def line(text):
        return line_for(state, [("post 1", card_issues(db, user, state, _card(yt, text=text)))])

    assert "(needs media, A YouTube description can't contain < or >, needs its title" in line("Use <b> here")
    # 5,000 characters fit the text limit; in Cyrillic they are twice the bytes YouTube takes.
    assert "(needs media, A YouTube description takes up to 5,000 bytes, needs its title" in line("ж" * 3000)
    assert "(needs media, needs its title" in line("")


def test_reading_writes_nothing_and_a_sent_account_is_past_its_gates(db, user):
    x = make_x_connection(db, user, platform_username="me_x")
    stale = make_threads_connection(db, user, platform_username="old_th", token_status="expired")
    draft = Post(id=uuid.uuid4(), user_id=user.id, content="A short post", status="scheduled",
                 social_connection_id=x.id)
    db.add(draft)
    db.flush()
    make_scheduled_post(db, user, draft, stale, status="published")
    db.commit()
    before = db.query(Post).filter(Post.user_id == user.id).count()
    card = _card(x, stale, saved_draft_id=str(draft.id))
    facts = card_facts(db, user, {"_user_id": str(user.id), "posts": [card]})
    assert db.query(Post).filter(Post.user_id == user.id).count() == before
    assert not db.new and not db.dirty
    [fact] = facts
    assert fact["issues"] == []  # the expired Threads account already went out: nothing to fix there
    assert [(a["id"], a["primary"], a["text"], a.get("lock")) for a in fact["accounts"]] == [
        (str(x.id), True, "shared", None), (str(stale.id), False, "shared", "published")]


def test_the_card_facts_name_own_text_and_non_default_settings(db, user):
    x = make_x_connection(db, user, platform_username="me_x")
    threads = make_threads_connection(db, user, platform_username="me_th")
    db.commit()
    card = _card(x, threads)
    card["per_connection_settings"][str(threads.id)].update({"content_override": "Mine", "reply_control": "everyone",
                                                              "topic_tag": "AI"})
    [fact] = card_facts(db, user, {"_user_id": str(user.id), "posts": [card]})
    by_id = {a["id"]: a for a in fact["accounts"]}
    assert by_id[str(threads.id)]["text"] == "own"
    assert by_id[str(threads.id)]["settings"] == {"topic_tag": "AI"}  # reply_control=everyone is the default


def test_the_turn_reads_the_facts_from_its_adk_state(db, user, monkeypatch):
    """The planner's facts come from the turn's ADK ``State`` (no Mapping), read in their own session."""
    from types import SimpleNamespace

    from google.adk.sessions.state import State

    from app.services.sessions.card_issues import load_card_facts

    x = make_x_connection(db, user, platform_username="me_x")
    stale = make_threads_connection(db, user, platform_username="old_th", token_status="expired")
    db.commit()
    own = SimpleNamespace(get=db.get, query=db.query, execute=db.execute, scalars=db.scalars, scalar=db.scalar,
                          rollback=lambda: None, close=lambda: None)
    monkeypatch.setattr("app.database.SessionLocal", lambda: own)
    state = State(value={"_user_id": str(user.id), "social_connection_id": str(x.id), "posts": [_card(x, stale)]},
                  delta={})
    [fact] = load_card_facts(str(user.id), state)
    assert _verdict(fact["issues"]) == {str(stale.id): {"reconnect"}}


@pytest.mark.parametrize(("code", "field", "kind"), [
    ("reconnect_required", "connection_id", "reconnect"), ("ghost_multipart", "settings.is_ghost", "settings"),
    ("setting_required", "settings.board_id", "settings"), ("media_required", "media", "media"),
    ("text_too_long", "parts[0].text", "text"), ("no_channel", "connection_id", "accounts"),
])
def test_an_issue_kind_reads_its_code_and_field(code, field, kind):
    assert issue_kind(code, field) == kind


def _plan(**op) -> SchedulePlan:
    return SchedulePlan.model_validate({"operations": [op]})


def test_show_issues_on_a_board_post_lists_each_blocked_account(db, user):
    x = make_x_connection(db, user, platform_username="me_x")
    bsky = make_bluesky_connection(db, user, platform_username="me.bsky.social")
    stale = make_threads_connection(db, user, platform_username="old_th", token_status="expired")
    db.commit()
    state = {"_turn_message": "what's wrong with post 1?", "_timezone": "UTC", "social_connection_id": str(x.id),
             "_user_id": str(user.id), "posts": [_card(x, bsky, stale, text=LONG)]}
    results, _saved = run_plan(str(user.id), state, _plan(action="show_issues", list="board", position=1))
    [r] = results
    assert (r["op"], r["ok"], r["code"]) == ("show_issues", True, "card_issues")
    assert _verdict(r["params"]["issues"]) == {str(bsky.id): {"text"}, str(stale.id): {"reconnect"}}

    from app.agents.graph.schedule_finalize import result_line

    state[SCHEDULE_ACCOUNTS_KEY] = {str(x.id): "x", str(bsky.id): "bluesky", str(stale.id): "threads"}
    state["_connected_accounts"] = [{"id": str(c.id), "platform": c.platform, "username": c.platform_username}
                                    for c in (x, bsky, stale)]
    line = result_line(state, {**r, "board_n": 1}, False)
    assert line.startswith("Post 1 can't go out yet on 2 accounts:")
    assert "- Threads @old_th: needs a reconnect on the Channels page." in line
    assert "It can go out as it is on X." in line


def test_show_issues_narrows_to_the_named_account_and_says_clean(db, user):
    x = make_x_connection(db, user, platform_username="me_x")
    stale = make_threads_connection(db, user, platform_username="old_th", token_status="expired")
    db.commit()
    state = {"_turn_message": "any issues on X?", "_timezone": "UTC", "social_connection_id": str(x.id),
             "_user_id": str(user.id), "posts": [_card(x, stale)]}
    results, _ = run_plan(str(user.id), state, _plan(action="show_issues", list="board", position=1,
                                                     connection_ids=[str(x.id)]))
    [r] = results
    assert (r["code"], r["connection_ids"]) == ("card_clean", [str(x.id)])


def test_explain_failure_gives_the_code_line_and_the_way_on(db, user):
    x = make_x_connection(db, user, platform_username="me_x")
    threads = make_threads_connection(db, user, platform_username="me_th")
    draft = Post(id=uuid.uuid4(), user_id=user.id, content="A short post", status="scheduled",
                 social_connection_id=x.id)
    db.add(draft)
    db.flush()
    at = datetime.now(timezone.utc) - timedelta(hours=2)
    make_scheduled_post(db, user, draft, threads, status="failed", scheduled_at=at, failure_code="auth",
                        last_error="token revoked")
    make_scheduled_post(db, user, draft, x, status="failed", scheduled_at=at, failure_code="rate_limited",
                        last_error="429")
    db.commit()
    card = _card(x, threads, saved_draft_id=str(draft.id))
    state = {"_turn_message": "why did it fail on Threads?", "_timezone": "UTC", "social_connection_id": str(x.id),
             "_user_id": str(user.id), "posts": [card], "_connected_accounts": [
                 {"id": str(x.id), "platform": "x", "username": "me_x"},
                 {"id": str(threads.id), "platform": "threads", "username": "me_th"}]}
    results, _ = run_plan(str(user.id), state, _plan(action="explain_failure", list="board", position=1,
                                                     connection_ids=[str(threads.id)]))
    [r] = results
    assert (r["code"], r["connection_ids"], r["params"]["failure_code"], r["params"]["reconnect"]) == (
        "failure_explained", [str(threads.id)], "auth", True)

    from app.agents.graph.schedule_finalize import result_line

    state[SCHEDULE_ACCOUNTS_KEY] = {str(x.id): "x", str(threads.id): "threads"}
    line = result_line(state, {**r, "board_n": 1}, False)
    assert line.startswith("Post 1 failed on Threads (")
    assert "The account needs to be reconnected in Postory before retrying." in line
    assert line.endswith('Reconnect Threads on the Channels page, then say "retry post 1".')

    rate, _ = run_plan(str(user.id), state, _plan(action="explain_failure", list="board", position=1,
                                                  connection_ids=[str(x.id)]))
    assert rate[0]["params"]["reconnect"] is False
    assert result_line(state, {**rate[0], "board_n": 1}, False).endswith(
        'Say "retry post 1" to publish it again now, or add a time to re-schedule it.')


def test_explain_failure_on_a_post_that_did_not_fail(db, user):
    x = make_x_connection(db, user, platform_username="me_x")
    db.commit()
    state = {"_turn_message": "why did it fail?", "_timezone": "UTC", "social_connection_id": str(x.id),
             "_user_id": str(user.id), "posts": [_card(x)]}
    results, _ = run_plan(str(user.id), state, _plan(action="explain_failure", list="board", position=1))
    assert [r["code"] for r in results] == ["no_failure"]


def test_an_ai_app_chat_may_read_the_card(db, user):
    from app.services.studio_placement import MCP_ORIGIN, STUDIO_ORIGIN_KEY

    x = make_x_connection(db, user, platform_username="me_x")
    db.commit()
    state = {"_turn_message": "what's wrong with it?", "_timezone": "UTC", "social_connection_id": str(x.id),
             "_user_id": str(user.id), "posts": [_card(x)], STUDIO_ORIGIN_KEY: MCP_ORIGIN}
    results, _ = run_plan(str(user.id), state, _plan(action="show_issues", list="board", position=1))
    assert [r["code"] for r in results] == ["card_clean"]
