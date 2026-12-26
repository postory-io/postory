"""The SCHEDULE reply's new lines and a stopped turn's closing line,
read from result codes only."""

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.graph.agent_v2.actions import ScheduleAction
from app.agents.graph.agent_v2.calendar_adapters import schedule_ops
from app.agents.graph.agent_v2.refs import Targets
from app.agents.graph.pipeline.schedule_ops import skipped_numbers
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.graph.schedule_finalize import result_line
from app.agents.graph.schedule_refusals import _nothing_line, asks_user, past_proposal
from app.services.agent_rescue_actions import stopped_line
from app.services.studio_actions import horizon_code
from app.services.studio_plan import by_post
from app.agents.graph.reply_language import unmark  # code's quote marks

X = "11111111-1111-1111-1111-111111111111"
B = "22222222-2222-2222-2222-222222222222"
STATE = {"_timezone": "UTC", "_schedule_accounts": {X: "x", B: "bluesky"}}
AT = "2026-11-23T09:00:00+00:00"


def line(code, **r):
    return result_line(STATE, {"code": code, "ok": False, **r}, False)


def test_a_time_already_gone_today_asks_about_tomorrow():
    gone = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
    assert horizon_code(gone) == "in_past"
    clock = f"{gone.hour}:{gone.minute:02d}"
    if gone.date() == datetime.now(timezone.utc).date():
        assert line("in_past", at=gone.isoformat()) == \
            f"{clock} today has already passed — did you mean tomorrow at {clock}?"


def test_refusals_say_what_happened_never_try_again():
    assert line("already_publishing", op="move", board_n=2) == \
        "Post 2 is publishing right now, so I can't move or cancel it."
    assert line("reminder_only", op="move").startswith("That one is a reminder, not an auto-publish")
    assert line("delivery_changed", op="move") == "That post changed while I was moving it — tell me the time again."
    assert line("retry_needs_reconnect", op="retry", board_n=2, connection_ids=[X]) == \
        'Post 2 failed on X (account needs reconnecting) — reconnect it on Channels, then say "retry post 2".'
    assert line("failed_off_post", op="retry", board_n=2, connection_ids=[X]) == \
        "Post 2 failed only on X, and it's no longer set to go there, so I didn't send it. " \
        'To send it there anyway, say "retry post 2 on X".'
    assert line("too_many_ops", params={"max": 10, "op": "schedule", "skipped": [11, 12, 13, 14]}) == \
        "I do up to 10 actions at once. Posts 11–14 weren't scheduled — ask again for them."
    for code in ("in_past", "reminder_only", "delivery_changed", "invalid_argument", "conflict", "not_failed"):
        assert "try again" not in line(code, op="move", at=AT)


def _added(networks: list[str], calendar: list[str] = ()) -> list[ScheduleOp]:
    """"Add <networks> to all of them" on the 8 board posts, as the chat agent's ops: one per post and network."""
    action = ScheduleAction(kind="schedule", op="set_accounts", targets=["1"], accounts_mode="add", networks=networks)
    targets = Targets(board=[f"p{n}" for n in range(1, 9)], calendar=list(calendar))
    return [ScheduleOp.model_validate(op) for op in schedule_ops(action, targets)]


@pytest.mark.parametrize("networks, start, end, left", [
    (["linkedin", "bluesky"], 10, None, [6, 7, 8]),
    (["linkedin", "bluesky", "threads"], 10, None, [4, 5, 6, 7, 8]),  # the cap cut post 4 between its networks
    (["linkedin", "bluesky"], 4, 10, [3, 4, 5]),                      # a Stop after post 2
])
def test_the_posts_past_the_cap_are_named_by_their_ids(networks, start, end, left):
    """The agent's ops carry the post's id and no number, so the reply said only "the rest"."""
    state = {"posts": [{"id": f"p{n}"} for n in range(1, 9)]}
    assert skipped_numbers(state, _added(networks)[start:end]) == left


def test_posts_past_the_cap_by_number_are_named_as_before_and_a_calendar_one_keeps_the_general_line():
    state = {"posts": [{"id": f"p{n}"} for n in range(1, 9)]}
    by_number = [ScheduleOp(action="cancel", list="board", position=n) for n in (7, 8)]
    assert skipped_numbers(state, by_number) == [7, 8]
    assert skipped_numbers(state, _added(["linkedin"], calendar=["c1", "c2", "c3"])[7:]) == []


def test_an_archive_names_the_publishes_it_cancelled():
    text = result_line(STATE, {"code": "archived", "ok": True, "board_n": 1, "params": {
        "cancelled": [{"connection_id": X, "at": AT}]}}, False)
    assert text == "Moved post 1 to your Archive. Its scheduled publish is cancelled (Mon Nov 23, 9:00 on X)."


def test_a_stop_after_a_schedule_says_it_was_scheduled_and_how_to_undo():
    results = [{"code": "scheduled", "ok": True, "board_n": 1, "at": AT, "connection_ids": [X]}]
    assert stopped_line(STATE, results, "cancelled") == \
        'Stopped — but post 1 was already scheduled for Mon Nov 23, 9:00 on X. Say "cancel post 1" to undo it.'
    assert stopped_line(STATE, [{"code": "needs_time", "ok": False}], "cancelled") is None


def test_a_stop_during_moves_names_each_post_once_and_the_posts_not_done():
    # QA: "post 1 was already moved to Tue Nov 24, 10:00; post 1 was already moved to …" (X + Bluesky).
    results = [{"code": "moved", "ok": True, "board_n": 1, "post_id": "p1", "at": AT, "connection_ids": [c]}
               for c in (X, B)]
    stop = {"code": "stopped", "ok": False, "op": "none", "params": {"op": "move", "skipped": [2, 3]}}
    assert stopped_line(STATE, results + [stop], "cancelled") == \
        "Stopped — but post 1 was already moved to Mon Nov 23, 9:00 on X, Bluesky. Posts 2 and 3 weren't moved."
    # The plan ran on to its own reply (the Stop landed between ops): it names them too.
    assert line("stopped", params={"op": "move", "skipped": [2]}) == "Stopped. Post 2 wasn't moved."


def test_one_post_on_two_accounts_at_one_time_is_one_calendar_item():
    rows = [{"kind": "scheduled", "post_id": "p1", "connection_id": c, "at": AT, "status": "pending",
             "mode": "auto", "scheduled_post_id": s} for c, s in ((X, "s1"), (B, "s2"))]
    items = by_post(rows + [{**rows[0], "post_id": "p2", "scheduled_post_id": "s3"}])
    assert [i["post_id"] for i in items] == ["p1", "p2"]
    assert items[0]["connection_ids"] == [X, B]
    assert items[0]["deliveries"] == [{"scheduled_post_id": "s1", "connection_id": X},
                                      {"scheduled_post_id": "s2", "connection_id": B}]


def test_a_day_with_several_posts_asks_which_listing_them():
    summary = {"error_code": "needs_post", "candidates": [],
               "choices": ["Mon Nov 23, 9:00 on X — “One…”", "Mon Nov 23, 12:00 on X, Bluesky — “Two…”"]}
    assert asks_user(summary)
    assert _nothing_line(summary, False) == ("Which one do you mean?\n\n- Mon Nov 23, 9:00 on X — “One…”\n"
                                             "- Mon Nov 23, 12:00 on X, Bluesky — “Two…”\n\nSay its time or how it starts.")
    many = _nothing_line({**summary, "choices": [f"c{i}" for i in range(14)]}, False)
    assert "- c7\n- …and 6 more" in many and "c8" not in many


def test_a_repeat_move_says_it_is_already_set():
    assert line("already_set", ok=True, board_n=1, at=AT) == "Post 1 is already set for Mon Nov 23, 9:00."


def test_a_time_gone_today_proposes_tomorrow_at_that_time():
    gone = datetime.now(timezone.utc) - timedelta(minutes=1)
    if gone.date() == datetime.now(timezone.utc).date():
        assert past_proposal(STATE, gone.isoformat()) == f"tomorrow at {gone.hour}:{gone.minute:02d}"
    assert past_proposal(STATE, (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()) == ""


def test_a_post_moved_on_two_networks_gets_one_receipt_naming_both():
    from app.agents.graph.schedule_finalize import build_cards

    moved = [{"code": "moved", "ok": True, "op": "move", "post_id": "p1", "at": AT,
              "scheduled_post_ids": [s], "connection_ids": [c]} for c, s in ((X, "s1"), (B, "s2"))]
    other = {**moved[0], "post_id": "p2", "scheduled_post_ids": ["s3"]}
    cards = build_cards({}, moved + [other])
    assert [(c["post_id"], c["scheduled_post_ids"], c["connection_ids"]) for c in cards] == [
        ("p1", ["s1", "s2"], [X, B]), ("p2", ["s3"], [X])]
    # Accounts set apart in time keep their own card.
    apart = {**moved[1], "params": {"times": [{"connection_id": B, "at": AT}]}}
    assert len(build_cards({}, [moved[0], apart])) == 2


def test_a_day_alone_naming_one_of_two_posts_asks_which():
    # QA: "open my Tuesday post" with two on Tuesday opened the 10:00 one (the planner picked position 1).
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
    from app.agents.graph.pipeline.schedule_targets import day_choices

    tue = [{"kind": "scheduled", "post_id": p, "connection_id": X, "connection_ids": [X, B],
            "at": f"2026-11-24T{h}:00:00+00:00", "preview": p} for p, h in (("p1", "10"), ("p2", "12"))]
    state = {**STATE, "_schedule_list": tue + [{**tue[0], "post_id": "p3", "at": "2026-11-25T10:00:00+00:00"}]}
    op = ScheduleOp(action="open", list="calendar", position=1, ref_date="2026-11-24")
    assert [unmark(c) for c in day_choices(state, [op])] == ["Tue Nov 24, 10:00 on X, Bluesky — “p1…”",
                                        "Tue Nov 24, 12:00 on X, Bluesky — “p2…”"]
    assert day_choices(state, [op.model_copy(update={"ref_time": "12:00", "position": 2})]) == []
    assert day_choices(state, [op.model_copy(update={"ref_date": "2026-11-25", "position": 3})]) == []
    assert day_choices(state, [op.model_copy(update={"list": "board"})]) == []
    # The user's words single one out ("the last one") — the planner's position stands, from the request
    # this message answers too; words the user never wrote, an earlier message's alone, or a
    # position off that day, still ask.
    last = op.model_copy(update={"position": 2, "pick_quote": "the last one"})
    assert day_choices({**state, "_turn_message": "move the last one tomorrow to 9"}, [last]) == []
    asked = {**state, "_turn_message": "on X", "_asked_request_message": "the last one tomorrow, move it to 9"}
    assert day_choices(asked, [last]) == []
    chat = {**state, "_turn_message": "on X", "_chat_user_messages": ["the last one tomorrow, move it to 9"]}
    assert len(day_choices(chat, [last])) == 2
    assert len(day_choices({**state, "_turn_message": "move my Tuesday post"}, [last])) == 2
    off_day = last.model_copy(update={"position": 3})
    assert len(day_choices({**state, "_turn_message": "the last one"}, [off_day])) == 2


def test_an_archive_says_each_time_once_with_its_networks():
    text = result_line(STATE, {"code": "archived", "ok": True, "board_n": 1, "params": {"cancelled": [
        {"connection_id": X, "at": AT}, {"connection_id": B, "at": AT}]}}, False)
    assert "(Mon Nov 23, 9:00 on X, Bluesky)" in text and text.count("9:00") == 1


def test_three_calendar_posts_cancelled_say_so_in_the_plural():
    from app.agents.graph.schedule_refusals import merge_back_to_drafts

    rows = [{"code": "cancelled", "ok": True, "post_id": f"p{i}", "params": {"draft": True}} for i in range(3)]
    merged = merge_back_to_drafts(rows)
    assert len(merged) == 1 and result_line(STATE, merged[0], False) == \
        "Cancelled 3 posts — they're back in your drafts."
    one = [{"code": "cancelled", "ok": True, "post_id": "p0", "params": {"draft": True}}]
    assert merge_back_to_drafts(one) == one
    board = [{**r, "board_n": i + 1} for i, r in enumerate(rows)]
    assert [result_line(STATE, r, False) for r in merge_back_to_drafts(board)] == \
        ["Cancelled posts 1, 2 and 3 — they're back in your drafts."]


def test_a_copy_for_a_named_account_says_where_it_went():
    text = result_line(STATE, {"code": "duplicated", "ok": True, "board_n": 3, "connection_ids": [B],
                               "params": {"source_board_n": 1, "retargeted": True}}, False)
    assert text == "Made a copy of post 1 — it's post 3 on the board, on Bluesky."


def test_a_bare_hour_answering_which_time_completes_the_asked_day():
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY
    from app.agents.shared.turn_quotes import time_words_this_turn

    state = {ASKED_REQUEST_KEY: "post 2 on friday", "_turn_message": "9"}
    assert time_words_this_turn(state, "friday 9", asked_ok=True)
    assert not time_words_this_turn(state, "friday 9")
    assert not time_words_this_turn(state, "monday 9", asked_ok=True)


def test_a_restore_says_whether_its_publishes_came_back(monkeypatch):
    import asyncio

    from app.agents.graph.pipeline import manage_archive

    answers = {"d1": {"code": "restored", "params": {"rearmed": [{"connection_id": X, "at": AT}], "passed": []}},
               "d2": {"code": "restored", "params": {"rearmed": [], "passed": [{"connection_id": B, "at": AT}]}}}
    calls = []
    monkeypatch.setattr(manage_archive, "_restore_saved",  # restore_card takes the ids off the card
                        lambda user, post: calls.append((post["saved_draft_id"], post.pop("cancelled_delivery_ids")))
                        or answers[post["saved_draft_id"]])
    for draft, line in (("d1", "It's scheduled again: Mon Nov 23, 9:00 on X."),
                        ("d2", 'It\'s back as a draft — its time (Mon Nov 23, 9:00 on Bluesky) has passed; '
                               'say "schedule it for …" to pick a new one.')):
        state = {**STATE, "_user_id": "u1",
                 "posts": [{"id": "p", "saved_draft_id": draft, "cancelled_delivery_ids": ["sp1"]}, {"id": "q"}]}
        assert asyncio.run(manage_archive.restore_saved(state, ["p"])) == [line]
        assert "cancelled_delivery_ids" not in state["posts"][0]
    assert calls == [("d1", ["sp1"]), ("d2", ["sp1"])]


LATE = "2026-11-23T08:00:00+00:00"


def test_a_mixed_restore_says_every_part_with_its_account_and_the_offer():
    """X re-armed, Bluesky's time passed — the reply said only X, and the restore had deleted
    Bluesky's row, so nothing told the user it won't go out."""
    def line(params):
        return result_line(STATE, {"op": "restore", "code": "restored", "ok": True, "board_n": 1, "params": params}, False)

    assert line({"rearmed": [{"connection_id": X, "at": AT}], "passed": [{"connection_id": B, "at": LATE}]}) == (
        "Post 1 is back and scheduled again: Mon Nov 23, 9:00 on X. Its time (Mon Nov 23, 8:00 on Bluesky) has "
        'passed; say "schedule it for …" to pick a new one.')
    assert line({"rearmed": [{"connection_id": X, "at": AT}], "refused": [{"connection_id": B, "at": AT}]}) == (
        "Post 1 is back and scheduled again: Mon Nov 23, 9:00 on X. I couldn't schedule it again (Mon Nov 23, "
        '9:00 on Bluesky); say "schedule it for …" to retry.')
    assert line({"passed": [{"connection_id": X, "at": LATE}], "refused": [{"connection_id": B, "at": AT}]}) == (
        "Post 1 is back in your drafts — its time (Mon Nov 23, 8:00 on X) has passed and I couldn't schedule it "
        'again (Mon Nov 23, 9:00 on Bluesky); say "schedule it for …" to pick a new one.')


def test_manages_restore_note_says_every_part_too(monkeypatch):
    import asyncio

    from app.agents.graph.pipeline import manage_archive

    monkeypatch.setattr(manage_archive, "_restore_saved", lambda user, post: {"code": "restored", "params": {
        "rearmed": [{"connection_id": X, "at": AT}], "passed": [{"connection_id": B, "at": LATE}], "refused": []}})
    state = {**STATE, "_user_id": "u1", "posts": [{"id": "p", "saved_draft_id": "d", "cancelled_delivery_ids": ["sp1"]}]}

    assert asyncio.run(manage_archive.restore_saved(state, ["p"])) == [
        "It's scheduled again: Mon Nov 23, 9:00 on X. Its time (Mon Nov 23, 8:00 on Bluesky) has passed; "
        'say "schedule it for …" to pick a new one.']
