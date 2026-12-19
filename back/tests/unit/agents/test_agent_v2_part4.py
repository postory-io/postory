"""Agent v2's post labels and notification switches: the ``label`` and
``notifications`` actions and ``get_my_settings`` parts labels and notifications run the MCP operations' own bodies
(label_ops, notification_ops); an ask to disconnect an account is answered with the Channels link and disconnects
nothing (``manage`` disconnect). No model call: the operations are stubbed at ``run_op``."""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import get_args

import pytest

from app.agents.graph.agent_v2 import tools, user_settings_adapters as usa
from app.agents.graph.agent_v2.actions import Batch, LabelAction, ManageAction, NotificationsAction
from app.agents.graph.agent_v2.executor import answered_by_code
from app.agents.graph.agent_v2.validate import check_batch
from app.agents.graph.reply_language import unmark
from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
from app.agents.tools import account_data
from app.agents.tools.account_data import AccountDataError

pytestmark = pytest.mark.unit

UID = str(uuid.uuid4())
X, THREADS, LABEL = (str(uuid.uuid4()) for _ in range(3))
ACCOUNTS = [{"id": X, "platform": "x", "username": "me"}, {"id": THREADS, "platform": "threads", "username": "me.t"}]


def _state(**extra):
    return {"_user_id": UID, CONNECTED_ACCOUNTS_KEY: ACCOUNTS, "social_connection_id": X,
            "social_connection_platform": "x", "posts": [], **extra}


def _ctx(**extra):
    return SimpleNamespace(state=_state(**extra), invocation_id="inv-1")


@pytest.fixture
def ops(monkeypatch):
    calls: list[tuple[str, object, dict]] = []
    answer: dict = {}

    async def fake(op, caller, /, **kwargs):
        calls.append((op, caller, kwargs))
        out = answer.get(op, {})
        if isinstance(out, Exception):
            raise out
        return out(kwargs) if callable(out) else out

    async def said(state, text, *a, **k):
        return unmark(text)

    monkeypatch.setattr(account_data, "run_op", fake)
    monkeypatch.setattr("app.agents.graph.reply_language.localize_reply", said)
    return SimpleNamespace(calls=calls, answer=answer)


async def _one(gen):
    items = [item async for item in gen]
    assert len(items) == 1
    return items[0]


def _codes(message, *actions):
    return [(e["field"], e["code"]) for e in check_batch({**_state(), "_turn_message": message}, list(actions), [])]


def _label(op="save", quote="add a label", **kw):
    return LabelAction(kind="label", op=op, quote=quote, **kw)


def _notify(quote="turn off news emails", **kw):
    return NotificationsAction(kind="notifications", quote=quote, **kw)


# --- the actions parse ------------------------------------------------------------------------- #
def test_the_batch_takes_label_notification_and_disconnect_actions():
    batch = Batch.model_validate({"actions": [
        {"kind": "label", "op": "save", "name": "Launch", "color": "green", "quote": "add"},
        {"kind": "notifications", "news_emails": False, "quote": "turn off"},
        {"kind": "manage", "op": "disconnect"},
    ]})
    assert [type(a) for a in batch.actions] == [LabelAction, NotificationsAction, ManageAction]


def test_every_label_colour_word_names_one_palette_token():
    from app.models.post_label import LABEL_COLORS

    words = [w for w in get_args(LabelAction.model_fields["color"].annotation) if w]
    assert set(usa.COLOR_WORDS) == set(LABEL_COLORS)
    assert sorted(words) == sorted(usa.COLOR_WORDS.values())
    assert usa.COLOR_TOKENS["green"] == "run" and usa.COLOR_TOKENS["red"] == "block"


def test_the_notification_switches_are_the_operations_own():
    from app.mcp.notification_ops import SWITCHES

    assert set(usa.SWITCH_WORDS) == set(SWITCHES)
    assert set(usa.SWITCH_WORDS) <= set(NotificationsAction.model_fields)


# --- each change runs only on the user's words, naming what it changes ------------------------- #
def test_a_label_change_names_the_label_and_what_changes():
    assert _codes("add a label", _label(color="green")) == [("name", "needs_label_name")]
    assert _codes("add a label", _label(label="Launch")) == [("name", "needs_label_change")]
    assert _codes("add a label", _label(label="Launch", color="red")) == []
    assert _codes("delete it", _label(op="delete", quote="delete it")) == [("label", "needs_label")]


def test_a_notification_change_sends_a_switch():
    assert _codes("turn off news emails", _notify()) == [("news_emails", "needs_switch")]
    assert _codes("turn off news emails", _notify(news_emails=False)) == []


def test_a_disconnect_needs_nothing_and_is_answered_by_code():
    assert _codes("disconnect my X account", ManageAction(kind="manage", op="disconnect")) == []
    assert answered_by_code(ManageAction(kind="manage", op="disconnect"))


# --- labels through label_ops' own bodies ------------------------------------------------------ #
async def test_a_new_label_takes_its_colour_token_and_says_the_colour_word(ops):
    ops.answer["save_label"] = {"label": {"id": LABEL, "name": "Launch", "color": "run"}, "created": True}
    result = await _one(usa.run_label(_ctx(), _label(name="Launch", color="green"), {}))
    assert [(c[0], c[2]) for c in ops.calls] == [("save_label", {"label": None, "name": "Launch", "color": "run"})]
    assert ops.calls[0][1].in_app
    assert result.ok and result.text == "Made the label “Launch” in green."


async def test_a_recolour_sends_only_the_colour(ops):
    ops.answer["save_label"] = {"label": {"id": LABEL, "name": "Launch", "color": "block"}, "created": False}
    result = await _one(usa.run_label(_ctx(), _label(label="Launch", color="red", quote="make it red"), {}))
    assert [(c[0], c[2]) for c in ops.calls] == [("save_label", {"label": "Launch", "name": None, "color": "block"})]
    assert result.ok and result.text == "The label “Launch” is red now."


async def test_a_rename_says_the_old_and_new_names(ops):
    ops.answer["list_labels"] = {"labels": [{"id": LABEL, "name": "Launch", "color": "run"}]}
    ops.answer["save_label"] = {"label": {"id": LABEL, "name": "Release", "color": "run"}, "created": False}
    result = await _one(usa.run_label(_ctx(), _label(label="launch", name="Release", quote="rename"), {}))
    assert result.ok and result.text == "Renamed the label “Launch” to “Release”."


async def test_a_label_delete_says_the_posts_it_came_off_stay(ops):
    ops.answer["delete_label"] = {"id": LABEL, "name": "Launch", "color": "run", "deleted": True,
                                  "removed_from_posts": 3}
    result = await _one(usa.run_label(_ctx(), _label(op="delete", label="Launch", quote="delete it"), {}))
    assert [(c[0], c[2]) for c in ops.calls] == [("delete_label", {"label": "Launch"})]
    assert result.ok and result.text == "Deleted the label “Launch”; it came off 3 posts, which stay."


@pytest.mark.parametrize("code, line", [
    ("not_found", "I couldn't find that label among yours. Nothing was changed."),
    ("label_name_taken", "You already have a label called “Launch”. Nothing was changed."),
    ("label_limit_reached", "You have 50 labels, the most there can be: delete one first. Nothing was saved."),
    ("label_name_invalid", "A label's name is 1 to 40 characters. Nothing was changed."),
    ("rate_limited", usa.LABEL_FAILED_LINE),
])
async def test_a_refused_label_change_says_why(ops, code, line):
    ops.answer["save_label"] = AccountDataError(code, "refused")
    result = await _one(usa.run_label(_ctx(), _label(name="Launch"), {}))
    assert not result.ok and result.code == code and result.text == line


async def test_the_label_read_names_colours_by_word(ops):
    ops.answer["list_labels"] = {"labels": [{"id": LABEL, "name": "Launch", "color": "run"}], "limit": 50}
    out = await tools.get_my_settings(_ctx(), part="labels")
    assert out == {"success": True, "labels": [{"id": LABEL, "name": "Launch", "color": "green"}], "limit": 50,
                   "note": usa.LABELS_NOTE}


# --- notifications through notification_ops ---------------------------------------------------- #
async def test_a_switch_turned_off_is_said(ops):
    ops.answer["update_notification_settings"] = {"news_emails": False, "telegram_connected": False,
                                                  "changed": ["news_emails"]}
    result = await _one(usa.run_notifications(_ctx(), _notify(news_emails=False), {}))
    [(name, caller, kwargs)] = ops.calls
    assert name == "update_notification_settings" and kwargs == {"news_emails": False} and caller.in_app
    assert result.ok and result.text == "Turned off news emails."


async def test_a_switch_already_so_and_telegram_unlinked_are_said(ops):
    ops.answer["update_notification_settings"] = {"telegram_connected": False, "changed": ["telegram_alerts"]}
    result = await _one(usa.run_notifications(_ctx(), _notify(telegram_alerts=True, setup_guidance_emails=False,
                                                              quote="turn off news emails"), {}))
    assert result.ok
    assert result.text.startswith("Turned on Telegram alerts. Setup tip emails were already off. Telegram isn't "
                                  "linked yet: link it in Settings → General: ")


async def test_a_refused_notification_change_says_nothing_changed(ops):
    ops.answer["update_notification_settings"] = AccountDataError("account_read_only", "Read only.")
    result = await _one(usa.run_notifications(_ctx(), _notify(news_emails=False), {}))
    assert not result.ok and result.text == usa.NOTIFY_FAILED_LINE


async def test_the_notification_read_is_get_mes_block(monkeypatch):
    seen = []

    def read(caller):
        seen.append(caller)
        return {"news_emails": True, "telegram_alerts": False, "telegram_connected": False, "settings_url": "u"}

    monkeypatch.setattr("app.mcp.notification_ops.read_for_me", read)
    out = await tools.get_my_settings(_ctx(), part="notifications")
    assert out == {"success": True, "notifications": {"news_emails": True, "telegram_alerts": False,
                                                      "telegram_connected": False}}
    assert seen[0].in_app
    monkeypatch.setattr("app.mcp.notification_ops.read_for_me", lambda caller: None)
    assert (await tools.get_my_settings(_ctx(), part="notifications"))["success"] is False


# --- disconnect: never, the Channels link ------------------------------------------------------ #
async def test_a_disconnect_ask_gets_the_channels_link_and_runs_no_operation(ops):
    from app.agents.graph.agent_v2.calendar_adapters import run_manage
    from app.mcp.links import channels_url

    result = await _one(run_manage(_ctx(), ManageAction(kind="manage", op="disconnect"), {}))
    assert ops.calls == []
    assert result.ok and result.noop and channels_url() in result.text and "nothing was disconnected" in result.text


# --- run_op carries the refusal's fields ------------------------------------------------------- #
async def test_run_op_keeps_the_refusals_fields(monkeypatch):
    from app.mcp.errors import McpFailure
    from app.mcp.registry import TOOL_MANIFEST

    async def body(**kwargs):
        raise McpFailure("nope", code="invalid_argument", field="post_type", allowed=[{"name": "Thread"}])

    import app.mcp.tools_labels  # noqa: F401 — registers save_label

    import dataclasses

    monkeypatch.setitem(TOOL_MANIFEST, "save_label", dataclasses.replace(TOOL_MANIFEST["save_label"], body=body))
    with pytest.raises(AccountDataError) as raised:
        await account_data.run_op("save_label", account_data.chat_caller(_state()))
    assert raised.value.code == "invalid_argument"
    assert raised.value.fields == {"field": "post_type", "allowed": [{"name": "Thread"}]}


def test_run_op_registers_every_operation_these_actions_run():
    """``run_op`` registers only the tool modules it names (``_TOOL_MODULES``); one missing is a KeyError in the
    live worker that the stubbed tests above never meet (walk: ``list_labels``)."""
    from importlib import import_module

    from app.mcp.registry import TOOL_MANIFEST

    for module in account_data._TOOL_MODULES:
        import_module(module)
    for name in ("list_labels", "save_label", "delete_label", "update_notification_settings"):
        assert TOOL_MANIFEST[name].body.__module__ in account_data._TOOL_MODULES, name
