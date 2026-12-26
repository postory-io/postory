"""A preflight refusal's reply line reads its issue codes (``schedule_finalize.result_line``).

A revoked account is fixed on the Channels page (the nav's name), never in the composer: a schedule or
publish refused on ``preflight_failed`` whose issues hold a reconnect code says
so and names the network; any other issue keeps the generic composer line.
Pure: no database, no model.
"""

from __future__ import annotations

import pytest

from app.agents.graph.credit_refusals import merge_credit_refusals
from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
from app.agents.graph.schedule_finalize import result_line

CID = "48c16bdb-0000-0000-0000-000000000001"
STATE = {SCHEDULE_ACCOUNTS_KEY: {CID: "x"}, "_timezone": "UTC"}


def _refusal(op: str, issues: list[str], cids=(CID,)) -> dict:
    return {"op": op, "ok": False, "code": "preflight_failed", "issues": issues,
            "connection_ids": list(cids), "board_n": 1}


@pytest.mark.parametrize("issue", ["reconnect_required", "reauth_required", "x_reauth_required"])
def test_queue_refused_on_a_dead_token_says_reconnect(issue):
    r = _refusal("schedule_next_slot", ["content_too_long", issue])
    assert result_line(STATE, r, False) == (
        "Your X account needs reconnecting on the Channels page — then I can schedule this post.")
    assert result_line(STATE, r, True) == (
        "Акаунт X треба перепідключити на сторінці «Канали» — тоді я запланую цей пост.")


def test_publish_now_refused_on_a_dead_token_says_reconnect():
    r = _refusal("publish_now", ["reconnect_required"])
    assert result_line(STATE, r, False) == (
        "Your X account needs reconnecting on the Channels page — then I can publish this post.")
    assert result_line(STATE, r, True) == (
        "Акаунт X треба перепідключити на сторінці «Канали» — тоді я опублікую цей пост.")


def test_an_account_the_chat_does_not_name_still_gets_the_reconnect_line():
    r = _refusal("schedule", ["reconnect_required"], cids=())
    assert result_line(STATE, r, False) == (
        "That account needs reconnecting on the Channels page — then I can schedule this post.")


def test_out_of_credits_in_preflight_says_what_it_needs_and_where_to_buy():
    r = {**_refusal("schedule_next_slot", ["credit_limit"]), "params": {"credits": {"needed": 2, "available": 1}}}
    assert result_line(STATE, r, False) == (
        "Scheduling post 1 needs 2 credits and you have 1. Nothing is charged until it goes out, but your balance "
        "has to cover it. The post stays as it is.\n\n[Buy credits](/settings/billing?buy=credits&need=1)")
    r = {**_refusal("publish_now", ["credit_limit"]), "params": {"credits": {"needed": 2, "available": 0.5}}}
    assert result_line(STATE, r, False) == (
        "Publishing post 1 needs 2 credits and you have 0.5.\n\n[Buy credits](/settings/billing?buy=credits&need=2)")
    assert result_line(STATE, r, True) == (
        "Щоб опублікувати пост 1, потрібно кредитів: 2, а у вас 0.5.\n\n"
        "[Купити кредити](/settings/billing?buy=credits&need=2)")


def test_a_credit_refusal_with_no_numbers_still_offers_to_buy():
    assert result_line(STATE, {**_refusal("publish_now", []), "code": "credit_limit"}, False) == (
        "You don't have enough credits to publish this.\n\n[Buy credits](/settings/billing?buy=credits)")


def test_the_turns_credit_refusals_are_one_line_with_their_sum():
    rows = [{**_refusal(op, ["credit_limit"], cids=(cid,)), "post_id": post, "board_n": n,
             "params": {"credits": {"needed": 2, "available": 1}}}
            for op, cid, post, n in (("schedule", "c1", "p1", 1), ("schedule", "c2", "p1", 1), ("schedule", "c1", "p2", 2))]
    [merged] = merge_credit_refusals(rows)
    assert result_line(STATE, merged, False).startswith("Scheduling these posts needs 6 credits and you have 1.")
    [one] = merge_credit_refusals(rows[:2])
    assert result_line(STATE, one, False).startswith("Scheduling post 1 to 2 accounts needs 4 credits and you have 1.")
    assert rows[0]["params"]["credits"] == {"needed": 2, "available": 1}  # the log keeps its own


@pytest.mark.parametrize("op, en, uk", [
    ("schedule_next_slot", "This post can't be scheduled as it is — open it in the composer to fix it.",
     "Цей пост не можна запланувати як є — відкрийте його в редакторі, щоб виправити."),
    ("publish_now", "This post can't be published as it is — open it in the composer to fix it.",
     "Цей пост не можна опублікувати як є — відкрийте його в редакторі, щоб виправити."),
])
def test_another_issue_keeps_the_composer_line(op, en, uk):
    r = _refusal(op, ["content_too_long"])
    assert result_line(STATE, r, False) == en
    assert result_line(STATE, r, True) == uk


def test_a_tiktok_post_with_no_audience_asks_who_can_view_it():
    """The audience has no default on a first TikTok post: the reply asks for it by the card's own
    words, on the board and off it, so the answer in the chat is enough."""
    from app.services.studio_actions import _refusal as refused

    body = {"code": "preflight_failed", "issues": [{"code": "setting_required", "field": "settings.privacy_level"}]}
    state = {**STATE, SCHEDULE_ACCOUNTS_KEY: {CID: "tiktok"}}
    r = refused("schedule", body, connection_ids=[CID]).as_dict()
    for row in ({**r, "board_n": 1}, {**r, "post_id": "p1"}):
        line = result_line(state, row, False)
        assert "“Who can view this post” (Everyone, Friends, Followers, Only me)" in line and "TikTok" in line
        assert "Who can view this post" in result_line(state, row, True)
