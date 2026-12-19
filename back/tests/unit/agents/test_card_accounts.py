"""One answer to "which accounts does this card go to?".

The card's picker can untick accounts or clear them all, but the next agent
edit read the chat's accounts (``post_accounts.post_accounts``): it put an unticked account back
(``edit_versions.refresh_edited_versions`` retargets through ``versions.build_versions``) and
re-ticked a cleared card with the chat's main account. Now placing and edits read one resolver
(``post_limits.card_account_ids``): the card's main account plus its ``target`` marks, none when
cleared; a card someone chose accounts for (``accounts_set``) never takes the chat's others, a
legacy card without the marker keeps today's reading. The writer seam is canned: no model call.
"""

from __future__ import annotations

from types import SimpleNamespace

from app.agents.graph.pipeline import versions
from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
from app.agents.graph.pipeline.post_accounts import post_accounts
from app.agents.graph.pipeline.op_accounts import resolve_accounts
from app.agents.graph.pipeline.schedule_schemas import ScheduleOp
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.tools.post_core_manage import _on_account
from app.agents.tools.post_limits import card_account_ids
from app.services.sessions.accounts import CONTEXTS_KEY
from app.services.studio_drafts import ACCOUNTS_SET_KEY
from tests.support.fakes.graph import FakeCtx

X1, TH, BS = "x-1", "threads-1", "bluesky-1"
CONTEXTS = {
    TH: {"platform": "threads", "username": "th", "text_limit": 500, "thread_state": "available"},
    BS: {"platform": "bluesky", "username": "bs", "text_limit": 300, "thread_state": "available"},
}


def _state(post: dict, update: dict | None = None) -> dict:
    """A chat on X (main), Threads and Bluesky holding ``post``."""
    state = {
        "social_connection_id": X1,
        "social_connection_platform": "x",
        "_social_connection_data": {"verified_type": None},
        "social_connection_ids": [X1, TH, BS],
        CONTEXTS_KEY: dict(CONTEXTS),
        "posts": [post],
    }
    if update is not None:
        state[f"_pending_update:{post['id']}"] = update
    return state


def _unticked() -> dict:
    """A card on X + Threads after the user unticked Bluesky on the picker (``_apply_targets``:
    the mark dropped, its old version kept, the marker set)."""
    return {"id": "p1", "post": "A long post about the launch.", "parts": None, "is_thread": False,
            ACCOUNTS_SET_KEY: True,
            "per_connection_settings": {TH: {"target": True, "parts_override": ["Old Threads."]},
                                        BS: {"parts_override": ["Old sky."]}}}


def _cleared() -> dict:
    """A card the user took every account off (``_apply_targets`` with ``[]``)."""
    return {"id": "p1", "post": "A long post about the launch.", "parts": None, "is_thread": False,
            "social_connection_id": None, "accounts_cleared": True, ACCOUNTS_SET_KEY: True,
            "per_connection_settings": {TH: {"parts_override": ["Old Threads."]}}}


class Writer:
    def __init__(self):
        self.platforms: list[str] = []

    async def __call__(self, brief, run_id, target):
        self.platforms.append(target.profile.platform)
        return WriterOutput(text=f"Short {target.profile.platform}.")


async def _no_style(account_id, context, query):
    return ""


async def test_an_edit_after_an_untick_keeps_the_unticked_account_off():
    post = _unticked()
    ctx = FakeCtx(state=_state(post, {"post_id": "p1", "content": "Shorter launch post.", "parts": None}))

    assert [a[0] for a in post_accounts(ctx.state, post)] == [X1, TH]
    writer = Writer()
    await refresh_edited_versions(ctx, write=writer, style=_no_style)

    settings = ctx.state["_pending_update:p1"]["per_connection_settings"]
    assert settings[TH] == {"target": True, "parts_override": ["Short threads."]}
    assert not settings.get(BS, {}).get("target")  # Bluesky stays unticked
    assert "bluesky" not in writer.platforms  # no Bluesky version written (or billed)


async def test_an_edit_of_a_cleared_card_leaves_it_on_no_account():
    post = _cleared()
    ctx = FakeCtx(state=_state(post, {"post_id": "p1", "content": "Shorter launch post.", "parts": None}))

    async def never(*_a, **_k):
        raise AssertionError("no version for a card on no account")

    assert post_accounts(ctx.state, post) == []
    await refresh_edited_versions(ctx, write=never, style=_no_style)
    assert "per_connection_settings" not in ctx.state["_pending_update:p1"]  # nothing re-ticked
    assert resolve_accounts(ctx.state, ScheduleOp(action="schedule_next_slot"), session_post=post) == []


async def test_a_legacy_card_keeps_todays_reading():
    """No marker (a card from before ``accounts_set``) in a chat not migrated to one account set yet: an edit
    reads the chat's accounts and retargets them, as before; placing reads its main account plus its marks.
    Once migrated every following post carries the chat's accounts as marks."""
    post = {"id": "p1", "post": "A long post.", "parts": None, "is_thread": False, "per_connection_settings": {}}
    ctx = FakeCtx(state=_state(post, {"post_id": "p1", "content": "Shorter.", "parts": None}))

    assert [a[0] for a in post_accounts(ctx.state, post)] == [X1, TH, BS]
    await refresh_edited_versions(ctx, write=Writer(), style=_no_style)
    settings = ctx.state["_pending_update:p1"]["per_connection_settings"]
    assert settings[TH]["target"] is True and settings[BS]["target"] is True
    assert resolve_accounts(ctx.state, ScheduleOp(action="schedule_next_slot"), session_post=post) == [X1]
    from app.services.sessions.account_set import SET_VERSION_KEY

    assert [a[0] for a in post_accounts({**ctx.state, SET_VERSION_KEY: 1}, post)] == [X1]
    # A legacy card cleared before the marker: still none, never the chat's main account.
    cleared = {**_cleared()}
    cleared.pop(ACCOUNTS_SET_KEY)
    assert post_accounts(_state(cleared), cleared) == []


def test_placing_reads_the_one_resolver(monkeypatch):
    from app.agents.tools import post_limits

    seen: list[str] = []
    real = post_limits.card_account_ids

    def spy(state, post, **kwargs):
        seen.append(str(post.get("id")))
        return real(state, post, **kwargs)

    monkeypatch.setattr(post_limits, "card_account_ids", spy)
    post = _unticked()
    state = _state(post)
    assert resolve_accounts(state, ScheduleOp(action="schedule_next_slot"), session_post=post) == [X1, TH]
    assert seen == ["p1"]
    # Placing and an edit give one answer for a card someone set.
    assert [a[0] for a in post_accounts(state, post, contexts=False)] == card_account_ids(state, post) == [X1, TH]


async def test_a_creates_retargeting_sets_the_marker(monkeypatch):
    async def fake_attempt(ctx, slug, brief, run_id, *, brief_only=False):
        return WriterOutput(text="Adapted.")

    monkeypatch.setattr(versions, "run_writer_attempt", fake_attempt)
    post = {"id": "p1", "post": "Shipping today.", "parts": None, "is_thread": False}
    state = _state({"id": "other", "post": ""})
    state["_pending_post:p1"] = post
    ctx = FakeCtx(state=state)
    await versions.add_network_versions(
        ctx, "sonnet", SimpleNamespace(keep_wording=False), {"success": True, "post_id": "p1"}, style=None)

    staged = ctx.state["_pending_post:p1"]
    assert staged[ACCOUNTS_SET_KEY] is True
    assert {cid for cid, e in staged["per_connection_settings"].items() if e.get("target")} == {TH, BS}
    # The user unticks Threads on the picker: the next edit keeps it off, though the post is on the chat's main.
    staged["per_connection_settings"][TH].pop("target")
    assert [a[0] for a in post_accounts(ctx.state, staged)] == [X1, BS]


async def test_a_create_on_one_account_of_a_several_account_chat_stays_on_it(monkeypatch):
    """ "Only for X" in an X-main chat leaves the fields a card never touched has:
    the create's marker tells them apart, so an edit adds no Threads or Bluesky version."""
    state = _state({"id": "other", "post": ""})
    state["_pending_post:p1"] = {"id": "p1", "post": "X only.", "parts": None, "is_thread": False}
    monkeypatch.setattr("app.agents.graph.pipeline.destination_account.version_accounts",
                        lambda st, accounts: accounts[:1])
    ctx = FakeCtx(state=state)
    await versions.add_network_versions(ctx, "s", None, {"success": True, "post_id": "p1"})

    staged = ctx.state["_pending_post:p1"]
    assert staged[ACCOUNTS_SET_KEY] is True
    assert [a[0] for a in post_accounts(ctx.state, staged)] == [X1]


def test_a_save_on_named_accounts_and_a_card_from_a_draft_are_set():
    named = _on_account({"id": "p1", "per_connection_settings": {}}, X1, also=[BS])
    assert named[ACCOUNTS_SET_KEY] is True
    assert [a[0] for a in post_accounts(_state(named), named, contexts=False)] == [X1, BS]

    from app.services.studio_post_ops import board_post

    draft = SimpleNamespace(content="Hi", segments=[], model=None, topic_tag=None, community_id=None,
                            share_with_followers=True, is_ghost=False, social_connection_id=None,
                            main_account_gone=False, per_connection_settings={}, id="d1")
    assert board_post(draft)[ACCOUNTS_SET_KEY] is True


def test_the_marker_survives_a_draft_pull():
    from app.services.sessions.draft_pull import pull_drafts

    post = {**_unticked(), "saved_draft_id": "d1", "updated_at": "t1", "saved_revision": "t1"}
    state = _state(post)
    fields = {"id": "d1", "parts": ["Edited in the Calendar."], "social_connection_id": X1,
              "per_connection_settings": {TH: {"target": True}}}
    posts, _history, pulled = pull_drafts(state, {"p1": fields}, "t2")
    assert pulled == ["p1"] and posts[0][ACCOUNTS_SET_KEY] is True
    assert [a[0] for a in post_accounts(_state(posts[0]), posts[0], contexts=False)] == [X1, TH]


def test_a_legacy_card_with_a_target_mark_counts_as_set():
    """(owner's call): a card from before ``accounts_set`` holding a ``target`` mark
    was picked (only a pick or a create's retargeting writes one): its marks alone, never the
    chat's other accounts. A bare legacy card keeps the chat-wide reading (above)."""
    post = {"id": "p1", "post": "A long post.", "parts": None, "is_thread": False,
            "per_connection_settings": {TH: {"target": True}, BS: {"parts_override": ["Old sky."]}}}

    assert card_account_ids(_state(post), post) == [X1, TH]
    assert [a[0] for a in post_accounts(_state(post), post, contexts=False)] == [X1, TH]


def test_a_translation_copy_goes_where_its_source_card_goes():
    """(the finding): a translation copy takes its source card's main account,
    target marks and ``accounts_set`` — not its versions (another language) — so it goes where
    the user's pick sent the source, never the chat's accounts."""
    from app.agents.tools.post_core import persist_new_post

    source = {**_unticked(), "social_connection_id": X1}
    state = _state(source)
    copy = persist_new_post(state, "Un post largo.", None, "sonnet",
                            translated_from="p1", translation_language="es")

    assert copy["social_connection_id"] == X1
    assert copy["per_connection_settings"] == {TH: {"target": True}}
    assert copy[ACCOUNTS_SET_KEY] is True
    assert card_account_ids(state, copy) == [X1, TH]

    cleared = persist_new_post(_state(_cleared()), "Un post largo.", None, "sonnet",
                               translated_from="p1", translation_language="es")
    assert cleared["accounts_cleared"] is True and not cleared.get("social_connection_id")
    assert card_account_ids(_state(_cleared()), cleared) == []
