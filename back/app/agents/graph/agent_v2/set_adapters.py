"""Sets in the Postory Agent chat: the user's own Sets, read, saved, used.

* **Read** — ``get_my_settings part="sets"`` (``user_settings_adapters.read_sets``: ``list_sets``).
* **Used** — a create naming a Set (``CreateAction.set``): :func:`resolve_set` reads its live accounts and setup
  (``set_ops.resolve``: a Set none of theirs, or one whose accounts are all gone, is refused — never the chat's own
  accounts in its place); ``adapters.post_plan`` names its accounts as accounts the user named
  (``destination_account.requested_accounts``), so the writer writes for its first account's network and the others
  take versions (in the Set's own order: ``destination_account.IN_ORDER_KEY``); then, before anything places or
  schedules them, :func:`apply_setup` lays its network settings on each new post still staged, through the card's own
  setup write (``card_change.apply_card_change``), and :func:`setup_lines` says what was left out. A board post holds no first comment or labels of its own: a
  Set's are said, not applied (the composer's "Start from a set" and ``create_draft(set=…)`` carry them).
* **Saved / changed / deleted** — the rare kind ``set`` (:func:`run_set`): ``save_set`` from a board post's draft
  (one never saved is saved to the drafts first, as the composer's "Save as set" does) or from the action's own
  fields, no post touched (:func:`_changes`), or ``delete_set``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, AsyncIterator
from uuid import UUID

from app.agents.graph.agent_v2.actions import ManageAction, SetAction
from app.agents.graph.agent_v2.adapters import ActionResult

logger = logging.getLogger(__name__)

#: The user's Sets as the chat agent knows them each turn (:func:`read_sets_index`).
SETS_KEY = "_v2_sets"
#: At most this many are named; the rest by ``get_my_settings`` part "sets".
LIST_MAX = 50
#: A post this turn made, before the barrier puts it on the board.
_STAGED = "_pending_post:"


def _caller(state: Any):
    from app.agents.tools.account_data import chat_caller

    return chat_caller(state)


async def _said(state: Any, text: str) -> str:
    from app.agents.graph.reply_language import localize_reply

    return await localize_reply(state, text) if text else ""


def _q(words: Any) -> str:
    from app.agents.graph.reply_language import quoted

    return quoted(words)


# --------------------------------------------------------------------------- #
# Known by name every turn
# --------------------------------------------------------------------------- #
async def read_sets_index(state: Any) -> list | None:
    """``[{name, accounts}]`` of the user's Sets for the turn (:data:`SETS_KEY`): a Set named in passing ("with my
    LinkedIn first set") is known for one, not read as a network's name. None in an AI app's turn or a failed read."""
    from app.agents.graph.pipeline.carousel import mcp_run
    from app.mcp import set_ops

    caller = None if mcp_run(state) else _caller(state)
    if caller is None:
        return None
    try:
        body = await asyncio.to_thread(set_ops.run_list, caller)
    except Exception:  # noqa: BLE001 — the turn goes on; get_my_settings still reads them
        logger.warning("[GRAPH:v2] sets not read", exc_info=True)
        return None
    return [{"name": s["name"], "accounts": [a["label"] for a in s["accounts"] if a.get("connected", True)]}
            for s in body["sets"]]


def sets_block(state: Any) -> str:
    """The chat agent's list of them, or '' with none."""
    from app.agents.shared.fence import fence

    items = state.get(SETS_KEY) if state is not None else None
    if not isinstance(items, list) or not items:
        return ""
    lines = "\n".join(f"{_q(s['name'])}: {', '.join(s['accounts']) or 'no account left'}" for s in items[:LIST_MAX])
    more = f"\n{len(items) - LIST_MAX} more: get_my_settings part sets." if len(items) > LIST_MAX else ""
    return ("## Their Sets\nSaved accounts with their setup, by name. A post asked for with one of them, quoted or "
            "not, is `create` with `set` (its name) and no `networks`: a network's name inside a Set's name is part "
            f"of that name.\n{fence('user-sets', lines)}{more}\n\n")


# --------------------------------------------------------------------------- #
# Used by a create
# --------------------------------------------------------------------------- #
async def resolve_set(state: Any, ref: str) -> dict:
    """The Set ``ref`` names (``set_ops.resolve``), or ``{"error", "code"}`` (module docstring)."""
    from app.mcp import set_ops
    from app.mcp.errors import McpFailure
    from app.services.coded_http_error import CodedHTTPException

    caller = _caller(state)
    if caller is None:
        return {"error": "No user for this chat.", "code": "no_user"}
    try:
        return await asyncio.to_thread(set_ops.resolve, caller, ref)
    except McpFailure as exc:
        names = [str(s.get("name")) for s in (exc.fields or {}).get("sets") or []]
        theirs = f" Your sets: {', '.join(names)}." if names else " You have no sets yet."
        return {"error": exc.message + (theirs if exc.code == "not_found" else ""), "code": exc.code}
    except CodedHTTPException as exc:
        return {"error": str(exc.detail), "code": exc.code}


def _write_settings(state: Any, user_id: UUID, board_id: str, settings: dict) -> Any:
    """The Set's settings for the staged post's own accounts, written as the card writes them; the
    ``CardChangeResult``, or None when none of its accounts has one. Worker thread."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.schemas.post import ConnectionPlatformSettingsInput
    from app.schemas.session import UpdateSessionPostRequest
    from app.services.sessions.card_change import _accounts_of, _plain, apply_card_change

    plain = _plain(state)
    board = plain.get(f"{_STAGED}{board_id}")
    if not isinstance(board, dict):
        return None
    accounts = set(_accounts_of(plain, board))
    wanted = {UUID(str(cid)): ConnectionPlatformSettingsInput(**values)
              for cid, values in settings.items() if str(cid) in accounts and values}
    if not wanted:
        return None
    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        # Not on the board yet (the executor's barrier puts it there): the card write reads it there.
        view = {**plain, "posts": [*(plain.get("posts") or []), board]}
        return apply_card_change(db, user, view, board_id,
                                 UpdateSessionPostRequest(connection_platform_settings=wanted))
    finally:
        db.close()


async def apply_setup(state: Any, from_set: dict, made: list) -> list[str]:
    """Each new post, still staged (``_pending_post:<id>``), takes the Set's network settings (module docstring), so
    a placing after it saves them; the refusal codes, for :func:`setup_lines`."""
    caller, refused = _caller(state), []
    settings = from_set.get("network_settings") or {}
    for pid in made if settings and caller is not None else []:
        try:
            result = await asyncio.to_thread(_write_settings, state, caller.user_id, str(pid), settings)
        except Exception:  # noqa: BLE001 — the posts stand; the reply says their settings did not go on
            logger.exception("[GRAPH:v2] set %s settings on post %s failed", from_set.get("set_id"), pid)
            refused.append("save_failed")
            continue
        if result is None:
            continue
        if result.ok:
            state[f"{_STAGED}{pid}"] = result.post
        else:
            logger.info("[GRAPH:v2] set %s settings on post %s refused: %s", from_set.get("set_id"), pid, result.code)
            refused.append(result.code)
    return refused


def _listed(words: list[str]) -> str:
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


def setup_lines(from_set: dict, refused: list[str]) -> str:
    """The lines the reply adds: accounts the Set dropped, settings refused, and what a chat post does not carry."""
    from app.mcp.default_account import label_for

    name = _q(from_set.get("set_name") or "")
    lines = []
    dropped = from_set.get("dropped_accounts") or []
    if dropped:
        who = ", ".join(label_for(d.get("platform"), d.get("handle")) or str(d.get("platform")) for d in dropped)
        lines.append(f"No longer connected, so left out of the set {name}: {who}.")
    if refused:
        lines.append(f"The network settings of the set {name} could not be put on the post ({refused[0]}); "
                     "set them on the post's card.")
    extra = [w for k, w in (("first_comment", "first comment"), ("labels", "tags"), ("set_plug", "Auto-plug"))
             if from_set.get(k)]
    if extra:
        lines.append(f"The {_listed(extra)} from the set {name} {'are' if len(extra) > 1 else 'is'} not on this post. "
                     f"Start from the set in the composer to get {'them' if len(extra) > 1 else 'it'}.")
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The rare kind ``set``
# --------------------------------------------------------------------------- #
#: What a Set holds beside its accounts, as a reply names it.
_HOLDS = (("parts", "starter text"), ("first_comment", "first comment"), ("labels", "tags"), ("plug", "Auto-plug"))


def _accounts_line(body: dict) -> str:
    return ", ".join(a.get("label") or "" for a in (body.get("set") or {}).get("accounts") or [])


async def _set_named(caller: Any, ref: str) -> dict:
    """The user's Set ``ref`` names (its id, or its name in any case) as ``list_sets`` answers it, else {}."""
    from app.agents.tools.account_data import run_op

    wanted = ref.strip().lower()
    rows = (await run_op("list_sets", caller)).get("sets") or [] if wanted else []
    return next((r for r in rows if wanted in (str(r.get("id")), str(r.get("name")).lower())), {})


def _changes(state: Any, action: SetAction, current: dict) -> dict:
    """``save_set``'s fields for what the action sends, over the Set as it is (``current``; {} for a new one)."""
    from app.agents.graph.pipeline.schedule_settings import field_specs
    from app.agents.graph.pipeline.schedule_settings_ops import community_id_from, typed_value
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import canonical_platform

    held = [str(a["connection_id"]) for a in current.get("accounts") or []]
    ids = held
    if action.accounts:
        named = [str(i) for i in action.accounts]
        ids = {"only": named, "add": [*held, *(i for i in named if i not in held)],
               "remove": [i for i in held if i not in named]}[action.accounts_mode]
    networks = {str(a.get("id")): str(a.get("platform") or "") for a in connected_accounts(state)}
    settings: dict[str, dict] = {}
    for change in action.settings:
        for cid in change.accounts or [i for i in ids if i in networks and (
                networks[i] == canonical_platform(change.network) if change.network else change.key in field_specs(networks[i]))]:
            value = typed_value(networks.get(str(cid), ""), change.key, change.value)
            if change.key == "community_id" and value is not None:
                value = community_id_from(str(value)) or value
            settings.setdefault(str(cid), {})[change.key] = value
    return {
        **({"connection_ids": ids} if action.accounts else {}),
        **({"network_settings": settings} if settings else {}),
        **{key: getattr(action, key) for key in ("parts", "first_comment", "first_comment_delay_seconds", "labels")
           if getattr(action, key) is not None},
    }


async def run_set(ctx: Any, action: SetAction, made: dict) -> AsyncIterator[ActionResult]:
    from app.agents.graph.agent_v2.automation_adapters import _post
    from app.agents.graph.agent_v2.calendar_adapters import run_manage
    from app.agents.tools.account_data import AccountDataError, run_op

    state = ctx.state
    caller = _caller(state)
    if caller is None:
        yield ActionResult(ok=False, noop=True, text=await _said(state, "No user for this chat."), code="no_user")
        return
    drafted = ""
    try:
        if action.op == "delete":
            body = await run_op("delete_set", caller, set=action.set.strip())
            text = f"Deleted the set {_q(body.get('name') or action.set.strip())}. Posts made from it stay."
        elif not action.target.strip():
            ref, name = action.set.strip(), action.name.strip()
            fields = _changes(state, action, await _set_named(caller, ref))
            if action.settings and not fields.get("network_settings"):
                yield ActionResult(ok=False, noop=True, code="not_found", text=await _said(
                    state, "None of this set's connected accounts takes that setting, so nothing was changed."))
                return
            if ref:
                fields["set"] = ref
            body = await run_op("save_set", caller, name=name or None, replace=action.replace and not ref, **fields)
            kept = body.get("set") or {}
            verb = "Saved" if body.get("created") else "Updated" if ref else "Replaced"
            holds = [word for key, word in _HOLDS if kept.get(key)]
            text = (f"{verb} the set {_q(kept.get('name') or name or ref)}: {_accounts_line(body)}"
                    + (f"; with {_listed(holds)}." if holds else "."))
        else:
            post_id, where, code = await _post(ctx, action.target, made)
            if code == "not_saved":
                kept = None
                async for item in run_manage(
                    ctx, ManageAction(kind="manage", op="save_draft", targets=[action.target]), made,
                ):
                    if isinstance(item, ActionResult):
                        kept = item
                    else:
                        yield item
                if kept is None or not kept.ok:
                    yield kept or ActionResult(ok=False, noop=True, code="failed")
                    return
                post_id, where, code = await _post(ctx, action.target, made)
                drafted = f" {where[:1].upper()}{where[1:]} is in your drafts now too."
            if not post_id:
                yield ActionResult(ok=False, noop=True, code=code or "not_found",
                                   text=await _said(state, "I couldn't tell which post to save as a set."))
                return
            before = await _set_named(caller, action.name) if action.replace else {}
            body = await run_op("save_set", caller, post_id=post_id, name=action.name.strip() or None,
                                replace=action.replace)
            saved = body.get("set") or {}
            verb = "Saved" if body.get("created") else "Replaced"
            text = f"{verb} the set {_q(saved.get('name') or action.name)}: {_accounts_line(body)}.{drafted}"
            if lost := [word for key, word in _HOLDS if before.get(key) and not saved.get(key)]:
                text += f" The {_listed(lost)} it had {'are' if len(lost) > 1 else 'is'} gone: this post has none."
    except AccountDataError as exc:
        logger.info("[GRAPH:v2] set %s refused: %s", action.op, exc.code)
        line = exc.message
        if exc.code == "set_name_taken":
            line = f"You already have a set called {_q(action.name.strip())}. " + (
                "Should I replace it, or save this under another name?" if not action.set.strip() else "Pick another name.")
        yield ActionResult(ok=False, noop=True, code=exc.code, text=await _said(state, line))
        return
    logger.info("[GRAPH:v2] set %s done", action.op)
    yield ActionResult(ok=True, noop=True, text=await _said(state, text))


__all__ = ["SETS_KEY", "apply_setup", "read_sets_index", "resolve_set", "run_set", "sets_block", "setup_lines"]
