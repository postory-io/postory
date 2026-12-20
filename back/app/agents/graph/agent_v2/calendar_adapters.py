"""Schedule, publish, manage and image actions through today's apply nodes.

* **schedule / publish** — the ``SchedulePlan`` the schedule planner would have written, over the list
  ``schedule_context`` builds (``schedule._accounts``: the calendar of every account a post may be named
  on, the account names), each ``cal:`` post of the action added to it from the user's own posts
  (``post_finder.post_items``); then ``schedule_apply`` -> ``schedule_finalize``. Every op names its post
  by id (``named_by="number"``: never switched to another post by the which-post guards) and says
  its fields are the agent's read of the chat (``turn_quotes.AGENT_READ``), which today's gates take: a day with no
  hour is asked its time (``schedule_hour``), an X community is set only from its link (``schedule_settings_ops``). ``publish`` is today's ``publish_now`` op: an offer card
  the user's click alone publishes (``publish_confirmed_node``). The undo record each run starts
  (``setup_undo.start_turn``) is the executor's to coalesce across actions.
* **manage** — a board post's save or archive is the ``ManagePlan`` (``manage_apply`` -> ``manage_finalize``;
  an archive is an offer only its click archives); ``undo`` is its ``restore_last``; a calendar post's
  restore, archive or save is the schedule op of that name on it; ``delete_forever`` is today's delete-forever
  answer (``manage_finalize``'s forever line), whichever post; ``set_default_account`` is MCP's
  (``media_data_adapters``); ``set_instructions`` of an account's bio, writing profile or posting language is
  the account page's write (``account_settings_adapters``).
* **image** — the ``ImagePlan`` the image planner would have written, one picture for the named post
  or kept in the chat (``chat_only``), both ``place_named``, else where the user's Where pick or the usual rule
  puts it; drawn by ``image_offers`` (its reply and noop) -> ``image_done``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import ImageAction, ManageAction, PublishAction, ScheduleAction
from app.agents.graph.agent_v2.adapters import ActionResult, _Step, agent_read, run_step
from app.agents.graph.agent_v2.edit_adapters import NOT_FOUND_LINE
from app.agents.graph.agent_v2.named_zone import zoned
from app.agents.graph.agent_v2.refs import Targets, resolve
from app.agents.graph.agent_v2.validate import PAGE_SECTIONS
from app.agents.graph.pipeline.settings_cover import CHAT_PHOTO
from app.agents.shared.turn_quotes import AGENT_READ

logger = logging.getLogger(__name__)

#: ScheduleAction.op -> ScheduleOp.action.
SCHEDULE_OPS = {"schedule": "schedule", "next_slot": "schedule_next_slot", "move": "move", "cancel": "cancel",
                "set_accounts": "set_accounts", "set_settings": "set_settings", "use_shared_text": "use_shared_text",
                "fix_issues": "fix_issues", "retry": "retry", "duplicate": "duplicate"}
#: The ops a time goes with (``schedule_ops.resolve_time`` reads it there).
TIMED_OPS = ("schedule", "move", "retry", "duplicate")
#: ManageAction ops on the user's own settings (``manage_settings``), never on a post.
SETTINGS_OPS = ("set_instructions", "set_voice", "save_skill", "delete_skill", "save_element",
                "delete_element")


def _listing(user_id: str, state: dict, calendar_ids: list[str]) -> tuple[list[dict], dict[str, str]]:
    """``schedule_context``'s list and account names (worker thread), with the action's calendar posts added
    when the list lacks them (the user's own posts only)."""
    import uuid as uuid_mod

    from app.agents.graph.pipeline.schedule import _accounts
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.post_finder import post_items

    listing, names = _accounts(user_id, state, True)
    listed = {str(i.get("post_id")) for i in listing}
    missing = [i for i in calendar_ids if i not in listed]
    if missing:
        db = SessionLocal()
        try:
            user = db.get(User, uuid_mod.UUID(str(user_id)))
            listing = listing + ([{**i, "found": True} for i in post_items(db, user, missing)] if user else [])
        finally:
            db.close()
    return listing, names


async def _list(state: Any, calendar_ids: list[str], settings: bool) -> None:
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY, SCHEDULE_FOUND_KEY, SCHEDULE_LIST_KEY
    from app.agents.graph.pipeline.schedule_settings import load_account_choices

    user_id = state.get("_user_id")
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    listing, names = await asyncio.to_thread(_listing, str(user_id), snapshot, calendar_ids) if user_id else ([], {})
    state[SCHEDULE_LIST_KEY] = listing
    state[SCHEDULE_ACCOUNTS_KEY] = {cid: name.split(" ")[0] for cid, name in names.items()}
    state[SCHEDULE_FOUND_KEY] = None
    if settings:
        await load_account_choices(state)  # a Pinterest board, a Discord channel is a setting (schedule_context's read)


def _where(targets: Targets) -> list[dict]:
    return ([{"list": "board", "post_id": pid, "named_by": "number"} for pid in targets.board]
            + [{"list": "calendar", "post_id": pid, "named_by": "number"} for pid in targets.calendar])


def schedule_ops(action: ScheduleAction, targets: Targets) -> list[dict]:
    """The ``ScheduleOp`` dicts for ``action`` on its resolved posts (module docstring)."""
    base: dict[str, Any] = {"action": SCHEDULE_OPS[action.op]}
    if action.op in TIMED_OPS and (action.op in ("schedule", "move") or action.at.strip()):
        base.update(at_local=zoned(action.at, action.at_zone),
                    at_quote=agent_read(action.at.strip()),
                    hour_quote=agent_read(action.at.strip() and not action.day_only))
    if action.op == "next_slot":
        base.update(at_quote=agent_read(action.from_day), range={"from_date": action.from_day, "to_date": action.until_day})
    if action.accounts:
        base.update(connection_ids=list(action.accounts), accounts_quote=AGENT_READ)
    if action.op == "set_accounts":
        base["accounts_mode"] = action.accounts_mode
    if action.op == "fix_issues" and action.split:
        base["split_quote"] = AGENT_READ  # the over-limit text split by the card's Fit, not shortened
    if action.op == "set_settings":
        # A cover from a chat photo is the resolver's structured reference in the value (``settings_cover``: the
        # v1 planner's SettingChange has no room for a field of its own, the grammar budget).
        base["settings"] = [{"key": c.key, "value": json.dumps({CHAT_PHOTO: c.photo}) if c.photo > 0 else c.value,
                             "value_quote": AGENT_READ, "network": c.network,
                             "connection_ids": list(c.accounts), "accounts_quote": agent_read(c.accounts),
                             **({"shortened": True} if c.shortened else {})}
                            for c in action.settings]
    networks = [] if action.accounts else list(dict.fromkeys(action.networks))
    out = []
    for where in _where(targets):
        for network in networks or [""]:
            op = {**base, **where}
            if network:
                op.update(network=network, network_quote=AGENT_READ, accounts_quote="")
            out.append(op)
    return out


def _helper(result: dict) -> bool:
    """A result the op's own path adds on the way, not one the action asked: a calendar post opened onto the
    board for a setup op (``schedule_more_ops.open_onto_board``'s ``opened``)."""
    return result.get("op") == "open" and result.get("code") == "opened"


def judged(results: list[dict], *, opens: bool = False) -> tuple[bool, list[str]]:
    """``(ok, refused)``: ok when every op the action asked ended ok (helper results aside, :func:`_helper`) —
    an account added on one network and asked on another is not; ``refused`` names the posts
    of the ops that did not (``"id:<board id>"``, ``"cal:<post id>"``)."""
    asked = [r for r in results if isinstance(r, dict) and (opens or not _helper(r))]
    refused: list[str] = []
    for result in asked:
        if result.get("ok"):
            continue
        for key, value in (("id", result.get("session_post_id")), ("cal", result.get("post_id"))):
            if value and f"{key}:{value}" not in refused:
                refused.append(f"{key}:{value}")
    return bool(asked) and all(r.get("ok") for r in asked), refused


def any_done(results: list[dict], *, opens: bool = False) -> bool:
    """Whether an op the action asked ended ok (:func:`judged`'s ops): one of two posts saved is."""
    return any(isinstance(r, dict) and (opens or not _helper(r)) and r.get("ok") for r in results)


async def run_schedule_plan(ctx: Any, ops: list[dict], calendar_ids: list[str],
                            ) -> AsyncIterator[Union[Event, ActionResult]]:
    """``ops`` through ``schedule_apply`` -> ``schedule_finalize`` (module docstring)."""
    from app.agents.graph.agent_v2.generation_placing import note_results
    from app.agents.graph.pipeline.schedule import schedule_apply_node
    from app.agents.graph.pipeline.schedule_ops import TURN_ACTIONS_KEY
    from app.agents.graph.schedule_finalize import schedule_finalize_node

    state = ctx.state
    state["_turn_intent"] = "SCHEDULE"
    await _list(state, calendar_ids, any(op.get("action") == "set_settings" for op in ops))
    state[TURN_ACTIONS_KEY] = []
    step = _Step()
    async for event in run_step(schedule_apply_node, ctx, {"operations": ops}, step):
        yield event
    final = _Step()
    async for event in run_step(schedule_finalize_node, ctx, step.output, final):
        yield event
    results = list(state.get(TURN_ACTIONS_KEY) or [])
    logger.info("[GRAPH:v2] schedule: %s", [(r.get("op"), r.get("code")) for r in results])
    note_results(state, results)
    # A manage open asked for the opening itself: its ``opened`` is the action's result, no helper.
    opens = all(op.get("action") == "open" for op in ops)
    ok, refused = judged(results, opens=opens)
    yield ActionResult(ok=ok, noop=bool(state.get("_noop")), text=final.message, refused=refused,
                       some_done=any_done(results, opens=opens))


async def run_schedule(ctx: Any, action: ScheduleAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.agent_v2.choice_adapters import with_made_choices

    action = with_made_choices(ctx, action)  # a setting's "$N": the choice action N made this turn
    targets = await resolve(ctx.state, action.targets, made, on_board=False)
    if targets.code or not (targets.board or targets.calendar):
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
        return
    if action.at_zone.strip():
        from app.agents.action_settings import set_named_zone

        set_named_zone(ctx.state, action.at_zone)  # the reply tells its time there too
    async for item in run_schedule_plan(ctx, schedule_ops(action, targets), targets.calendar):
        yield item


async def run_publish(ctx: Any, action: PublishAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    targets = await resolve(ctx.state, [action.target], made, on_board=False)
    if targets.code or len(targets.board) + len(targets.calendar) != 1:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
        return
    op: dict[str, Any] = {"action": "publish_now", **_where(targets)[0]}
    if action.accounts:
        op.update(connection_ids=list(action.accounts), accounts_quote=AGENT_READ)
    async for item in run_schedule_plan(ctx, [op], targets.calendar):
        yield item


#: An undo naming a post off the board.
UNDO_OFF_BOARD_LINE = "I can undo only a change made in this chat, to a post on it."
#: ManageAction.op on a calendar post -> its schedule op.
_CALENDAR_MANAGE = {"restore": "restore", "archive": "delete", "save_draft": "save_draft", "open": "open"}
#: What today's manage_apply returns for "delete it forever" (``pipeline/manage.py``): no op runs, the reply is
#: ``archive_offer.forever_line``.
FOREVER_SUMMARY = {"done": 0, "failed": 0, "delete_forever": True}
#: An open naming a post already on the board.
ON_BOARD_LINE = "That post is on the board already."


def _put_away(state: Any, op: str, board: list[str], summary: dict) -> list[str]:
    """The board posts whose reply here answers for them (``blocker_line.record``): those an archive offers, and those
    a save put in a draft on no account, which its reply says (``save_accounts.saved_where``). Any other save names
    nothing that holds its post back: "Saved to drafts!" beside an edit of an over-limit post lost its Heads-up."""
    if op == "archive":
        return board if summary.get("archive_offered") else []
    if op != "save_draft":
        return []
    on_board = [str(p.get("id")) for p in state.get("posts") or []]
    return [on_board[s["post"] - 1] for s in summary.get("saves") or [] if s.get("post") and s.get("on_no_account")]


async def run_manage(ctx: Any, action: ManageAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.manage_finalize import manage_finalize_node
    from app.agents.graph.pipeline.manage import manage_apply_node

    state = ctx.state
    if action.op == "set_default_account":
        from app.agents.graph.agent_v2.media_data_adapters import run_default_account

        async for item in run_default_account(ctx, action):
            yield item
        return
    if action.op == "set_default_model":
        from app.agents.graph.agent_v2.saved_models import run_default_model

        async for item in run_default_model(ctx, action):
            yield item
        return
    if action.op == "set_instructions" and action.section in PAGE_SECTIONS:
        from app.agents.graph.agent_v2.account_settings_adapters import run_page_field

        async for item in run_page_field(ctx, action):
            yield item
        return
    if action.op in SETTINGS_OPS:
        async for item in run_settings(ctx, action):
            yield item
        return
    if action.op == "disconnect":
        # Never the agent's: the Channels page's link, nothing disconnected.
        from app.agents.graph.agent_v2.user_settings_adapters import _said, disconnect_line

        logger.info("[GRAPH:v2] manage disconnect: answered with the Channels link")
        yield ActionResult(ok=True, noop=True, text=await _said(state, disconnect_line()))
        return
    if action.op == "delete_forever":
        # Never the agent's: today's planner answer for it, whichever post (manage_apply's
        # delete_forever summary), worded by manage_finalize in the reply's language with the Archive link.
        state["_turn_intent"] = "MANAGE"
        final = _Step()
        async for event in run_step(manage_finalize_node, ctx, FOREVER_SUMMARY, final):
            yield event
        yield ActionResult(ok=True, noop=True, text=final.message)
        return
    targets = await resolve(state, action.targets, made, on_board=False)
    if targets.code:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code)
        return
    if action.op == "undo" and targets.calendar:
        # An undo takes back a change this chat made, on its board: a calendar post has none here.
        yield ActionResult(ok=False, noop=True, text=UNDO_OFF_BOARD_LINE, code="unsupported")
        return
    from app.agents.graph.pipeline.blocker_line import record

    texts: list[str] = []
    halves: list[bool] = []
    done: list[bool] = []  # whether each half did any of it (one of two posts saved): ``some_done``
    refused: list[str] = []
    if targets.calendar:
        ops = [{"action": _CALENDAR_MANAGE[action.op], "list": "calendar", "post_id": pid, "named_by": "number"}
               for pid in targets.calendar]
        async for item in run_schedule_plan(ctx, ops, targets.calendar):
            if isinstance(item, ActionResult):
                texts.append(item.text)
                halves.append(item.ok)
                done.append(item.ok or item.some_done)
                refused += item.refused
            else:
                yield item
    if action.op == "open" and targets.board:
        # On the board already: nothing to open (the calendar half put the others there).
        from app.agents.graph.reply_language import localize_reply

        texts.append(await localize_reply(state, ON_BOARD_LINE))
        halves.append(True)
        done.append(True)
    elif targets.board or action.op == "undo":
        state["_turn_intent"] = "MANAGE"
        name = {"save_draft": "save_to_drafts", "archive": "archive", "undo": "restore_last"}[action.op]
        # An undo of named posts takes back each one's own last change (``run_undo(post_id)``); only an undo
        # naming none is the chat's last change as a whole.
        ops = [{"action": name, "post_id": pid} for pid in targets.board] if targets.board or action.op != "undo" \
            else [{"action": name}]
        step = _Step()
        async for event in run_step(manage_apply_node, ctx, {"operations": ops,
                                                              "target_quote": AGENT_READ}, step):
            yield event
        final = _Step()
        async for event in run_step(manage_finalize_node, ctx, step.output, final):
            yield event
        texts.append(final.message)
        summary = step.output if isinstance(step.output, dict) else {}
        halves.append(bool(summary.get("done") or summary.get("archive_offered")) and not summary.get("failed"))
        done.append(bool(summary.get("done")))
        record(state, answered=_put_away(state, action.op, targets.board, summary))
    # A manage action is never a generation (manage_finalize marks it free); ok when each half of it was.
    # Done in part: the turn pays for what it read for it, as for a whole one (``executor``).
    yield ActionResult(ok=bool(halves) and all(halves), noop=True, text="\n\n".join(t for t in texts if t),
                       refused=refused, some_done=any(done))


def settings_op(action: ManageAction, saved: Optional[dict] = None) -> dict:
    """The ``ManageOperation`` of a settings op (``manage_settings._run_one`` reads these fields); ``saved``: the
    files this turn's save_file actions saved (``library_save_file.saved_by_action``), for a voice's ``"$N"``."""
    from app.agents.graph.agent_v2.library_save_file import file_ref

    audio = action.library_file.strip()
    if (n := file_ref(audio)) is not None:
        audio = str((saved or {}).get(str(n)) or (saved or {}).get(n) or "")
    return {"action": action.op, "section": action.section or None, "new_content": action.text,
            "account": action.account.strip(), "voice_on": action.voice_on, "skill": action.skill,
            "skill_name": action.skill_name, "skill_description": action.skill_description,
            "skill_instructions": action.skill_instructions, "skill_change": action.skill_change,
            "skill_cover": action.skill_cover, "skill_on": action.skill_on, "skill_auto": action.skill_auto, "skill_always": action.skill_always,
            "new_slug": action.new_slug, "element": action.element, "element_name": action.element_name, "element_text": action.element_text,
            "element_category": action.element_category,
            "element_photos": action.element_photos, "element_keep_images": action.element_keep_images,
            "element_audio": audio, "element_voice": action.element_voice,
            "element_places": action.element_places, "element_props": action.element_props,
            "element_characters": action.element_characters}


async def run_settings(ctx: Any, action: ManageAction) -> AsyncIterator[Union[Event, ActionResult]]:
    """The user's settings changed through ``manage_apply`` (its settings ops) -> ``manage_finalize``."""
    from app.agents.graph.manage_finalize import manage_finalize_node
    from app.agents.graph.pipeline.manage import manage_apply_node

    ctx.state["_turn_intent"] = "MANAGE"
    step = _Step()
    from app.agents.graph.agent_v2.library_save_file import saved_by_action

    async for event in run_step(manage_apply_node, ctx, {"operations": [settings_op(action, saved_by_action(ctx))]},
                                step):
        yield event
    final = _Step()
    async for event in run_step(manage_finalize_node, ctx, step.output, final):
        yield event
    summary = step.output if isinstance(step.output, dict) else {}
    yield ActionResult(ok=bool(summary.get("done")) and not summary.get("failed"), noop=True, text=final.message)


def _media_mark(state: Any, post_id: str) -> Optional[tuple]:
    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), None)
    return (post.get("media_rev"), post.get("db_post_id")) if isinstance(post, dict) else None


def _replace_index(state: Any, action: ImageAction, post_id: str) -> int:
    """``replace`` (the place among the named part's media) as the place in the post's whole media list, the one
    ``post_media.media_of`` reads (part 1's first); a place past that part's media: past the list (no such image)."""
    from app.agents.graph.pipeline import post_media

    held = post_media.stashed(state).get(post_id) or []
    on_part = post_media.on_part(held, max(1, action.part))
    if not 1 <= action.replace <= len(on_part):
        return len(held) + 1
    return held.index(on_part[action.replace - 1]) + 1


def _photo_id(state: Any, number: int) -> Optional[str]:
    from app.agents.graph.pipeline.photo_notes import live_entries

    return next((str(e["id"]) for e in live_entries(state) if e["n"] == number), None) if number else None


def image_place(state: Any, action: ImageAction, post_ids: list[str]) -> dict:
    """The action's place for the planner's rules (``image_place.IMAGE_PLACE_KEY``)."""
    return {"posts": [] if action.chat_only else list(post_ids), "redo_of": _photo_id(state, action.redo_of),
            "add": action.add, "part": 0 if action.chat_only else max(0, action.part)}


def image_plan(state: Any, action: ImageAction, post_id: str) -> dict:
    from app.agents.graph.agent_v2.named_settings import shape_said
    from app.agents.graph.pipeline.image_planner import ImagePlan

    ids = [str(p.get("id")) for p in state.get("posts") or []]
    position = ids.index(post_id) + 1 if post_id else None
    replace = _replace_index(state, action, post_id) if action.replace and position else 0
    # chat_only is a place the words name: it beats the user's Where pick, and its replace is
    # only the base (``kept_in_chat``). No target and no chat_only: no place named, ``_held`` decides. A new version
    # of an image (``redo_of``, a replace) and several targets: ``pipeline/image_place`` (:func:`image_place`).
    # A shape this message does not say is a skill's, which yields to the picked one (``planned_shape``).
    said = shape_said(state, action)
    on_post = position if not action.chat_only else None
    image = {
        "prompt": action.prompt, "alt": action.alt, "photos": list(action.from_photos),
        "example_photos": list(action.example_photos), "model": action.model or None,
        "target": "post" if on_post else "chat", "target_post": on_post, "aspect": action.aspect if said else None,
        "skill_aspect": None if said else action.aspect,
        "place_named": bool(on_post) or action.chat_only,
        "replace": {"post_position": position, "media_index": replace} if replace else None,
        "add": action.add, "fresh": action.fresh,
    }
    return ImagePlan.model_validate({"images": [image], "asked_count": 1}).model_dump()


async def run_image(ctx: Any, action: ImageAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.agent_v2.named_settings import set_for_image
    from app.agents.graph.pipeline import media_undo, post_media
    from app.agents.graph.pipeline.image_offer_card import undrawn_tier_line
    from app.agents.graph.pipeline.image_place import IMAGE_PLACE_KEY
    from app.agents.graph.pipeline.image_planner import image_offers_node

    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.agents.graph.reply_language import localize_reply
    from app.services.chat_attachments.registry import kind as registry_kind

    state = ctx.state
    if action.from_images:  # the still or picture an earlier action of this call made, as a photo it is made from
        from app.agents.graph.agent_v2.video_adapters import _drawn

        made_photos = [_drawn(state, k) for k in action.from_images]
        if not all(made_photos):
            yield ActionResult(ok=False, noop=True, code="no_start_photo",
                               text=await localize_reply(state, "The frame wasn't taken, so I didn't make the picture "
                                                                      "from it."))
            return
        action = action.model_copy(update={"from_images": [], "from_photos": list(dict.fromkeys(
            [*action.from_photos, *made_photos]))})
    state["_turn_intent"] = "IMAGE"
    post_ids: list[str] = []
    if action.targets:
        targets = await resolve(state, action.targets, made, on_board=True)
        if targets.code or not targets.board:
            yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
            return
        post_ids = list(dict.fromkeys(targets.board))
    post_id = post_ids[0] if post_ids else ""
    set_for_image(state, action)
    if undrawn := undrawn_tier_line(state):  # a resolution they name that the model does not draw
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, undrawn))
        return
    await post_media.load(state)  # image_context's read: the board's media, for a replace
    on_post = post_id if not action.chat_only else ""

    def marks() -> tuple:
        return (len(live_entries(state)), tuple(_media_mark(state, i) for i in post_ids) if on_post else ())

    before = marks()
    seen = {str(e.get("id")) for e in live_entries(state)}
    media_before = await media_undo.snapshot(state)
    final = _Step()
    part = max(1, action.part) if on_post else 1
    state[post_media.MEDIA_PART_KEY] = part  # the thread part it goes on and needs room on
    state[IMAGE_PLACE_KEY] = image_place(state, action, post_ids)
    try:
        async for event in run_step(image_offers_node, ctx, image_plan(state, action, post_id), final):
            yield event
    finally:
        state[post_media.MEDIA_PART_KEY] = None
        state[IMAGE_PLACE_KEY] = None
    if media_before is not None and (media_after := await media_undo.snapshot(state)) is not None:
        media_undo.record(state, media_before, media_after)  # "undo" takes back every post's swap
    # Drawn: on its post the post's media revision moved; in the chat a photo joined it (billed apart, the
    # turn is free).
    after = marks()
    ok = after[1] != before[1] if on_post else after[0] != before[0]
    text = final.message
    if ok and part > 1 and not action.replace:
        post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), None)
        later = post_media.no_later_parts_line(state, post, part)
        text = f"{text}\n{later}".strip() if later else text
    # The photos it drew, read from the chat's list (a video later in the batch starts on one).
    drawn = [int(e["n"]) for e in live_entries(state) if str(e.get("id")) not in seen
             and registry_kind(e) == "photo"]
    yield ActionResult(ok=ok, noop=True, text=text, photos=drawn)


__all__ = ["SCHEDULE_OPS", "SETTINGS_OPS", "UNDO_OFF_BOARD_LINE", "image_plan", "judged", "run_image", "run_manage",
           "run_publish", "run_schedule", "run_settings", "settings_op",
           "run_schedule_plan", "schedule_ops"]
