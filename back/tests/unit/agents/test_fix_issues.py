"""(journeys 6 and 7): "fix them", and a line when a post won't go out.

``fix_issues`` (``pipeline/schedule_fix_ops``) plans each fix from the card's issue codes: an over-limit text is
shortened by the edit chain's writer (faked here: it needs a node's ``ctx.run_node``), or split by the card's Fit
when the user asked for a thread; a missing title is written by S3's generate path; a D6 declaration, a board of
several, media, a reconnect and no channel are ONE question — never filled, never an image. Billed only when the
writer ran. ``pipeline/blocker_line`` ends a create, edit or setup turn with one line naming what holds a changed
post back. Also the owed items from S2b/S6: the shared-text reply's true facts, one line per account, preview
networks named, the History copy's own versions, and a mixed edit + setup turn's text change.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from app.agents.graph.pipeline import schedule_fix_ops as fix
from app.agents.graph.pipeline.blocker_line import line_for
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
from app.agents.graph.pipeline.schedule_schemas import SchedulePlan

X, TH, YT, PIN, LI = ("11111111-1111-1111-1111-111111111111", "33333333-3333-3333-3333-333333333333",
                      "44444444-4444-4444-4444-444444444444", "55555555-5555-5555-5555-555555555555",
                      "66666666-6666-6666-6666-666666666666")
ACCOUNTS = {X: {"platform": "x", "limit": 280}, TH: {"platform": "threads", "limit": 500},
            YT: {"platform": "youtube", "limit": 5000}, PIN: {"platform": "pinterest", "limit": 500},
            LI: {"platform": "linkedin", "limit": 3000}}


def _state(**extra) -> dict:
    accounts = [{"id": X, "platform": "x", "username": "me"}, {"id": TH, "platform": "threads", "username": "me_th"},
                {"id": YT, "platform": "youtube", "username": "me_yt"},
                {"id": PIN, "platform": "pinterest", "username": "me_pin"},
                {"id": LI, "platform": "linkedin", "username": "me_li"}]
    return {"_connected_accounts": accounts, "_timezone": "UTC",
            SCHEDULE_ACCOUNTS_KEY: {a["id"]: a["platform"] for a in accounts}, **extra}


def _issue(cid, code, field="connection_id", kind="text", message="") -> dict:
    return {"account_id": cid, "code": code, "field": field, "kind": kind, "message": message}


# -- each issue code -> its planned fix or question ----------------------------------------------
def test_each_issue_code_plans_its_fix_or_one_question(monkeypatch):
    from app.agents.graph.pipeline import schedule_settings

    monkeypatch.setattr(schedule_settings, "choices_of", lambda state, cid: [{"value": "b1", "label": "Ideas"}]
                        if cid == PIN else None)
    issues = [_issue(X, "text_too_long", "parts[0].text"),
              _issue(YT, "setting_required", "settings.title", "settings"),
              _issue(YT, "setting_required", "settings.privacy_status", "settings"),
              _issue(YT, "setting_required", "settings.made_for_kids", "settings"),
              _issue(YT, "media_required", "media", "media", "YouTube Video requires media."),
              _issue(PIN, "setting_required", "settings.board_id", "settings"),
              _issue(TH, "reconnect_required", kind="reconnect"),
              _issue(None, "no_channel", kind="accounts")]
    planned = fix.plan_fixes(_state(), issues, ACCOUNTS, split=False)
    assert planned["shorten"] == [X] and planned["split"] == []
    assert planned["generate"] == [(YT, "title")]
    assert planned["choice"] == [(PIN, "board_id")]  # one board: that board
    asked = [(i["account_id"], i["kind"], i.get("key")) for i in planned["ask"]]
    # D6: privacy and made-for-kids are asked with their options, never written or filled.
    assert asked == [(YT, "choice", "privacy_status"), (YT, "choice", "made_for_kids"), (YT, "media", None),
                     (TH, "reconnect", None), (None, "no_channel", None)]
    assert "private" in planned["ask"][0]["options"]


def test_a_board_of_several_is_asked_and_a_thread_ask_splits_only_where_threads_go(monkeypatch):
    from app.agents.graph.pipeline import schedule_settings

    monkeypatch.setattr(schedule_settings, "choices_of", lambda state, cid: [
        {"value": "b1", "label": "Ideas"}, {"value": "b2", "label": "Work"}])
    issues = [_issue(PIN, "setting_required", "settings.board_id", "settings"),
              _issue(X, "text_too_long", "parts[0].text"), _issue(LI, "text_too_long", "parts[0].text")]
    planned = fix.plan_fixes(_state(), issues, ACCOUNTS, split=True)
    assert planned["split"] == [X] and planned["shorten"] == [LI]  # LinkedIn takes no threads: shortened
    assert planned["ask"] == [{"account_id": PIN, "kind": "account_choice", "key": "board_id", "platform": "pinterest",
                               "options": ["Ideas", "Work"]}]


def test_the_question_is_one_line_per_account_with_options_and_no_image():
    state = _state()
    items = fix.plan_fixes(state, [_issue(YT, "setting_required", "settings.privacy_status", "settings"),
                                   _issue(YT, "media_required", "media", "media", "YouTube Video requires media."),
                                   _issue(TH, "reconnect_required", kind="reconnect")], ACCOUNTS, False)["ask"]
    line = fix.fix_line(state, {"op": "fix_issues", "code": "fix_needs_you", "ok": False, "board_n": 1,
                                "connection_ids": [YT, TH], "params": {"items": items}}, False)
    assert line.splitlines()[0] == "To finish post 1, I need you for:"
    assert "- YouTube @me_yt: privacy — " in line and "public" in line
    assert "- YouTube @me_yt: YouTube Video requires media — add it on the card (I won't make one unless you ask)." \
        in line
    assert "- Threads @me_th: reconnect it on the Channels page." in line
    assert line.endswith("Tell me and I'll set them.")


# -- the ask block: its tail, one for the posts that need the same -----------------------
MEDIA = {"account_id": YT, "kind": "media", "code": "media_required", "message": "YouTube Video requires media."}
RECONNECT = {"account_id": TH, "kind": "reconnect", "code": "reconnect_required", "message": ""}
CHOICE = {"account_id": YT, "kind": "choice", "key": "privacy_status", "platform": "youtube",
          "options": "private, public"}
BOARD = {"account_id": PIN, "kind": "account_choice", "key": "board_id", "platform": "pinterest", "options": ["Ideas"]}
OTHER = {"account_id": X, "kind": "other", "code": "too_many_links", "message": "Too many links."}
NO_CHANNEL_ITEM = {"account_id": None, "kind": "no_channel"}
TAIL = "Tell me and I'll set them."


def _ask(n, *items) -> dict:
    return {"op": "fix_issues", "code": "fix_needs_you", "ok": False, "session_post_id": f"p{n}",
            **({"board_n": n} if n else {}), "params": {"items": list(items)}}


def _composed(state, *results) -> str:
    """The reply's text, the same for each caller of ``compose``."""
    from copy import deepcopy

    from app.agents.graph.schedule_finalize import compose, uk_template

    given = deepcopy(list(results))
    texts = {compose(state, given, {}, uk, slotted=slotted)[0] for uk in (False, True) for slotted in (False, True)}
    assert given == list(results)  # the cards, the facts and the blocker line read the results unmerged
    [text] = texts
    assert uk_template(state, given, {}) == (text, {})  # English only: every paragraph paired, none pinned
    return text


@pytest.mark.parametrize("items, told", [
    ([MEDIA], False), ([RECONNECT], False), ([MEDIA, RECONNECT], False), ([MEDIA, CHOICE], True), ([CHOICE], True),
    ([BOARD], True), ([OTHER], True), ([NO_CHANNEL_ITEM], True)])
def test_the_block_offers_to_set_only_what_an_answer_in_words_sets(items, told):
    line = fix.fix_line(_state(), _ask(1, *items), False)
    assert line.startswith("To finish post 1, I need you for:\n- ") and line.endswith(TAIL) is told
    assert (TAIL in line) is told


def test_posts_that_need_the_same_share_one_block():
    ask = "- YouTube @me_yt: YouTube Video requires media — add it on the card (I won't make one unless you ask)."
    assert _composed(_state(), _ask(1, MEDIA), _ask(2, MEDIA)) == (
        f"To finish posts 1 and 2, I need you for:\n{ask}")
    assert _composed(_state(), _ask(1, MEDIA), _ask(2, MEDIA), _ask(3, MEDIA)).startswith("To finish posts 1–3, I ")
    both = _composed(_state(), _ask(1, CHOICE, MEDIA), _ask(3, MEDIA, CHOICE))
    assert both.startswith("To finish posts 1 and 3, I need you for:\n") and both.count(TAIL) == 1
    assert both.count("- YouTube @me_yt") == 2


def test_posts_that_need_different_things_or_have_no_number_keep_their_blocks():
    other_account = {**MEDIA, "account_id": X}
    for a, b in ((MEDIA, RECONNECT), (MEDIA, other_account), (MEDIA, {**MEDIA, "message": "One video at most."})):
        text = _composed(_state(), _ask(1, a), _ask(2, b))
        assert "To finish post 1, I need you for:" in text and "To finish post 2, I need you for:" in text
    text = _composed(_state(), _ask(1, MEDIA), _ask(None, MEDIA), _ask(2, MEDIA))
    assert text.count("To finish ") == 2
    assert "To finish posts 1 and 2, I need you for:" in text and "To finish that post, I need you for:" in text


def test_several_posts_on_no_account_are_asked_for_once():
    assert _composed(_state(), _ask(1, NO_CHANNEL_ITEM), _ask(2, NO_CHANNEL_ITEM)) == (
        "To finish posts 1 and 2, I need you for:\n- They go to no account yet: pick a channel on their cards, or "
        f"tell me which accounts they should go to.\n\n{TAIL}")
    assert _composed(_state(_connected_accounts=[]), _ask(1, NO_CHANNEL_ITEM), _ask(2, NO_CHANNEL_ITEM)) == (
        "To finish posts 1 and 2, I need you for:\n- They go to no account yet: connect a channel in "
        "[Channels](/settings/channels).")


# -- the op end to end (the writer faked), billing ------------------------------------------------
def _ctx(state):
    return SimpleNamespace(state=state)


def _fixture(monkeypatch, issues, *, title="How we ship weekly"):
    """The card read and the writer faked; the settings write recorded."""
    calls: dict = {"shorten": [], "write": []}
    monkeypatch.setattr(fix, "_read", lambda user_id, state, entry, named, split=False: {"issues": issues, "accounts": ACCOUNTS})

    async def fake_shorten(ctx, op, post_id, ids, accounts):
        calls["shorten"].append(ids)
        return [fix._result(op, "text_shortened", True, session_post_id=post_id, connection_ids=[i],
                            params={"length": 270, "limit": 280, "notes": []}) for i in ids]

    def fake_write(user_id, state, op, post_id, split, settings_op, accounts):
        calls["write"].append((split, settings_op))
        return [{"op": "set_settings", "ok": True, "code": "setting_set", "session_post_id": post_id,
                 "connection_ids": [c.connection_ids[0]], "params": {"key": c.key, "network": "youtube",
                                                                    "value": c.value, "generated": c.generate}}
                for c in (settings_op.settings if settings_op else [])]

    async def fake_fill(state, plan):
        ops = [op.model_copy(update={"settings": [c.model_copy(update={"value": f'"{title}"'}) if c.generate else c
                                                  for c in op.settings]}) for op in plan.operations]
        return plan.model_copy(update={"operations": ops})

    monkeypatch.setattr(fix, "_shorten", fake_shorten)
    monkeypatch.setattr(fix, "_write", fake_write)
    monkeypatch.setattr("app.agents.graph.pipeline.schedule_settings.fill_generated", fake_fill)
    monkeypatch.setattr("app.agents.graph.pipeline.schedule.run_plan", lambda user_id, state, plan: ([], {}))
    return calls


def _run(state, *ops):
    plan = SchedulePlan.model_validate({"operations": list(ops)})
    return asyncio.run(fix.run_with_fixes(_ctx(state), "u1", plan))[0]


def test_fix_them_shortens_writes_the_title_and_asks_the_rest_and_bills(monkeypatch):
    issues = [_issue(X, "text_too_long", "parts[0].text"),
              _issue(YT, "setting_required", "settings.title", "settings"),
              _issue(YT, "setting_required", "settings.made_for_kids", "settings"),
              _issue(TH, "reconnect_required", kind="reconnect")]
    calls = _fixture(monkeypatch, issues)
    state = _state(posts=[{"id": "p1", "post": "x" * 300}], _user_id="u1", _turn_message="fix them")
    results = _run(state, {"action": "fix_issues", "list": "board", "position": 1})
    assert [r["code"] for r in results] == ["text_shortened", "setting_set", "fix_needs_you"]
    assert calls["shorten"] == [[X]]
    [(split, settings_op)] = calls["write"]
    # Only the title is written; made_for_kids (D6) is never among the changes.
    assert split == [] and [(c.key, c.generate) for c in settings_op.settings] == [("title", True)]
    assert fix.writer_ran(results) is True


def test_a_split_a_title_or_a_question_alone_keeps_the_turn_free(monkeypatch):
    calls = _fixture(monkeypatch, [_issue(X, "text_too_long", "parts[0].text"),
                                   _issue(YT, "setting_required", "settings.title", "settings")])
    state = _state(posts=[{"id": "p1"}], _user_id="u1", _turn_message="split it into a thread and fix the rest")
    results = _run(state, {"action": "fix_issues", "list": "board", "position": 1,
                           "split_quote": "split it into a thread"})
    assert calls["shorten"] == [] and calls["write"][0][0] == [X]  # the card's Fit, no writer
    assert fix.writer_ran(results) is False
    assert fix.writer_ran([{"op": "fix_issues", "ok": False, "code": "text_not_fixed"}]) is False


def test_an_unquoted_split_ask_shortens_and_a_clean_card_has_nothing_to_fix(monkeypatch):
    calls = _fixture(monkeypatch, [_issue(X, "text_too_long", "parts[0].text")])
    state = _state(posts=[{"id": "p1"}], _user_id="u1", _turn_message="fix them")
    _run(state, {"action": "fix_issues", "list": "board", "position": 1, "split_quote": "split it into a thread"})
    assert calls["shorten"] == [[X]]  # "split" is not the user's words this turn

    _fixture(monkeypatch, [])
    [r] = _run(state, {"action": "fix_issues", "list": "board", "position": 1})
    assert r["code"] == "fix_nothing"
    assert fix.fix_line(state, {**r, "board_n": 1}, False) == "Post 1 has nothing to fix — it can go out as it is."


def test_the_fix_runs_first_and_the_turns_undo_starts_before_it(monkeypatch):
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY

    _fixture(monkeypatch, [_issue(YT, "setting_required", "settings.title", "settings")])
    seen = []

    def later_run_plan(user_id, state, plan):
        seen.append([o.action for o in plan.operations])
        state[TURN_SETUP_UNDO_KEY] = [{"post_id": "p1", "before": {"per_connection_settings": {"later": 1}},
                                       "cancelled": []}]
        return [{"op": "schedule_next_slot", "ok": True, "code": "queued"}], {}

    monkeypatch.setattr("app.agents.graph.pipeline.schedule.run_plan", later_run_plan)
    state = _state(posts=[{"id": "p1", "per_connection_settings": {"before": 1}}], _user_id="u1",
                   _turn_message="fix them and queue it")
    results = _run(state, {"action": "schedule_next_slot", "list": "board", "position": 1},
                   {"action": "fix_issues", "list": "board", "position": 1})
    assert seen == [["schedule_next_slot"]] and [r["code"] for r in results] == ["setting_set", "queued"]
    [row] = state[TURN_SETUP_UNDO_KEY]
    assert row["before"]["per_connection_settings"] == {"before": 1}  # the post as the turn found it


def test_finalize_bills_only_a_turn_whose_fix_shortened_a_text():
    from app.agents.graph.schedule_finalize import result_line

    state = _state()
    shortened = {"op": "fix_issues", "ok": True, "code": "text_shortened", "board_n": 1, "connection_ids": [X],
                 "params": {"length": 268, "limit": 280, "notes": []}}
    assert result_line(state, shortened, False) == "Post 1, X @me: shortened to 268 characters to fit its 280 limit."
    assert fix.writer_ran([shortened]) and not fix.writer_ran([{**shortened, "code": "text_split"}])


# -- the blocker line ---------------------------------------------------------------------------
def test_the_blocker_line_names_each_held_account_once_and_none_without_issues():
    state = _state()
    issues = [_issue(TH, "reconnect_required", kind="reconnect"),
              _issue(YT, "setting_required", "settings.privacy_status", "settings"),
              _issue(YT, "setting_required", "settings.made_for_kids", "settings"),
              _issue(X, "text_too_long", "parts[0].text"), _issue(X, "text_too_long", "parts[1].text")]
    assert line_for(state, [("post 2", issues)]) == (
        'Heads-up: post 2 can\'t go out yet on Threads @me_th (needs a reconnect), YouTube @me_yt (needs its privacy, '
        'needs its made for kids) and X @me (too long) — say [[FIX_THEM]] and I\'ll fix what I can.')
    assert line_for(state, [("post 1", []), ("post 2", [])]) == ""
    assert line_for(state, [("the new post", [{"code": "no_channel", "kind": "accounts", "account_id": None}])]) \
        == 'Heads-up: the new post goes to no account yet — pick a channel on its card.'


def test_a_post_on_no_account_names_the_users_own_step_never_fix_them():
    """A newcomer with no channel was sent into a charged "fix them" turn that fixed nothing."""
    from app.agents.graph.pipeline.schedule_card_ops import card_line

    none = [{"code": "no_channel", "kind": "accounts", "account_id": None}]
    nobody, unread = _state(_connected_accounts=[]), _state(_connected_accounts=None, _user_id=None)
    some = _state()
    assert line_for(nobody, [("the new post", none)]) == (
        "Heads-up: the new post goes to no account yet — connect a channel in [Channels](/settings/channels) to "
        "publish or schedule it.")
    assert line_for(nobody, [("post 1", none), ("post 2", none)]).endswith(" to publish or schedule them.")
    assert line_for(some, [("post 1", none), ("post 2", none)]) == (
        "Heads-up: posts 1 and 2 go to no account yet — pick a channel on their cards.")
    assert "Channels" not in line_for(unread, [("post 1", none)])  # an unread list claims nothing
    # Beside another issue the line still offers it.
    long = [_issue(X, "text_too_long", "parts[0].text")]
    assert line_for(some, [("post 1", none), ("post 2", long)]).endswith("say [[FIX_THEM]] and I'll fix what I can.")
    # "fix them" and "what's wrong with it?" answer alike; the composer's "Write for" moves no post.
    ask = {"op": "fix_issues", "ok": False, "code": "fix_needs_you", "board_n": 1,
           "params": {"items": [{"account_id": None, "kind": "no_channel"}]}}
    assert fix.fix_line(nobody, ask, False) == (
        "To finish post 1, I need you for:\n- It goes to no account yet: connect a channel in "
        "[Channels](/settings/channels).")
    assert "pick a channel on its card" in fix.fix_line(some, ask, False)
    shown = {"op": "show_issues", "code": "card_issues", "board_n": 1, "params": {"issues": none}}
    assert "[Channels](/settings/channels)" in card_line(nobody, shown, False)
    assert "tick one on its card" in card_line(some, shown, False)
    assert not any("Write for" in t for t in (line_for(nobody, [("post 1", none)]), fix.fix_line(nobody, ask, False),
                                              fix.fix_line(some, ask, False), card_line(nobody, shown, False)))


def test_posts_held_for_the_same_reasons_on_the_same_accounts_share_one_clause():
    """Three posts blocked alike read as three identical clauses."""
    state = _state()
    yt = [_issue(YT, "media_required", "media", "media"), _issue(YT, "setting_required", "settings.title", "settings")]
    x = [_issue(X, "text_too_long", "parts[0].text")]
    none = [{"code": "no_channel", "kind": "accounts", "account_id": None}]
    held = "can't go out yet on YouTube @me_yt (needs media, needs its title)"
    tail = " — say [[FIX_THEM]] and I'll fix what I can."

    def line(*posts):
        return line_for(state, list(posts))

    assert line(("post 1", yt), ("post 2", yt), ("post 3", yt)) == f"Heads-up: posts 1–3 {held}{tail}"
    assert line(("post 1", yt), ("post 2", []), ("post 3", yt)) == f"Heads-up: posts 1 and 3 {held}{tail}"
    assert line(("post 1", yt), ("post 2", yt)) == f"Heads-up: posts 1 and 2 {held}{tail}"
    assert line(*[(f"post {n}", yt) for n in (1, 2, 3, 5, 9, 10)]) == f"Heads-up: posts 1–3, 5, 9 and 10 {held}{tail}"
    assert line(("post 1", none)) == "Heads-up: post 1 goes to no account yet — pick a channel on its card."
    # The reasons read in another order are the same; another reason or another account is its own clause, by number.
    assert line(("post 3", x), ("post 2", yt[::-1]), ("post 1", yt), ("post 4", yt[:1]), ("post 5", [*yt, *x])) == (
        "Heads-up: posts 1 and 2 can't go out yet on YouTube @me_yt (needs its title, needs media); "
        "post 3 can't go out yet on X @me (too long); post 4 can't go out yet on YouTube @me_yt (needs media); "
        f"post 5 can't go out yet on YouTube @me_yt (needs media, needs its title) and X @me (too long){tail}")
    # A post off the board has no number to share; the reconnect-only tail stays.
    assert line(("the new post", yt), ("post 1", yt)) == f"Heads-up: post 1 {held}; the new post {held}{tail}"
    reconnect = [_issue(TH, "reconnect_required", kind="reconnect")]
    assert line(("post 1", reconnect), ("post 2", reconnect)) == (
        "Heads-up: posts 1 and 2 can't go out yet on Threads @me_th (needs a reconnect) — reconnect it on the "
        "Channels page.")


def test_a_text_or_settings_blocker_names_its_real_cause():
    """A YouTube description with "<" read "its text"; every code but the mapped ones says the server's words."""
    from app.agents.graph.pipeline.blocker_line import _why

    state = _state()
    said = {(code, field): _why(state, _issue(YT, code, field, kind, message)) for code, field, kind, message in (
        ("description_too_long", "content", "text", "A YouTube description takes up to 5,000 bytes."),
        ("description_angle_brackets", "content", "text", "A YouTube description can't contain < or >."),
        ("capability_unsupported", "connection", "text", "YouTube doesn't allow thread parts."),
        ("too_many_parts", "parts", "text", "Multipart posts support at most 25 parts"),
        ("title_invalid", "settings.title", "settings", "A YouTube title takes up to 100 characters, without < or >."),
        ("ghost_multipart", "settings.is_ghost", "settings", "Threads ghost posts cannot be multipart"),
        ("empty_part", "parts[0].text", "text", "Every multipart part must contain text"),
        ("empty_part", "parts[1].text", "text", "Every multipart part must contain text"),
        ("no_parts", "parts", "text", "Post must contain at least one part"),
        ("text_too_long", "parts[0].text", "text", "X text exceeds 280 characters in part 1"),
        ("network_paused", "connection_id", "accounts", "Paused"),
    )}
    assert list(said.values()) == [
        "A YouTube description takes up to 5,000 bytes", "A YouTube description can't contain < or >",
        "YouTube doesn't allow thread parts", "Multipart posts support at most 25 parts",
        "A YouTube title takes up to 100 characters, without < or >", "Threads ghost posts cannot be multipart",
        "needs text", "part 2 needs text", "needs text", "too long", "not posting now"]


def test_empty_text_that_only_waits_for_media_is_no_reason_of_its_own():
    state = _state()
    empty, media = _issue(YT, "empty_part", "parts[0].text"), _issue(YT, "media_required", "media", "media")
    assert "YouTube @me_yt (needs media) —" in line_for(state, [("post 1", [empty, media])])
    # Media alone doesn't clear it: a network that needs words, a later part, another account's media.
    li = [_issue(LI, "empty_part", "parts[0].text"), _issue(LI, "media_required", "media", "media")]
    assert "(needs text, needs media)" in line_for(state, [("post 1", li)])
    assert "(part 2 needs text, needs media)" in line_for(
        state, [("post 1", [_issue(YT, "empty_part", "parts[1].text"), media])])
    assert "X @me (needs text) and YouTube @me_yt (needs media)" in line_for(
        state, [("post 1", [_issue(X, "empty_part", "parts[0].text"), media])])


def test_a_line_of_reconnects_only_points_to_the_channels_page_not_to_fix_them():
    state = _state()
    reconnect = lambda cid: _issue(cid, "reconnect_required", kind="reconnect")  # noqa: E731
    assert line_for(state, [("post 1", [reconnect(TH)])]) == (
        "Heads-up: post 1 can't go out yet on Threads @me_th (needs a reconnect) — reconnect it on the Channels page.")
    # The same account holding two posts is still one account to reconnect.
    assert line_for(state, [("post 1", [reconnect(TH)]), ("post 2", [reconnect(TH)])]).endswith(
        "(needs a reconnect) — reconnect it on the Channels page.")
    assert line_for(state, [("post 1", [reconnect(TH), reconnect(X)])]) == (
        "Heads-up: post 1 can't go out yet on Threads @me_th (needs a reconnect) and X @me (needs a reconnect) — "
        "reconnect them on the Channels page.")
    assert line_for(state, [("post 1", [reconnect(TH)]), ("post 2", [reconnect(X)])]).endswith(
        "— reconnect them on the Channels page.")
    # Any other mix keeps the "fix them" tail: a reconnect beside a fixable issue, on one post or across posts.
    tail = ' — say [[FIX_THEM]] and I\'ll fix what I can.'
    assert line_for(state, [("post 1", [reconnect(TH), _issue(X, "text_too_long", "parts[0].text")])]).endswith(tail)
    assert line_for(state, [("post 1", [reconnect(TH)]), ("post 2", [_issue(X, "text_too_long", "parts[0].text")])]) \
        .endswith(tail)
    assert line_for(state, [("post 1", [reconnect(TH)]),
                            ("post 2", [{"code": "no_channel", "kind": "accounts", "account_id": None}])]).endswith(tail)


def test_the_setup_line_reads_only_posts_a_setup_op_changed_and_no_other_op_answered(monkeypatch):
    from app.agents.graph.pipeline import blocker_line

    read = []

    def fake_read(user_id, state, posts):
        read.append([p["id"] for p in posts])
        return [[_issue(TH, "reconnect_required", kind="reconnect")] for _ in posts]

    monkeypatch.setattr(blocker_line, "read_blockers", fake_read)
    state = _state(posts=[{"id": "p1"}, {"id": "p2"}, {"id": "p3"}], _user_id="u1")
    results = [{"op": "set_settings", "ok": True, "code": "setting_set", "session_post_id": "p1"},
               {"op": "set_accounts", "ok": True, "code": "accounts_set", "session_post_id": "p2"},
               {"op": "schedule_next_slot", "ok": True, "code": "queued", "session_post_id": "p2"},
               {"op": "set_settings", "ok": False, "code": "needs_value", "session_post_id": "p3"}]
    line = asyncio.run(blocker_line.setup_line(state, results))
    assert read == [["p1"]] and line.startswith("Heads-up: post 1 can't go out yet on Threads @me_th")
    assert asyncio.run(blocker_line.setup_line(state, results[2:])) == ""


def test_the_create_line_reads_the_new_posts(monkeypatch):
    from app.agents.graph.pipeline import blocker_line

    monkeypatch.setattr(blocker_line, "read_blockers", lambda user_id, state, posts: [[_issue(
        TH, "reconnect_required", kind="reconnect")] for _ in posts])
    state = _state(posts=[], _user_id="u1, ".strip(", "), **{"_pending_post:n1": {"id": "n1", "created_at": "1"}})
    assert asyncio.run(blocker_line.create_line(state)).startswith(
        "Heads-up: the new post can't go out yet on Threads @me_th (needs a reconnect)")


def test_a_v2_turn_warns_a_post_once_about_the_issues_it_is_left_with(monkeypatch):
    """By the end-of-batch line: two actions on one post, one line, its latest issues."""
    from app.agents.graph.pipeline import blocker_line

    found = [[_issue(TH, "reconnect_required", kind="reconnect")]]
    monkeypatch.setattr(blocker_line, "read_blockers", lambda user_id, state, posts: found)
    state = _state(posts=[{"id": "p1"}], _user_id="u1")
    records = []
    for _ in range(2):
        blocker_line.start_record(state)
        assert blocker_line.record(state, changed=["p1"])
        records.append(blocker_line.take_record(state))
    found[0] = [*found[0], _issue(TH, "text_too_long", field="text")]
    line = asyncio.run(blocker_line.batch_line(state, records))
    assert line.startswith("Heads-up: post 1") and "too long" in line and line.count("post 1") == 1
    assert asyncio.run(blocker_line.batch_line(state, [*records, {"changed": [], "answered": ["p1"]}])) == ""


# -- the owed items ------------------------------------------------------------------------------
def test_owed_a_shared_text_reply_names_who_keeps_its_own_text():
    from app.agents.graph.schedule_finalize import result_line
    from app.agents.graph.schedule_reply import _MEANING

    post = {"id": "p1", "social_connection_id": X, "accounts_set": True,
            "per_connection_settings": {TH: {"target": True}, LI: {"target": True, "parts_override": ["mine"]}}}
    state = _state(posts=[post])
    r = {"op": "use_shared_text", "ok": True, "code": "shared_text_used", "session_post_id": "p1", "board_n": 1,
         "connection_ids": [TH], "params": {"not_on": []}}
    assert result_line(state, r, False) == ("Post 1:\n- Threads @me_th uses the shared text again.\n"
                                            "- LinkedIn me_li still has its own text.")
    assert "never say the accounts now all match" in _MEANING["shared_text_used"]


def test_owed_b_the_reply_keeps_one_line_per_account():
    from app.agents.graph.schedule_reply import _SYSTEM

    assert 'lines starting with "- " (one per account or change), keep that list: one line per item' in _SYSTEM


def test_owed_c_preview_networks_are_named_by_their_network_name():
    from app.agents.graph.pipeline.schedule_card_ops import _label
    from app.agents.graph.schedule_finalize import _nets

    state = _state()
    assert _label(state, YT) == "YouTube @me_yt" and _label(state, PIN) == "Pinterest @me_pin"
    assert _nets(state, [YT, PIN]) == "YouTube, Pinterest"


def test_owed_d_the_edit_first_history_copy_keeps_each_accounts_own_version():
    from app.agents.graph.pipeline.edit_first import apply_staged_edits

    own = {TH: {"target": True, "parts_override": ["old threads text"]}}
    state = {"posts": [{"id": "p1", "post": "old", "per_connection_settings": own}], "archived_posts": [],
             "_pending_update:p1": {"post_id": "p1", "content": "new", "per_connection_settings": {}}}
    apply_staged_edits(state)
    [copy] = state["archived_posts"]
    assert copy["per_connection_settings"] == own and copy["original_post_id"] == "p1"


def test_a_mixed_edit_and_setup_turn_never_says_the_text_was_not_changed():
    from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY
    from app.agents.graph.schedule_reply import schedule_facts

    state = _state(posts=[{"id": "p1"}], **{EDIT_DONE_KEY: True})
    facts = schedule_facts(state, [{"op": "set_accounts", "ok": True, "code": "accounts_set", "board_n": 1,
                                    "connection_ids": [X], "params": {"added": [], "removed": [TH]}}], {})
    assert "WAS MADE earlier this turn" in facts["text_change"]
    assert "text_change" not in schedule_facts(_state(posts=[{"id": "p1"}]), [], {"error_code": "other"})


def test_the_router_and_the_planner_name_fix_them():
    from app.agents.graph.intent_router import _INTENT_ROUTER_INSTRUCTION
    from app.agents.graph.pipeline.schedule_planner_prompt import _SCHEDULE_PLANNER_INSTRUCTION

    flat = _INTENT_ROUTER_INSTRUCTION.replace("\n  ", " ")
    assert '"fix them", "fix the issues on post 1"' in flat and "never EDIT" in flat
    assert "fix_issues" in _SCHEDULE_PLANNER_INSTRUCTION


@pytest.mark.parametrize("needs", ["fix_issues"])
def test_the_schema_takes_fix_issues(needs):
    plan = SchedulePlan.model_validate({"operations": [{"action": needs, "split_quote": " split it "}],
                                        "needs_post_action": needs})
    assert plan.operations[0].split_quote == "split it" and plan.needs_post_action == needs


def test_a_calendar_post_is_opened_onto_the_board_first_then_fixed(monkeypatch):
    """A calendar post is opened by the setup ops' own path (``SetupOps.setup_board``), never "open it first"."""
    from app.agents.graph.pipeline import schedule_ops

    calls = _fixture(monkeypatch, [_issue(X, "text_too_long", "parts[0].text")])
    board = {"id": "b9", "saved_draft_id": "d1"}
    opened = {"op": "open", "ok": True, "code": "opened", "post_id": "d1", "session_post_id": "b9"}
    monkeypatch.setattr(schedule_ops, "resolve_target", lambda state, op: ("calendar", {"post_id": "d1"}))
    monkeypatch.setattr(fix, "_open", lambda user_id, state, op, entry: (board, [opened]))
    state = _state(posts=[], _user_id="u1", _turn_message="fix post 3")
    results = _run(state, {"action": "fix_issues", "list": "calendar", "position": 3})
    assert [r["code"] for r in results] == ["opened", "text_shortened"] and calls["shorten"] == [[X]]

    monkeypatch.setattr(fix, "_open", lambda user_id, state, op, entry: (None, [
        {"op": "change", "ok": False, "code": "went_out"}]))
    assert [r["code"] for r in _run(state, {"action": "fix_issues", "list": "calendar", "position": 3})] \
        == ["went_out"]
