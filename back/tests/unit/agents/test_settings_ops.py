"""The SCHEDULE op that sets a board post's network settings.

``set_settings`` (``pipeline/schedule_settings_ops``) runs through the card's own write path, all or nothing
(``services/sessions/card_change``), on the database here: a key the account's network schema lacks, a TikTok
creator-preview field, a value its model refuses, a declaration the user did not give (D6), a community named by
name alone — each refused with its line; a community link gives its id; a setting for an account the post does
not go to adds that account first; each success leaves the turn's undo record (``setup_undo``).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, run_plan
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan
from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
from app.services.post_variants import draft_target_ids
from tests.factories import make_post, make_post_segment, make_user, make_x_connection
from tests.factories.connections import make_connection, make_threads_connection

pytestmark = pytest.mark.db

LATER = (datetime.now(timezone.utc) + timedelta(days=8)).replace(microsecond=0)


@pytest.fixture()
def user(db):
    u = make_user(db)
    db.commit()
    return u


def _accounts(*conns) -> list[dict]:
    return [{"id": str(c.id), "platform": c.platform, "username": c.platform_username} for c in conns]


def _state(main, post, *conns, message="") -> dict:
    return {"_turn_message": message, "_timezone": "UTC", "social_connection_id": str(main.id), "posts": [post],
            "_connected_accounts": _accounts(*conns), SCHEDULE_ACCOUNTS_KEY: {str(c.id): c.platform for c in conns}}


def _card(main, *targets, draft=None, **extra) -> dict:
    card = {"id": "p1", "post": "hello", "parts": None, "social_connection_id": str(main.id),
            "accounts_set": True, "updated_at": "2026-11-27T08:00:00+00:00",
            "per_connection_settings": {str(t.id): {"target": True} for t in targets}, **extra}
    if draft is not None:
        card.update(saved_draft_id=str(draft.id), saved_revision=card["updated_at"])
    return card


def _settings(*changes) -> dict:
    return {"action": "set_settings", "list": "board", "position": 1, "settings": list(changes)}


def _run(user, state, *ops):
    state["_user_id"] = str(user.id)
    return run_plan(str(user.id), state, SchedulePlan.model_validate({"operations": list(ops)}))[0]


def _line(state, r) -> str:
    from app.agents.graph.schedule_finalize import result_line

    return result_line(state, {**r, "board_n": 1}, False)


def _x_threads(db, user, **draft_kw):
    x = make_x_connection(db, user, platform_username="me_x")
    th = make_threads_connection(db, user, platform_username="me_th")
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id,
                      per_connection_settings={str(th.id): {"target": True}}, **draft_kw)
    db.commit()
    return x, th, draft


def test_ghost_on_threads_and_x_replies_from_people_i_follow_in_one_ask(db, user):
    """Journey 2: both settings land on the board, the saved draft, and the turn's undo record; each line names
    the stored value in the card's words ("Accounts you follow"), never the user's."""
    x, th, draft = _x_threads(db, user)
    card = _card(x, th, draft=draft)
    msg = "Turn on ghost for Threads, and only people I follow can reply on X"
    state = _state(x, card, x, th, message=msg)

    results = _run(user, state, _settings(
        {"key": "is_ghost", "value": "true", "value_quote": "Turn on ghost", "network": "threads"},
        {"key": "reply_settings", "value": '"following"', "value_quote": "only people I follow can reply",
         "network": "x"}))

    assert [(r["code"], r["connection_ids"]) for r in results] == [
        ("setting_set", [str(th.id)]), ("setting_set", [str(x.id)])]
    pcs = state["posts"][0]["per_connection_settings"]
    assert pcs[str(th.id)]["is_ghost"] is True and pcs[str(x.id)]["reply_settings"] == "following"
    db.expire_all()
    assert draft.per_connection_settings[str(th.id)]["is_ghost"] is True
    assert draft.per_connection_settings[str(x.id)]["reply_settings"] == "following"
    [undo] = state[TURN_SETUP_UNDO_KEY]
    assert undo["post_id"] == "p1" and undo["before"]["per_connection_settings"] == {str(th.id): {"target": True}}
    assert _line(state, results[0]) == "Post 1 — Ghost post on Threads @me_th: On."
    assert _line(state, results[1]) == "Post 1 — Who can reply on X @me_x: Accounts you follow."


def test_ghost_on_a_thread_is_refused_by_the_gate_and_holds_the_queue(db, user):
    """D9 / D4: a ghost thread is the Threads gate's refusal; the X setting of the same ask still lands, the queue
    of that post is skipped and named."""
    x, th, draft = _x_threads(db, user, is_thread=True)
    make_post_segment(db, draft, content="two", position=1)
    db.commit()
    card = _card(x, th, draft=draft, post="hello", parts=["hello", "two"], is_thread=True)
    state = _state(x, card, x, th, message="ghost it on Threads and only people I follow on X, then queue it")

    results = _run(user, state, _settings(
        {"key": "is_ghost", "value": "true", "value_quote": "ghost it on Threads", "network": "threads"},
        {"key": "reply_settings", "value": "following", "value_quote": "only people I follow", "network": "x"}),
        {"action": "schedule_next_slot", "list": "board", "position": 1})

    codes = [(r["op"], r["code"]) for r in results]
    assert codes == [("set_settings", "requires_unmet"), ("set_settings", "setting_set"),
                     ("schedule_next_slot", "skipped_setup")]
    assert results[0]["params"]["requires"] == "ghost_multipart"
    pcs = state["posts"][0]["per_connection_settings"]
    assert "is_ghost" not in pcs[str(th.id)] and pcs[str(x.id)]["reply_settings"] == "following"
    assert _line(state, results[0]).startswith("Post 1 can't be a ghost post on Threads @me_th: a ghost post is a "
                                               "single post")


def _tiktok(db, user, monkeypatch, **prefs):
    """A TikTok account whose audiences are read, its last choices ``prefs``."""
    from app.models.connection_publish_prefs import ConnectionPublishPrefs
    from app.services.connectors import tiktok

    async def creator_info(_db, _conn):
        return {"privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"]}

    monkeypatch.setattr(tiktok, "creator_info", creator_info)
    tt = make_connection(db, user, platform="tiktok", platform_username="me_tt")
    db.flush()
    if prefs:
        db.add(ConnectionPublishPrefs(connection_id=tt.id, user_id=user.id, default_settings=prefs))
    db.commit()
    return tt


def test_tiktoks_audience_is_the_users_own_choice_and_an_unknown_key_is_refused(db, user, monkeypatch):
    x = make_x_connection(db, user, platform_username="me_x")
    tt = _tiktok(db, user, monkeypatch)
    card = _card(x, tt)
    state = _state(x, card, x, tt, message="make the TikTok private and add the topic AI on X")

    results = _run(user, state, _settings(
        {"key": "privacy_level", "value": "SELF_ONLY", "value_quote": "make the TikTok private", "network": "tiktok"},
        {"key": "topic_tag", "value": "AI", "value_quote": "the topic AI", "network": "x"}))

    results = sorted(results, key=lambda r: r["code"])
    assert [r["code"] for r in results] == ["setting_set", "unknown_setting"], results
    assert "Who can view this post on TikTok @me_tt: " in _line(state, results[0])
    assert "Only you" in _line(state, results[0])
    assert _line(state, results[1]) == ("X has no topic tag setting — its settings are community, share with "
                                        "followers, who can reply.")
    assert state["posts"][0]["per_connection_settings"][str(tt.id)]["privacy_level"] == "SELF_ONLY"

    # Never picked for them: no words of theirs, no audience.
    state = _state(x, _card(x, tt), x, tt, message="post it to TikTok")
    asked = _run(user, state, _settings({"key": "privacy_level", "value": "PUBLIC_TO_EVERYONE", "value_quote": "",
                                         "network": "tiktok"}))
    assert [r["code"] for r in asked] == ["needs_value"] and "Only you can choose" in _line(state, asked[0])


def test_comments_the_account_starts_with_on_can_be_turned_off(db, user, monkeypatch):
    """The post leaves them unset, so what it goes out with is the last choice, not the network's default."""
    tt = _tiktok(db, user, monkeypatch, privacy_level="PUBLIC_TO_EVERYONE", allow_comment=True)
    state = _state(tt, _card(tt), tt, message="turn comments off")
    off = _settings({"key": "allow_comment", "value": "false", "value_quote": "turn comments off", "network": "tiktok"})
    assert [r["code"] for r in _run(user, state, off)] == ["setting_set"]
    assert state["posts"][0]["per_connection_settings"][str(tt.id)]["allow_comment"] is False
    state = _state(tt, _card(tt), tt, message="allow comments")
    on = _settings({"key": "allow_comment", "value": "true", "value_quote": "allow comments", "network": "tiktok"})
    assert [r["code"] for r in _run(user, state, on)] == ["setting_unchanged"]


def test_a_bluesky_custom_reply_gate_and_its_groups_in_one_ask_are_set_together(db, user):
    """"only my followers can reply" on Bluesky is a custom gate plus its groups — one at a
    time the gate failed (no groups) and the groups were dropped (no gate)."""
    bsky = make_connection(db, user, platform="bluesky", platform_username="me_bs")
    db.commit()
    msg = "only my followers can reply on Bluesky"
    state = _state(bsky, _card(bsky, bsky), bsky, message=msg)

    results = _run(user, state, _settings(
        {"key": "reply_gate", "value": '"custom"', "value_quote": "only my followers can reply", "network": "bluesky"},
        {"key": "reply_allow", "value": '["follower"]', "value_quote": "only my followers can reply",
         "network": "bluesky"}))

    assert [r["code"] for r in results] == ["setting_set", "setting_set"]
    stored = state["posts"][0]["per_connection_settings"][str(bsky.id)]
    assert stored["reply_gate"] == "custom" and stored["reply_allow"] == ["follower"]


def test_a_value_the_schema_refuses_is_settings_invalid_with_its_field_errors(db, user):
    x, th, draft = _x_threads(db, user)
    state = _state(x, _card(x, th, draft=draft), x, th, message="only my friends can reply on X")

    [r] = _run(user, state, _settings(
        {"key": "reply_settings", "value": "friends", "value_quote": "only my friends can reply", "network": "x"}))

    assert (r["code"], r["params"]["key"]) == ("settings_invalid", "reply_settings")
    assert r["params"]["fields"]["errors"][0]["field"] == "reply_settings"
    assert _line(state, r) == ("X @me_x doesn't take that who can reply — it takes Everyone, Accounts you follow, "
                               "Only accounts you mention, Your subscribers or Verified accounts.")


def test_an_unquoted_declaration_is_never_set(db, user):
    """D6: YouTube privacy only from the user's own words this turn — the planner's guess asks instead."""
    x = make_x_connection(db, user)
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    db.commit()
    state = _state(x, _card(x, yt), x, yt, message="set it up for YouTube")

    [r] = _run(user, state, _settings(
        {"key": "privacy_status", "value": "public", "value_quote": "public", "network": "youtube"}))

    assert (r["code"], r["params"]["declaration"]) == ("needs_value", True)
    assert _line(state, r) == ("Only you can choose the privacy for YouTube @me_yt: tell me which — Public, Unlisted "
                               "or Private.")
    assert "privacy_status" not in state["posts"][0]["per_connection_settings"][str(yt.id)]


def test_a_community_link_gives_its_id_and_a_name_alone_asks_for_the_link(db, user):
    x, th, draft = _x_threads(db, user)
    link = "https://x.com/i/communities/1900000000000000001"
    state = _state(x, _card(x, th, draft=draft), x, th, message=f"post this in my {link} community on X")

    [r] = _run(user, state, _settings({"key": "community_id", "value": link, "value_quote": link, "network": "x"}))

    assert (r["code"], r["params"]["value"]) == ("setting_set", "1900000000000000001")
    db.expire_all()
    assert draft.per_connection_settings[str(x.id)]["community_id"] == "1900000000000000001"
    assert draft.community_id == "1900000000000000001"  # the main account's own column too, as the card writes it

    state = _state(x, state["posts"][0], x, th, message="post it in my Build in Public community on X")
    [r] = _run(user, state, _settings({"key": "community_id", "value": "Build in Public",
                                       "value_quote": "Build in Public", "network": "x"}))
    assert r["code"] == "needs_community_link"
    assert _line(state, r).startswith("Send me the community's link")


def test_a_setting_for_an_account_the_post_lacks_adds_it_first(db, user):
    """Journey 3: an X post, "add a YouTube title: …" → the one YouTube account is ticked and holds the title."""
    x = make_x_connection(db, user, platform_username="me_x")
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    draft = make_post(db, user, content="hello", status="draft", social_connection_id=x.id)
    db.commit()
    state = _state(x, _card(x, draft=draft), x, yt, message="Add a YouTube title: How we ship weekly")

    results = _run(user, state, _settings({"key": "title", "value": "How we ship weekly",
                                           "value_quote": "How we ship weekly", "network": "youtube"}))

    assert [(r["op"], r["code"]) for r in results] == [("set_accounts", "accounts_set"), ("set_settings", "setting_set")]
    assert results[0]["params"]["added"] == [str(yt.id)]
    db.expire_all()
    assert draft_target_ids(draft) == [str(x.id), str(yt.id)]
    assert draft.per_connection_settings[str(yt.id)]["title"] == "How we ship weekly"
    assert state[TURN_SETUP_UNDO_KEY][0]["before"]["per_connection_settings"] == {}
    assert "- Added" in _line(state, results[0])  # S2b's line (its preview-network naming is its own)
    from app.agents.graph.reply_language import unmark

    assert unmark(_line(state, results[1])) == "Post 1 — Title on YouTube @me_yt: “How we ship weekly”."


def test_several_or_no_accounts_on_the_network_ask(db, user):
    x = make_x_connection(db, user)
    y1 = make_connection(db, user, platform="youtube", platform_username="yt_one")
    y2 = make_connection(db, user, platform="youtube", platform_username="yt_two")
    db.commit()
    state = _state(x, _card(x), x, y1, y2, message="Add a YouTube title: Ship it")
    [r] = _run(user, state, _settings({"key": "title", "value": "Ship it", "value_quote": "Ship it",
                                       "network": "youtube"}))
    assert (r["code"], sorted(r["params"]["handles"])) == ("needs_account", ["yt_one", "yt_two"])

    state = _state(x, _card(x), x, message="Add a Pinterest title: Ship it")
    [r] = _run(user, state, _settings({"key": "title", "value": "Ship it", "value_quote": "Ship it",
                                       "network": "pinterest"}))
    assert r["code"] == "needs_account"
    assert _line(state, r) == ("You have no Pinterest account connected — connect one on the Channels page, then "
                               "ask me again.")


def test_d7_a_neutral_setting_takes_every_x_account_and_a_community_asks_which(db, user):
    a = make_x_connection(db, user, platform_username="x_a")
    b = make_x_connection(db, user, platform_username="x_b")
    db.commit()
    msg = "only people I follow can reply on X, and post it in x.com/i/communities/123456"
    state = _state(a, _card(a, b), a, b, message=msg)

    results = _run(user, state, _settings(
        {"key": "reply_settings", "value": "following", "value_quote": "only people I follow can reply on X",
         "network": "x"},
        {"key": "community_id", "value": "x.com/i/communities/123456", "value_quote": "x.com/i/communities/123456",
         "network": "x"}))

    by_code = {r["code"]: r for r in results}
    assert sorted(by_code["setting_set"]["connection_ids"]) == sorted([str(a.id), str(b.id)])
    assert by_code["needs_account"]["params"]["handles"] == ["x_a", "x_b"]


def test_generated_title_is_fitted_and_a_planners_own_value_never_used(db, user, monkeypatch):
    """generate=true: the value is the fast model's, fitted to YouTube's 100 characters; what the planner put
    in value is replaced."""
    import asyncio

    from app.agents.graph.pipeline import schedule_settings

    calls = []

    class _LLM:
        async def complete(self, prompt, **kw):
            calls.append(kw["purpose"])
            return {"value": "How we ship every single week " * 6}

    monkeypatch.setattr("app.services.llm.get_llm_client", lambda: _LLM())
    x = make_x_connection(db, user)
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    db.commit()
    state = _state(x, _card(x, yt), x, yt, message="write a title for YouTube")
    state["_user_id"] = str(user.id)
    plan = SchedulePlan.model_validate({"operations": [_settings(
        {"key": "title", "generate": True, "value": "planner's own", "network": "youtube"})]})

    plan = asyncio.run(schedule_settings.fill_generated(state, plan))
    value = plan.operations[0].settings[0].value
    assert calls == ["settings_generate"] and "planner" not in value and len(value) <= 102

    [r] = run_plan(str(user.id), state, plan)[0]
    assert (r["code"], r["params"]["generated"]) == ("setting_set", True)
    assert len(state["posts"][0]["per_connection_settings"][str(yt.id)]["title"]) <= 100


def test_a_title_the_agent_shortened_says_so_set_or_already_there_and_no_flag_says_nothing(db, user):
    """Chat v2 marks the user's own title it cut to the network's limit; code says it."""
    x = make_x_connection(db, user)
    yt = make_connection(db, user, platform="youtube", platform_username="me_yt")
    db.commit()
    note = " (shortened to fit YouTube's 100-character limit)."

    def change(**extra):
        return _settings({"key": "title", "value": '"Ship it"', "value_quote": "title: Ship it", "network": "youtube",
                          **extra})

    state = _state(x, _card(x, yt), x, yt, message="title: Ship it")
    [was_set] = _run(user, state, change(shortened=True))
    [same] = _run(user, state, change(shortened=True))
    assert (was_set["code"], same["code"]) == ("setting_set", "setting_unchanged")
    assert _line(state, was_set).endswith(note) and _line(state, same).endswith(note)
    [plain] = _run(user, state, change())
    assert "shortened" not in _line(state, plain)
    state = _state(x, _card(x, yt), x, yt, message="title: Ship it")
    [plain] = _run(user, state, change())
    assert plain["code"] == "setting_set" and "shortened" not in _line(state, plain)
    # A setting that is no title on a network with a limit: the flag says nothing.
    state = _state(x, _card(x, yt), x, yt, message="only people I follow can reply on X")
    [other] = _run(user, state, _settings({"key": "reply_settings", "value": "following", "network": "x",
                                           "value_quote": "only people I follow can reply on X", "shortened": True}))
    assert other["code"] == "setting_set" and "shortened" not in _line(state, other)
    assert "shortened" not in str(SchedulePlan.model_json_schema())  # the older planner's grammar has no such field


def test_an_option_the_users_words_do_not_name_asks_with_the_cards_labels_and_stores_nothing(db, user):
    """"let followers reply on X" names no X option (following is the accounts YOU follow): the
    planner leaves the value empty, code lists the options by the card's labels and changes nothing."""
    x, th, draft = _x_threads(db, user)
    card = _card(x, th, draft=draft)
    state = _state(x, card, x, th, message="let followers reply on X")

    [r] = _run(user, state, _settings(
        {"key": "reply_settings", "value": "", "value_quote": "let followers reply", "network": "x"}))

    assert (r["ok"], r["code"]) == (False, "needs_value")
    assert _line(state, r) == ("What should the who can reply on X @me_x be? It takes Everyone, Accounts you follow, "
                               "Only accounts you mention, Your subscribers or Verified accounts.")
    assert state["posts"][0] == card and not state.get(TURN_SETUP_UNDO_KEY)
    db.refresh(draft)
    assert "reply_settings" not in (draft.per_connection_settings.get(str(x.id)) or {})


def test_every_option_of_every_network_has_the_cards_word():
    """A reply names a stored value as the card does: every enum value a network's settings schema offers (TikTok's
    creator-preview fields aside, never set by chat) has its word in ``_CARD_WORDS``."""
    from app.agents.graph.pipeline import schedule_settings as specs
    from app.services.networks.registry import PROVIDERS

    missing = []
    for platform in PROVIDERS:
        for key, spec in specs.field_specs(platform).items():
            plain = specs._plain_spec(spec)
            values = plain.get("enum") or (plain.get("items") or {}).get("enum") or []
            missing += [f"{platform}.{key}={v}" for v in values if specs.option_label(platform, key, v) is None]
            if specs.card_label(platform, key) == specs.label(platform, key).capitalize() and \
                    f"{platform}.{key}" not in specs._CARD_WORDS:
                missing.append(f"{platform}.{key}")
    assert missing == []
    assert specs.value_label("x", "reply_settings", "following") == "Accounts you follow"
    assert specs.value_label("x", "reply_settings", None) == "default (Everyone)"
    assert specs.value_label("threads", "is_ghost", True) == "On"
