"""The SCHEDULE op ``fix_issues``: "fix them", "fix the issues on post 1" (journey 6).

Code plans each fix from the issues' codes (``services/sessions/card_issues``: ``{code, field, account_id, kind}``,
the card popover's verdict), never from words:

* ``text_too_long`` on an account → that account's version is shortened by the edit chain's writer
  (``edits._run_edit_op`` with ``EditOperation.connection_ids``, S4's per-account path: the account gets its own
  version within its network's limit, the shared text and the other accounts stay; a post going to that account
  alone is shortened in place; a named account's text over the limit to write for too, as its card counts it,
  while unnamed it is told with its length, limit and both ways out, never an all-clear:
  ``card_issues.over_write_limit``), then the edit chain's tail (``refresh_edited_versions``, ``write_saved_drafts``,
  ``apply_staged_edits``: History keeps the old text for undo). When the user asked for a thread
  (``split_quote``, their words this turn) on a network that takes threads, it is split instead with the card's
  own no-model Fit (``post_fit.split_request``) through the card's write path.
* ``setting_required`` for a title (or tags, a topic: ``schedule_settings.generatable``) → written by S3's
  generate path (``fill_generated``) and set through ``set_settings``; a Pinterest board or a Discord channel
  when the account has exactly one → that one.
* everything only the user may decide — a D6 declaration (YouTube privacy, made for kids, paid placement, Instagram
  collaborators), a Pinterest board or a Discord channel of several, media to add, a reconnect, no channel, any other issue → ONE
  question (``fix_needs_you``) with the schema's options or the Channels page. A D6 field is never filled and no
  image is drawn. Asked of the card as the fixes left it (:func:`_asks_left`).

It runs before the plan's other ops (:func:`run_with_fixes`, the apply node's one call): it reads the card as the
turn found it; the planner puts it first. Billed only when the writer changed a text (:func:`writer_ran`,
``schedule_finalize``); a split, a generated title or a question alone keeps the turn free, as every SCHEDULE turn.
The reply's lines come from the result codes (:func:`fix_line`).
"""

from __future__ import annotations

import asyncio
import logging
from copy import deepcopy
from typing import Any, Mapping, Optional

logger = logging.getLogger(__name__)

FIX_OPS = ("fix_issues",)
#: The writer's instruction for an over-limit version (its limit is the brief's own limit section).
SHORTEN = ("Shorten this post so it fits within its character limit. Keep its meaning, language, voice, links, "
           "mentions and hashtags; cut filler and repetition first.")
TEXT_TOO_LONG = "text_too_long"


def _uuid(value: Any):
    import uuid

    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _result(op: Any, code: str, ok: bool, **extra) -> dict:
    from app.services.studio_actions import ActionResult

    return ActionResult(op=getattr(op, "action", "fix_issues"), ok=ok, code=code, **extra).as_dict()


# -- reading the card (worker thread) -----------------------------------------------------------
def _read(user_id: Any, state: Any, entry: Mapping, named: Optional[list[str]], split: bool = False) -> dict:
    """The card's issues and, per account they name, its network and writing limit (one preflight per account); with a
    ``split`` asked or the account ``named``, the texts over that limit too
    (``card_issues.over_write_limit``). "Fix them" naming none stays on the publish issues (X may take the text, shortened unasked the user loses it): those texts are its
    ``over``, told and never changed."""
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.services.post_length import connection_limit
    from app.services.sessions.card_issues import card_issues, over_write_limit

    db = SessionLocal()
    try:
        user = db.get(User, _uuid(user_id))
        if user is None:
            return {"issues": [], "accounts": {}, "over": []}
        issues = card_issues(db, user, state, dict(entry), accounts=named)
        over = over_write_limit(db, user, state, entry, issues, accounts=named)
        if split or named is not None:
            issues = [*issues, *({"account_id": o["account_id"], "code": TEXT_TOO_LONG, "field": "parts",
                                  "kind": "text", "message": ""} for o in over)]
            over = []
        ids = [u for u in {_uuid(i.get("account_id")) for i in issues} if u]
        rows = db.query(SocialConnection).filter(SocialConnection.user_id == user.id,
                                                 SocialConnection.id.in_(ids)).all() if ids else []
        from app.services.plan_limits import paused_connection_ids

        paused = paused_connection_ids(db, user.id) if rows else set()  # paused past the plan's channels
        accounts = {str(c.id): {"platform": c.platform, "limit": connection_limit(c)} for c in rows
                    if c.id not in paused}
        return {"issues": issues, "accounts": accounts, "over": over}
    finally:
        db.rollback()
        db.close()


def plan_fixes(state: Any, issues: list[dict], accounts: Mapping[str, Mapping], split: bool) -> dict:
    """What code does with each issue, from its code and field alone (module docstring):
    ``{"shorten": [ids], "split": [ids], "generate": [(id, key)], "choice": [(id, key)], "ask": [items]}``."""
    from app.agents.graph.pipeline import schedule_settings as specs
    from app.agents.shared.networks import can_thread

    out: dict[str, list] = {"shorten": [], "split": [], "generate": [], "choice": [], "ask": []}
    for issue in issues:
        cid, code, kind = issue.get("account_id"), str(issue.get("code") or ""), issue.get("kind")
        field = str(issue.get("field") or "")
        platform = (accounts.get(str(cid)) or {}).get("platform") or ""
        if code == TEXT_TOO_LONG and cid:
            bucket = "split" if split and can_thread(platform) else "shorten"
            if cid not in out[bucket]:
                out[bucket].append(cid)
            continue
        if code == "setting_required" and cid:
            key = field.removeprefix("settings.")
            if specs.generatable(platform, key) and not specs.is_declaration(platform, key):
                if (cid, key) not in out["generate"]:
                    out["generate"].append((cid, key))
                continue
            if key == specs.choice_key(platform):  # a Pinterest board, a Discord channel
                choices = specs.choices_of(state, cid)
                if choices and len(choices) == 1:
                    out["choice"].append((cid, key))
                    continue
                out["ask"].append({"account_id": cid, "kind": "account_choice", "key": key, "platform": platform,
                                   "options": [str(c.get("label")) for c in choices or []]})
                continue
            out["ask"].append({"account_id": cid, "kind": "choice", "key": key, "platform": platform,
                               "options": specs.allowed_text(platform, key)})
            continue
        if code == "no_channel":
            out["ask"].append({"account_id": None, "kind": "no_channel"})
            continue
        out["ask"].append({"account_id": cid, "kind": kind if kind in ("reconnect", "media") else "other",
                           "code": code, "platform": platform, "message": str(issue.get("message") or "")})
    return out


# -- the text fixes ---------------------------------------------------------------------------
def _post(state: Any, post_id: str) -> Optional[dict]:
    return next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == post_id), None)


def _effective(post: Mapping, cid: str) -> list[str]:
    from app.agents.graph.pipeline.network_edit import _own, _shared

    return _own(dict(post), cid) or _shared(dict(post))


async def _shorten(ctx: Any, op: Any, post_id: str, ids: list[str], accounts: Mapping) -> list[dict]:
    """Each account's version shortened by the edit chain's writer (module docstring); its results."""
    from app.agents.graph.pipeline.edit_drafts import write_saved_drafts
    from app.agents.graph.pipeline.edit_first import apply_staged_edits
    from app.agents.graph.pipeline.edit_versions import refresh_edited_versions
    from app.agents.graph.pipeline.edits import _run_edit_op
    from app.agents.graph.pipeline.network_edit import ADDED_ACCOUNTS_KEY
    from app.agents.graph.pipeline.schemas import EditOperation
    from app.agents.shared.constants import TURN_CONNECTION_IDS_KEY
    from app.services import turn_credits
    from app.services.post_length import post_length

    state = ctx.state
    if isinstance(hold := await turn_credits.reserve({}, chat=True), turn_credits.Shortfall):  # billed as an edit
        return [_result(op, "text_not_fixed", False, session_post_id=post_id, connection_ids=[cid],
                        params={"credits": {"needed": hold.cost, "available": hold.balance}}) for cid in ids]
    outcomes: list[tuple[str, dict]] = []
    for index, cid in enumerate(ids):
        platform = (accounts.get(cid) or {}).get("platform") or ""
        edit = EditOperation(post_id=post_id, op="polish", instruction=SHORTEN, change_note="shortened to fit",
                             network=platform, connection_ids=cid)
        clicked = state.get(TURN_CONNECTION_IDS_KEY)
        # The account is code's pick from the issue (a structured fact), as a card tab's click is: never the
        # "which account?" a network with two of the user's accounts asks of a typed name (network_edit).
        state[TURN_CONNECTION_IDS_KEY] = [cid]
        try:
            outcome = await _run_edit_op(ctx, edit, index)
        except Exception:  # noqa: BLE001 — one account's failed writer never loses the others
            logger.exception("[GRAPH:fix] shorten of %s on post %s failed", cid, post_id)
            outcome = {"success": False, "reason": "the AI model failed to respond."}
        finally:
            state[TURN_CONNECTION_IDS_KEY] = clicked
        outcomes.append((cid, outcome))
    state[ADDED_ACCOUNTS_KEY] = None  # the version notes: this reply's own lines say it
    notes: list[str] = []
    if any(o.get("success") and o.get("kind") == "updated" for _c, o in outcomes):
        # The edit chain's tail: other accounts follow, the draft follows.
        await refresh_edited_versions(ctx, refused=notes)
        notes += await write_saved_drafts(state)
        apply_staged_edits(state)
    post = _post(state, post_id) or {}
    out = []
    for cid, outcome in outcomes:
        platform = (accounts.get(cid) or {}).get("platform") or ""
        limit = (accounts.get(cid) or {}).get("limit")
        if outcome.get("success") and outcome.get("kind") == "updated":
            length = max((post_length(platform, p) for p in _effective(post, cid)), default=0)
            out.append(_result(op, "text_shortened", True, session_post_id=post_id, connection_ids=[cid],
                               params={"length": length, "limit": limit, "notes": notes}))
        else:
            out.append(_result(op, "text_not_fixed", False, session_post_id=post_id, connection_ids=[cid],
                               params={"reason": str(outcome.get("reason") or "")}))
    return out


def _write(user_id: Any, state: Any, op: Any, post_id: str, split: list[str], settings_op: Any,
           accounts: Mapping) -> list[dict]:
    """The fixes that need no writer, through the card's write path with the turn's undo (``SetupOps._apply``,
    ``SettingsOps._setup_set_settings``) — in a worker thread."""
    from app.agents.graph.pipeline import schedule_ops
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.errors import PartsTooManyToFit
    from app.services.sessions.post_fit import split_request

    db = SessionLocal()
    try:
        user = db.get(User, _uuid(user_id))
        if user is None:
            return []
        run = schedule_ops._Run(db, user, state)
        for cid in split:
            post = _post(state, post_id)
            if post is None:
                break
            try:
                account = accounts.get(cid) or {}
                request = split_request(db, user, state, post, cid, account.get("platform") or "",
                                        int(account.get("limit") or 0))
            except PartsTooManyToFit:
                request = None
            if request is None:
                run.add(_result(op, "split_too_long", False, session_post_id=post_id, connection_ids=[cid]))
                continue
            if run._apply(op, post, request, [cid]) is not None:
                parts = _effective(_post(state, post_id) or {}, cid)
                run.add(_result(op, "text_split", True, session_post_id=post_id, connection_ids=[cid],
                                params={"parts": len(parts), "limit": (accounts.get(cid) or {}).get("limit")}))
        if settings_op is not None and (post := _post(state, post_id)) is not None:
            run._setup_set_settings(settings_op, post)
        return run.results
    finally:
        db.close()


def _open(user_id: Any, state: Any, op: Any, entry: Mapping) -> tuple[Optional[dict], list[dict]]:
    """A calendar post's board post — on the board already, else opened onto it by the setup ops' own path
    (``SetupOps.setup_board``: the ``open`` op's, its ``opened`` result) — and the results it added; None when it
    went out, sits in the Archive or can't be opened (its answer among the results). In a worker thread."""
    from app.agents.graph.pipeline import schedule_ops
    from app.database import SessionLocal
    from app.models.user import User

    db = SessionLocal()
    try:
        user = db.get(User, _uuid(user_id))
        if user is None:
            return None, [_result(op, "unknown_post", False, params={"list": op.list, "position": op.position})]
        run = schedule_ops._Run(db, user, state)
        board = run.setup_board(op, "calendar", entry)
        return board, list(run.results)
    finally:
        db.close()


# -- the op -----------------------------------------------------------------------------------
#: The ok results that changed the post.
WRITE_CODES = ("text_shortened", "text_split", "setting_set", "accounts_set")


def _asks_left(asks: list[dict], issues: list[dict], accounts: Mapping[str, Mapping], state: Any,
               split: bool) -> list[dict]:
    """``asks`` still among the card's ``issues`` as the fixes left it: a split that moved X's link out of its main
    post was still asked to."""
    def key(item: Mapping) -> tuple:
        return tuple(item.get(k) for k in ("account_id", "kind", "key", "code"))

    left = {key(item) for item in plan_fixes(state, issues, accounts, split)["ask"]}
    return [item for item in asks if key(item) in left]


def _undo_from(state: Any, post_id: str, before: Mapping) -> None:
    """The turn's setup undo record of ``post_id`` starts from the post as it was before any fix: one undo puts
    back the text through History and the accounts' own versions and settings through this record (manage_undo
    restores both) — never the version the shortening wrote. Recorded only when a fix changed it, so a
    turn that changed nothing keeps the last change's undo."""
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY, record_setup_undo, setup_before

    rows = [dict(r) for r in state.get(TURN_SETUP_UNDO_KEY) or [] if isinstance(r, Mapping)]
    row = next((r for r in rows if str(r.get("post_id")) == post_id), None)
    if row is None:
        record_setup_undo(state, post_id, before, ())
        return
    row["before"] = setup_before(before)
    state[TURN_SETUP_UNDO_KEY] = rows


async def _fix(ctx: Any, op: Any) -> list[dict]:
    """One ``fix_issues`` op (module docstring): its results, in order — the text fixes, the settings, then the
    one question."""
    from app.agents.graph.pipeline import schedule_ops
    from app.agents.graph.pipeline.op_accounts import named_accounts, op_network
    from app.agents.graph.pipeline.schedule_schemas import ScheduleOp, SchedulePlan, SettingChange
    from app.agents.graph.pipeline.schedule_settings import fill_generated
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import canonical_platform
    from app.agents.shared.turn_quotes import quoted_this_turn

    state = ctx.state
    user_id = state.get("_user_id")
    named = named_accounts(state, op)
    if named == []:
        return [_result(op, "unknown_account", False)]
    target = schedule_ops.resolve_target(state, op)
    if target is None:
        return [_result(op, "unknown_post", False, params={"list": op.list, "position": op.position})]
    where, entry = target
    opened: list[dict] = []
    if where == "calendar":  # a calendar post: opened onto the board first, as a setup op's
        entry, opened = await asyncio.to_thread(_open, user_id, state, op, entry)
        if entry is None:
            return opened
    post_id = str(entry.get("id"))
    if named is None and (network := op_network(state, op)):
        named = [str(a["id"]) for a in connected_accounts(state) if canonical_platform(a.get("platform")) == network]
    split = bool(op.split_quote) and quoted_this_turn(state, op.split_quote, asked_ok=True, chat_ok=True)
    read = await asyncio.to_thread(_read, user_id, state, entry, named, split)
    issues = read["issues"]
    if not issues and not read.get("over"):
        return [*opened, _result(op, "fix_nothing", True, session_post_id=post_id, connection_ids=list(named or []))]
    fixes = plan_fixes(state, issues, read["accounts"], split)
    logger.info("[GRAPH:fix] post %s: %s", post_id, {k: v for k, v in fixes.items() if v})
    results: list[dict] = list(opened)
    before = deepcopy(entry)
    if fixes["shorten"]:
        results += await _shorten(ctx, op, post_id, fixes["shorten"], read["accounts"])
    changes = [SettingChange(key=key, generate=True, connection_ids=[cid]) for cid, key in fixes["generate"]]
    changes += [SettingChange(key=key, connection_ids=[cid]) for cid, key in fixes["choice"]]
    settings_op = None
    if changes:
        settings_op = ScheduleOp(action="set_settings", list="board", post_id=post_id, settings=changes)
        settings_op = (await fill_generated(state, SchedulePlan(operations=[settings_op]))).operations[0]
    if fixes["split"] or settings_op is not None:
        results += await asyncio.to_thread(_write, user_id, state, op, post_id, fixes["split"], settings_op,
                                           read["accounts"])
    if any(r.get("ok") and r.get("code") in WRITE_CODES for r in results):
        _undo_from(state, post_id, before)
        if fixes["ask"] or read.get("over"):  # the card as the fixes left it
            read = await asyncio.to_thread(_read, user_id, state, _post(state, post_id) or entry, named, split)
            fixes["ask"] = _asks_left(fixes["ask"], read["issues"], read["accounts"], state, split)
    for over in read.get("over") or []:
        results.append(_result(op, "over_unasked", True, session_post_id=post_id,
                               connection_ids=[over["account_id"]], params=over))
    if fixes["ask"]:
        results.append(_result(op, "fix_needs_you", False, session_post_id=post_id,
                               connection_ids=[i["account_id"] for i in fixes["ask"] if i.get("account_id")],
                               params={"items": fixes["ask"]}))
    return results


async def run_with_fixes(ctx: Any, user_id: Any, plan: Any) -> tuple[list[dict], dict[str, str]]:
    """``schedule_ops.run_plan`` with the plan's ``fix_issues`` ops run first, on the event loop (their writer is a
    node's ``ctx.run_node``): ``(results, saved)`` — the fixes' results, then the rest's. The turn's setup undo
    record keeps both halves (its earliest before-state per post)."""
    from app.agents.graph.pipeline import schedule as branch  # its run_plan (a test's fake too)
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY, record_setup_undo, start_turn

    state = ctx.state
    fix_ops = [op for op in plan.operations if op.action in FIX_OPS]
    if not fix_ops:
        return await asyncio.to_thread(branch.run_plan, user_id, state, plan)
    start_turn(state)
    first: list[dict] = []
    for op in fix_ops:
        try:
            first += await _fix(ctx, op)
        except Exception:  # noqa: BLE001 — a failed fix never loses the turn's other answers
            logger.exception("[GRAPH:fix] fix_issues failed")
            first.append(_result(op, "failed", False))
    rest = [op for op in plan.operations if op.action not in FIX_OPS]
    if not rest:
        return first, {}
    kept = list(state.get(TURN_SETUP_UNDO_KEY) or [])
    results, saved = await asyncio.to_thread(branch.run_plan, user_id, state,
                                             plan.model_copy(update={"operations": rest}))
    fresh = list(state.get(TURN_SETUP_UNDO_KEY) or [])
    state[TURN_SETUP_UNDO_KEY] = kept
    for row in fresh:
        record_setup_undo(state, row["post_id"], row["before"], row.get("cancelled") or ())
    return first + results, saved


def writer_ran(results: list[dict]) -> bool:
    """Whether this turn's fix changed a text with the writer: the turn is billed then, and only then."""
    return any(r.get("op") in FIX_OPS and r.get("ok") and r.get("code") == "text_shortened" for r in results)


# -- the reply's lines (English only for now) ------------------------------------
#: The asks nothing said in the chat answers: done on the card or the Channels page.
OWN_STEP_KINDS = ("media", "reconnect")


def _ask_line(state: Any, item: Mapping, many: bool = False) -> str:
    """One ask's line; ``many``: the block is about several posts."""
    from app.agents.graph.pipeline import schedule_settings as specs
    from app.agents.graph.pipeline.schedule_card_ops import _label
    from app.agents.shared.connected_accounts import none_connected
    from app.agents.shared.state_helpers import CHANNELS_LINK

    who = _label(state, item.get("account_id")) or "An account"
    kind, platform, key = item.get("kind"), str(item.get("platform") or ""), str(item.get("key") or "")
    if kind == "no_channel":
        goes = "They go" if many else "It goes"
        if none_connected(state):  # nothing to choose from: their own step, no control named
            return f"- {goes} to no account yet: connect a channel in {CHANNELS_LINK}."
        card, them = ("their cards", "they") if many else ("its card", "it")
        return (f"- {goes} to no account yet: pick a channel on {card}, or tell me which accounts {them} "
                "should go to.")
    if kind == "reconnect":
        return f"- {who}: reconnect it on the Channels page."
    if kind == "media":
        return f"- {who}: {str(item.get('message') or 'it needs media').rstrip('.')} — add it on the card (I won't make one unless you ask)."
    if kind == "account_choice":
        listed, word = ", ".join(item.get("options") or []), specs.label(platform, key)
        return f"- {who}: which {word}? {listed}." if listed else f"- {who}: pick its {word} on the card."
    if kind == "choice":
        return f"- {who}: {specs.label(platform, key)} — {item.get('options') or 'set it on the card'}?"
    return f"- {who}: {str(item.get('message') or 'fix it on the card').rstrip('.')}."


def merge_fix_asks(state: Any, results: list[dict]) -> list[dict]:
    """One ask block for the board posts that need the same of the user (the same lines about the same accounts):
    their ``fix_needs_you`` results join into the first, their board numbers in ``params.board_ns``."""
    merged: list[dict] = []
    first_of: dict[Any, dict] = {}
    for r in results:
        params = r.get("params") or {}
        if r.get("op") not in FIX_OPS or r.get("code") != "fix_needs_you" or not r.get("board_n"):
            merged.append(r)
            continue
        same = frozenset((str(i.get("account_id")), i.get("kind"), _ask_line(state, i))
                         for i in params.get("items") or [])
        first = first_of.get(same)
        if first is None:
            first = first_of[same] = {**r, "params": {**params, "board_ns": []}}
            merged.append(first)
        first["params"]["board_ns"].append(r["board_n"])
    return merged


def fix_line(state: Any, r: dict, uk: bool) -> Optional[str]:
    """The reply's line for a ``fix_issues`` result, else None."""
    if r.get("op") not in FIX_OPS:
        return None
    from app.agents.graph.pipeline.schedule_card_ops import _label
    from app.agents.shared.connected_accounts import none_connected
    from app.agents.graph.schedule_finalize import _nets
    from app.services import turn_credits

    code, params, n = r.get("code"), r.get("params") or {}, r.get("board_n")
    post, lower = (f"Post {n}", f"post {n}") if n else ("That post", "that post")
    ids = [str(c) for c in r.get("connection_ids") or []]
    who = _label(state, ids[0]) if ids else ""
    who = who or _nets(state, ids) or "that account"
    if code == "fix_nothing":
        if ids:  # the accounts asked about alone: the post's others were not read
            return f"{post}, {who if len(ids) == 1 else _nets(state, ids) or who}: nothing to fix there."
        return f"{post} has nothing to fix — it can go out as it is."
    if code == "over_unasked":
        network = _nets(state, ids) or "that account"
        size = f"{params.get('length')} characters" if params.get("parts") == 1 else (
            f"its longest part is {params.get('length')} characters")
        return (f"{post}, {who}: {size}, over {params.get('limit')} — it can go out there only if that account's plan is "
                f"paid, which I can't see. I left it as it is: say \"shorten it for {network}\" or \"split it into a "
                f"thread for {network}\".")
    if code == "text_shortened":
        notes = " ".join(params.get("notes") or [])
        return (f"{post}, {who}: shortened to {params.get('length')} characters to fit its {params.get('limit')} "
                f"limit.{f' {notes}' if notes else ''}")
    if code == "text_split":
        return f"{post}, {who}: split into {params.get('parts')} parts, each within {params.get('limit')} characters."
    if code == "split_too_long":
        return f"{post}, {who}: it's too long to split into a thread — I left it as it was."
    if code == "text_not_fixed" and (short := params.get("credits")):
        return (f"{post}, {who}: I couldn't shorten it to fit. "
                + turn_credits.refusal_line(
                    turn_credits.Shortfall(short["needed"], short["available"], turn_credits.over_budget())))
    if code == "text_not_fixed":
        reason = str(params.get("reason") or "").rstrip(".")
        return f"{post}, {who}: I couldn't shorten it to fit{f' — {reason}' if reason else ''}."
    if code == "fix_needs_you":
        from app.agents.graph.pipeline.blocker_line import _posts_label

        items, numbers = params.get("items") or [], set(params.get("board_ns") or [])  # merge_fix_asks
        lines = [_ask_line(state, item, len(numbers) > 1) for item in items]
        # Only where an answer in words does something. A post on no account has that one issue; with none connected
        # there is nothing to tell the agent.
        told = not none_connected(state) and any(i.get("kind") not in OWN_STEP_KINDS for i in items)
        tail = "\n\nTell me and I'll set them." if told else ""
        return (f"To finish {_posts_label(list(numbers)) if numbers else lower}, I need you for:\n"
                + "\n".join(dict.fromkeys(lines)) + tail)
    if code in ("unknown_post", "post_not_found"):
        return "I couldn't find that post on the board — tell me its number."
    if code == "unknown_account":
        return "That account isn't one you have connected — connect it on the Channels page."
    if code == "publishing":
        return f"{post} is publishing right now, so I left it as it was — ask me again in a minute."
    if code == "multipart_unsupported":
        return f"{post}, {who}: that network takes no threads, so I left it as it was."
    return f"I couldn't fix {lower} just now, so nothing changed there — try again."


__all__ = ["FIX_OPS", "fix_line", "merge_fix_asks", "plan_fixes", "run_with_fixes", "writer_ran"]
