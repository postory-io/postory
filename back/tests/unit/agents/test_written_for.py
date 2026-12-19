"""A chat post on no account of its own stays on the network it was written for.

A post written for Threads in a Threads + Instagram chat is unpinned (``post_core._written_for``
pins only in a one-account chat); once the chat's main account became Instagram, the card showed
Instagram and Queue placed it there. Its main account is now the user's account on the network it
was written for (``account_set.legacy_main``) — on the card, in a save and in the queue — and the
chat's main one only when that network has no account. Since that holds only in a chat not
migrated to one account set yet: the migration writes every post's main account out.
"""

from __future__ import annotations

from app.agents.graph.pipeline.op_accounts import resolve_accounts
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.services.sessions.account_set import SET_VERSION_KEY, legacy_main
from app.services.studio_drafts import card_connection_id

TH = "11111111-1111-1111-1111-111111111111"
IG = "22222222-2222-2222-2222-222222222222"
TH2 = "33333333-3333-3333-3333-333333333333"
ACCOUNTS = [{"id": IG, "platform": "instagram", "username": "ig"},
            {"id": TH, "platform": "threads", "username": "th"},
            {"id": TH2, "platform": "threads", "username": "th2"}]


def _state(main: str | None = IG, platform: str | None = "instagram", accounts=ACCOUNTS) -> dict:
    return {"social_connection_id": main, "social_connection_platform": platform,
            "social_connection_ids": [main] if main else [], CONNECTED_ACCOUNTS_KEY: list(accounts)}


def _post(**extra) -> dict:
    return {"id": "s1", "post": "hi", "content_platform": "threads", **extra}


def test_an_unpinned_post_goes_to_the_users_account_on_its_network():
    assert legacy_main(_state(), _post()) == TH  # the first Threads account
    assert str(card_connection_id(_state(), _post())) == TH
    queued = resolve_accounts(_state(), ScheduleOp(action="schedule_next_slot"), session_post=_post())
    assert queued == [TH]


def test_a_migrated_chat_reads_each_posts_own_account_only():
    migrated = {**_state(), SET_VERSION_KEY: 1}
    assert legacy_main(migrated, _post()) is None
    assert str(card_connection_id(migrated, _post())) == IG


def test_its_versions_still_go_with_it():
    post = _post(per_connection_settings={IG: {"target": True, "content_override": "caption"}})
    assert resolve_accounts(_state(), ScheduleOp(action="schedule_next_slot"), session_post=post) == [TH, IG]


def test_the_chats_main_account_stands_when_it_is_on_that_network_or_none_is():
    th2_chat = _state(main=TH2, platform="threads")
    assert legacy_main(th2_chat, _post()) is None
    assert str(card_connection_id(th2_chat, _post())) == TH2
    no_threads = _state(accounts=[a for a in ACCOUNTS if a["platform"] != "threads"])
    assert str(card_connection_id(no_threads, _post())) == IG
    assert str(card_connection_id(_state(), _post(content_platform=None))) == IG


def test_a_pinned_cleared_or_accountless_post_is_untouched():
    assert str(card_connection_id(_state(), _post(social_connection_id=IG))) == IG
    assert card_connection_id(_state(), _post(accounts_cleared=True)) is None
    no_main = _state(main=None, platform=None)
    assert card_connection_id(no_main, _post()) is None  # a chat written for no account keeps none
    assert resolve_accounts(no_main, ScheduleOp(action="schedule_next_slot"), session_post=_post()) == []


def test_outside_a_turn_the_accounts_are_read_and_not_kept(monkeypatch):
    import app.agents.shared.connected_accounts as ca

    monkeypatch.setattr(ca, "load_connected_accounts", lambda user_id: ACCOUNTS)
    state = {**_state(), "_user_id": "u1"}
    del state[CONNECTED_ACCOUNTS_KEY]
    assert legacy_main(state, _post()) == TH
    assert CONNECTED_ACCOUNTS_KEY not in state


# ─── The edit reads the same account ───────────────────────
# A post written for Threads, on no account of its own, in a chat whose main account is now
# Instagram: its edit is measured, scoped and written for Threads — the account its card shows.


def _chat(main: str = IG, platform: str = "instagram", **contexts) -> dict:
    """A chat holding ``main`` and the ``contexts`` accounts (id → platform)."""
    return {**_state(main=main, platform=platform), "social_connection_ids": [main, *contexts],
            "_social_connection_data": {"platform": platform, "voice_profile": f"{platform} voice"},
            "_account_contexts": {cid: {"platform": p, "username": p, "text_limit": None,
                                        "voice_profile": f"{p} voice"} for cid, p in contexts.items()}}


def test_its_cap_and_platform_are_its_networks():
    from app.agents.tools.post_limits import (
        content_platform_for_turn, main_account_id, post_account, resolve_char_limit, turn_account_platform,
    )

    state, post = _state(), _post(post="x" * 600)
    assert main_account_id(state, post) == TH
    assert post_account(state, post) == {"id": TH, "platform": "threads", "text_limit": None}
    assert turn_account_platform(state, post) == "threads"
    assert content_platform_for_turn(state, post) == "threads"
    assert resolve_char_limit(state, None, content_platform_for_turn(state, post), post)[0] == 500


def test_the_length_refusal_reads_its_network():
    from app.agents.graph.pipeline.length_cap import main_platform

    assert main_platform(_state(), _post()) == "threads"
    assert main_platform(_state(), _post(content_platform="instagram")) == "instagram"


def test_its_accounts_lead_with_the_one_it_was_written_for():
    from app.agents.graph.pipeline.post_accounts import post_accounts

    chat = _chat(**{TH: "threads"})
    assert [a[0] for a in post_accounts(chat, _post(), contexts=False)] == [TH]
    # A targeted version still goes with it; a post written for the main network keeps every chat account.
    targeted = _post(per_connection_settings={IG: {"target": True}})
    assert [a[0] for a in post_accounts(chat, targeted, contexts=False)] == [TH, IG]
    assert [a[0] for a in post_accounts(chat, _post(content_platform="instagram"), contexts=False)] == [IG, TH]
    # A card on no account goes to none: an edit never re-ticks the chat's accounts (
    # was the "reads the chat's main one here").
    assert post_accounts(chat, _post(accounts_cleared=True), contexts=False) == []


def test_its_writer_reads_that_account():
    from app.agents.graph.pipeline.edit_briefs import edit_writing_state
    from app.agents.tools.voice_tools import post_voice_profile

    chat = _chat(**{TH: "threads"})
    view = edit_writing_state(chat, _post())
    assert (view.get("social_connection_id"), view.get("social_connection_platform")) == (TH, "threads")
    assert "threads voice" in post_voice_profile(chat, _post())
    assert edit_writing_state(chat, _post(accounts_cleared=True)) is chat  # The chat's main one
    assert edit_writing_state(chat, _post(content_platform="instagram")) is chat


async def test_the_edit_run_puts_the_shared_text_first():
    """Plan S4 D3 (was: the post's main network first, whose staging pinned the others): an edit of
    the shared text stages the post whole, then each version merges onto it."""
    from app.agents.graph.pipeline.edit_op_conflicts import run_in_post_order
    from app.agents.graph.pipeline.schemas import EditOperation

    ran: list[str] = []

    async def run(_index, op):
        ran.append(op.network or "shared")
        return {"success": True}

    ops = [(0, EditOperation(op="rewrite", post_id="s1", instruction="a", network="instagram")),
           (1, EditOperation(op="rewrite", post_id="s1", instruction="b"))]
    await run_in_post_order(ops, run)
    assert ran == ["shared", "instagram"]


def test_a_redo_keeps_the_network_it_was_written_for():
    from app.agents.graph.pipeline.destination_account import kept_account

    chat = _chat(**{TH: "threads"})
    kept = kept_account(chat, [_post()])
    assert (kept["id"], kept["platform"]) == (TH, "threads")
    assert kept_account(chat, [_post(content_platform="instagram")]) is None  # the chat's main one
    assert kept_account(chat, [_post(), _post(id="s2", content_platform="instagram")]) is None


# ─── An X account outside the chat ─────────
# A post written for X in a chat holding Threads alone goes to the user's X account: its tier
# caps it as the chat would (280 free or unknown, none on Premium); a pinned or written-for X
# account whose tier could not be read gets the "free X may be too long" note instead.

XA = "44444444-4444-4444-4444-444444444444"


def _x_chat() -> dict:
    return _state(main=TH, platform="threads",
                  accounts=[{"id": TH, "platform": "threads", "username": "th"},
                            {"id": XA, "platform": "x", "username": "xa"}])


def _x_post(**extra) -> dict:
    return _post(content_platform="x", post="x" * 600, **extra)


def test_a_post_on_an_x_account_outside_the_chat_is_capped_by_its_tier(monkeypatch):
    import app.agents.graph.pipeline.destination_account as da
    from app.agents.tools.post_limits import (
        content_platform_for_turn, is_free_x_account, post_account, resolve_char_limit,
    )

    reads: list[str] = []
    limits = {XA: 280}
    monkeypatch.setattr(da, "_load_context", lambda state, aid: reads.append(aid) or {"text_limit": limits[aid]})
    state, post = _x_chat(), _x_post()
    assert post_account(state, post) == {"id": XA, "platform": "x", "text_limit": 280}
    assert is_free_x_account(state, post)
    assert resolve_char_limit(state, None, content_platform_for_turn(state, post), post)[0] == 280
    assert reads == [XA]  # read once a turn, kept on the turn's connected-account entry

    limits[XA] = 25000  # Premium: written for, not capped at 280
    premium = _x_chat()
    assert not is_free_x_account(premium, post)
    assert resolve_char_limit(premium, None, content_platform_for_turn(premium, post), post)[0] is None
    # Another network's account outside the chat reads nothing: its network's cap stands.
    assert post_account(_state(), _post())["text_limit"] is None and reads == [XA, XA]


def test_an_x_account_of_unread_tier_gets_the_free_x_note(monkeypatch):
    import app.agents.graph.pipeline.destination_account as da
    from app.agents.tools.post_limits import unknown_x_tier_note

    monkeypatch.setattr(da, "_load_context", lambda state, aid: {})
    pinned = _x_post(social_connection_id=XA)
    for post in (_x_post(), pinned):
        state = {**_x_chat(), "posts": [post]}
        assert "Free X accounts" in unknown_x_tier_note(state, [post])
        assert "Free X accounts" in unknown_x_tier_note(state, [{"post_id": post["id"], "post": post["post"]}])
    monkeypatch.setattr(da, "_load_context", lambda state, aid: {"text_limit": 280})
    assert unknown_x_tier_note({**_x_chat(), "posts": [pinned]}, [pinned]) is None  # capped instead
    assert unknown_x_tier_note({**_x_chat(), "posts": [_post()]}, [_post(post="x" * 600)]) is None  # Threads
