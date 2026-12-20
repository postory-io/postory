"""A new choice of an account's own setting (a new board) through the MCP operation's own code.

* **choice** — ``create_account_choice``'s body (``account_choices_ops.create``: the provider's
  ``create_account_choice``, the web route's gates — the user's own account on a network open to them, the plan's
  account cap, the in-app writer — and its ``already_exists`` answer on a same-name choice, any case), run as the
  user's own chat (``account_data.run_op``). Every network fact is the provider's (``account_choice_fields``,
  ``creatable_choice``): nothing here names a network.
* What it made is this turn's (:data:`CHOICES_KEY`, by the action's number) and joins the turn's list of the
  account's choices (``schedule_settings.ACCOUNT_CHOICES_KEY``), so a later ``schedule`` set_settings of the same batch
  whose value is ``"$N"`` (:func:`choice_ref`) sets it (:func:`with_made_choices`), as the board list then holds it.
* Undo: the settings card's Undo puts a post's earlier setting back; the choice itself stays on the network (no
  provider deletes one here), and its reply line says so.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import ChoiceAction, ScheduleAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

#: ``{"turn", "made": {"<action number>": {"connection_id", "key", "value", "label"}}}``.
CHOICES_KEY = "_v2_made_choices"
#: How long the make may take (the MCP tool's own limit): past it the reply says so, never a success.
CREATE_TIMEOUT_S = 30.0
#: What the user hears when no account is picked (:func:`choice_account`'s codes).
REFUSALS = {
    "which_account": "Which account should I make it on?",
    "not_creatable": "That account can't have a new one of that setting made here.",
    "unknown_account": "That isn't one of your connected accounts.",
    "network_not_available": "That network isn't available on your Postory account yet, so I can't make it there.",
}
_REF = re.compile(r"^\$(\d{1,2})$")


def choice_ref(value: Any) -> Optional[int]:
    """The action number a setting value ``"$N"`` names (bare or as a JSON string), else None."""
    text = str(value or "").strip()
    if text.startswith('"') and text.endswith('"') and len(text) >= 2:
        text = text[1:-1].strip()
    found = _REF.match(text)
    return int(found.group(1)) if found else None


def creatable(platform: Any, key: str) -> bool:
    """Whether ``platform``'s provider makes a new choice of ``key`` (``account_choice_fields``,
    ``creatable_choice``)."""
    from app.agents.graph.pipeline.schedule_settings import provider

    p = provider(platform)
    return p is not None and key in p.account_choice_fields() and p.creatable_choice(key)


def creatable_fields(platform: Any) -> list[str]:
    from app.agents.graph.pipeline.schedule_settings import provider

    p = provider(platform)
    return [k for k in p.account_choice_fields() if p.creatable_choice(k)] if p is not None else []


def choice_account(state: Any, account: str, key: str) -> tuple[Optional[dict], str]:
    """``(the connected account, "")`` the choice is made on: the user's connected account whose connection id
    ``account`` is (the id the turn's accounts line gives each; no words in it are read), when its
    network makes ``key``; with none named, the only account that makes it. ``(None, code)``:
    ``unknown_account`` (no account of theirs has that id), ``network_not_available`` (its network is not open
    to this user: ``registry.network_available``, the gate connect and the API refuse by), ``not_creatable``
    (its network makes none: refused, never moved to another account) or ``which_account`` (none named, several
    make it)."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import canonical_platform
    from app.services.networks.registry import acting_user, network_available

    accounts = [a for a in connected_accounts(state) if a.get("id")]
    wanted = str(account or "").strip()
    if not wanted:
        able = [a for a in accounts if creatable(a.get("platform"), key)]
        if len(able) == 1:
            return able[0], ""
        return None, "which_account" if able else "not_creatable"
    found = next((a for a in accounts if str(a["id"]) == wanted), None)
    if found is None:
        return None, "unknown_account"
    if not network_available(acting_user(), canonical_platform(found.get("platform"))):
        return None, "network_not_available"
    if not creatable(found.get("platform"), key):
        return None, "not_creatable"
    return found, ""


def _who(account: dict) -> str:
    from app.agents.shared.networks import account_handle
    from app.mcp import networks

    handle = account_handle(account.get("platform"), account.get("username"))
    name = networks.name(account.get("platform"))
    return f"{name} {handle}" if handle else name


def _word(platform: Any, key: str) -> str:
    """The field's name as the card shows it, lower case ("board")."""
    from app.agents.graph.pipeline.schedule_settings import card_label

    return card_label(platform, key).lower()


def _remember(state: Any, connection_id: str, choice: dict, known_read: Optional[list]) -> None:
    """The made (or found) choice in the turn's list of the account's choices (``ACCOUNT_CHOICES_KEY``)."""
    from app.agents.graph.pipeline.schedule_settings import ACCOUNT_CHOICES_KEY

    known = dict(state.get(ACCOUNT_CHOICES_KEY) or {})
    listed = known.get(connection_id)
    if listed is None:
        listed = known_read
    listed = list(listed or [])
    entry = {"value": str(choice.get("value")), "label": choice.get("label"), "detail": choice.get("detail")}
    if entry["value"] not in {str(b.get("value")) for b in listed}:
        listed.append(entry)
    known[connection_id] = listed
    state[ACCOUNT_CHOICES_KEY] = known


def _action_number(state: Any) -> Optional[str]:
    """This action's number in the batch (the executor's run scope ``a<N>``)."""
    from app.agents.shared.constants import RUN_SCOPE_KEY

    scope = str(state.get(RUN_SCOPE_KEY) or "")
    return scope[1:] if scope.startswith("a") and scope[1:].isdigit() else None


def _keep(ctx: Any, connection_id: str, key: str, choice: dict) -> None:
    from app.agents.graph.agent_v2.apply_tool import turn_id

    state = ctx.state
    turn = turn_id(state, getattr(ctx, "invocation_id", None))
    kept = state.get(CHOICES_KEY)
    made = dict(kept.get("made") or {}) if isinstance(kept, dict) and kept.get("turn") == turn else {}
    if (n := _action_number(state)) is not None:
        made[n] = {"connection_id": connection_id, "key": key, "value": str(choice.get("value")),
                   "label": choice.get("label")}
    state[CHOICES_KEY] = {"turn": turn, "made": made}


def made_choice(ctx: Any, number: int) -> Optional[dict]:
    """What choice action ``number`` made this turn, else None."""
    from app.agents.graph.agent_v2.apply_tool import turn_id

    kept = ctx.state.get(CHOICES_KEY)
    if not (isinstance(kept, dict) and kept.get("turn") == turn_id(ctx.state, getattr(ctx, "invocation_id", None))):
        return None
    return (kept.get("made") or {}).get(str(number))


def with_made_choices(ctx: Any, action: ScheduleAction) -> ScheduleAction:
    """A set_settings action with each ``"$N"`` value as the id of the choice action N made this turn (a JSON
    string), and that choice's account when the setting names none; a ``$N`` that made nothing stays as given
    (the settings op refuses it as an unknown choice)."""
    if action.op != "set_settings" or not any(choice_ref(c.value) for c in action.settings):
        return action
    settings = []
    for change in action.settings:
        number = choice_ref(change.value)
        made = made_choice(ctx, number) if number else None
        if made is None or made.get("key") != change.key:
            settings.append(change)
            continue
        update: dict[str, Any] = {"value": json.dumps(made["value"])}
        if not change.accounts and not change.network:
            update["accounts"] = [made["connection_id"]]
        settings.append(change.model_copy(update=update))
    return action.model_copy(update={"settings": settings})


def failure_line(code: str, message: str, who: str, word: str, name: str) -> str:
    """What failed, in plain words with what the user does (``account_choices_ops.create``'s codes)."""
    if code == "reconnect_required":
        return (f"I couldn't make the {word} \"{name}\": {who} needs to be reconnected first (ask me for the "
                "link). Nothing was made.")
    if code == "timeout":
        return (f"{who} didn't answer in time, so I can't tell whether the {word} \"{name}\" was made. Ask me "
                "again: if it's there, I'll use it instead of making a second one.")
    if code == "failed":
        return f"I couldn't make the {word} \"{name}\" on {who} right now. Try again in a minute."
    reason = (message or "").strip()
    return f"I couldn't make the {word} \"{name}\" on {who}" + (f": {reason}" if reason else ".")


async def _read_choices(state: Any, connection_id: str) -> Optional[list]:
    from app.agents.graph.pipeline.schedule_settings import ACCOUNT_CHOICES_KEY, read_account_choices

    known = state.get(ACCOUNT_CHOICES_KEY) or {}
    if connection_id in known:
        return None
    return (await read_account_choices(state.get("_user_id"), [connection_id])).get(connection_id)


async def run_choice(ctx: Any, action: ChoiceAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.reply_language import localize_reply
    from app.agents.tools.account_data import AccountDataError, chat_caller, run_op

    state = ctx.state
    key, name = action.key.strip(), " ".join(action.name.split())
    account, refused = choice_account(state, action.account, key)
    if account is None:
        text = REFUSALS.get(refused) or REFUSALS["not_creatable"]
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, text), code=refused)
        return
    connection = str(account["id"])
    who, word = _who(account), _word(account.get("platform"), key)
    try:
        body = await asyncio.wait_for(run_op("create_account_choice", chat_caller(state), connection_id=connection,
                                             field=key, name=name), CREATE_TIMEOUT_S)
    except AccountDataError as exc:
        logger.info("[GRAPH:v2] choice %s on %s refused: %s", key, connection, exc.code)
        yield ActionResult(ok=False, noop=True, code=exc.code,
                           text=await localize_reply(state, failure_line(exc.code, exc.message, who, word, name)))
        return
    except Exception as exc:  # noqa: BLE001 — a failure is told, never the turn's end
        import httpx

        timeout = isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException))
        code = "timeout" if timeout else "failed"
        logger.warning("[GRAPH:v2] choice %s on %s failed: %s: %s", key, connection, type(exc).__name__,
                       str(exc)[:200])
        yield ActionResult(ok=False, noop=True, code=code,
                           text=await localize_reply(state, failure_line(code, "", who, word, name)))
        return
    choice = body.get("choice") or {}
    _remember(state, connection, choice, await _read_choices(state, connection))
    _keep(ctx, connection, key, choice)
    label = str(choice.get("label") or name)
    logger.info("[GRAPH:v2] choice %s on %s: %s (already there: %s)", key, connection, choice.get("value"),
                bool(body.get("already_exists")))
    if body.get("already_exists"):
        text = f"{who} already has a {word} called \"{label}\", so I used it — no second one made."
    else:
        from app.mcp import networks

        text = (f"Made the {word} \"{label}\" on {who}. Undo won't remove it there: it only puts a post's "
                f"earlier {word} back — delete the {word} on {networks.name(account.get('platform'))} if you don't "
                "want it.")
    yield ActionResult(ok=True, noop=True, text=await localize_reply(state, text))


__all__ = ["CHOICES_KEY", "choice_account", "choice_ref", "creatable", "creatable_fields", "failure_line",
           "made_choice", "run_choice", "with_made_choices"]
