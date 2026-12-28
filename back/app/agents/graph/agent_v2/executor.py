"""``executor`` — runs the turn's accepted ``apply_actions`` batch.

A FunctionNode after ``agent_chat`` (``rerun_on_resume``: writers run inside it). No batch this
turn: it does nothing, and the turn bills as a conversation turn does (AV2-007) — free when its only
work was a link that could not be read (:func:`failed_link_only`). Else, for action
``i`` in order:

* its switches: ``RUN_SCOPE_KEY = "a<i>"`` (every model child run's id its own), no hidden re-plan,
  no reply rewrite; the per-turn keys today's router resets put back (:func:`start_action`);
* an action that waits on one that failed (:func:`depends_on`: it names its ``$N``, saves, schedules
  or publishes a post an earlier action changes, or threads one whose accounts an earlier action sets, by any
  of the post's names) is skipped with a line, never run — but for the posts a setup op was refused on alone,
  then the rest of it runs (:func:`unheld`);
* its adapter (:data:`ADAPTERS`) through today's nodes, their chips passed on;
* the barrier (:func:`barrier`): what it staged put on the board now, as the runner's merge
  would, so the next action sees it;
* a create that schedules posts the batch still changes, or draws on, is scheduled in a step of its own after
  the last of those changes (``placed_later``);
* its ledger entry ``{ok, noop, text, post_ids, code, line, photos}`` kept in state, flushed with the next chip:
  a resumed run skips the actions already done.

Billing: a batch of format actions alone (``format_turn.is_format``) books one post-assistant reservation
before it runs and settles it after, the turn ``noop`` (3 credits, none when nothing changed); any other mix
bills as a turn. The end: ``_noop`` is true only when every executed action was a no-op; archive offers of several
actions are one offer (AV2-004); the text undo is the runner's
(``post_undo.change_delta`` from the turn's start to its end: one record, each post's earliest
before-state, AV2-003), the setup undo the executor's (:func:`coalesce_setup_undo`, one entry a post). The reply is the
agent's ``message`` (unless its text beside the call was shown, or every action is one code answers itself:
:func:`answered_by_code`; videos all offered on their cards say it) and then each action's own lines, one message; with several actions its last line is the
one "won't go out" line, read once from the board as the batch left it (``blocker_line.batch_line``; each action's
``line`` record: the posts it changed and those its own reply answered for).
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from google.adk.agents.context import Context
from google.adk.events import Event

from app.agents.action_settings import clear_action_settings
from app.agents.generation_facts import note_reply, note_said
from app.agents.graph.agent_v2.account_adapters import run_accounts
from app.agents.graph.agent_v2.account_settings_adapters import run_posting_times
from app.agents.graph.agent_v2.automation_adapters import run_auto_plug, run_repeat
from app.agents.graph.agent_v2.actions import Batch, KeptBatch
from app.agents.graph.agent_v2.adapters import ActionResult, run_create
from app.agents.graph.agent_v2.audio_edit_adapters import run_audio
from app.agents.graph.agent_v2.backdrop_adapters import run_backdrop
from app.agents.graph.agent_v2.calendar_adapters import run_image, run_manage, run_publish, run_schedule
from app.agents.graph.agent_v2.generation_rules import REFUSED_LINE, run_refusal
from app.agents.graph.agent_v2.library_adapters import run_library
from app.agents.graph.agent_v2.library_save_file import file_ref
from app.agents.graph.agent_v2.library_videos import saved_refs
from app.agents.graph.agent_v2.choice_adapters import choice_ref, run_choice
from app.agents.graph.agent_v2.edit_adapters import run_edit, run_thread
from app.agents.graph.agent_v2.feed_adapters import run_feed
from app.agents.graph.agent_v2.set_adapters import run_set
from app.agents.graph.agent_v2.user_settings_adapters import run_label, run_notifications
from app.agents.graph.agent_v2.media_data_adapters import run_data, run_media
from app.agents.graph.agent_v2.post_link_adapters import run_published, run_share
from app.agents.graph.agent_v2 import click_gate, edition_adapters, placed_later, saved_models
from app.agents.graph.agent_v2.video_adapters import run_video
from app.agents.graph.agent_v2.apply_tool import BATCH_KEY, turn_id
from app.agents.graph.agent_v2.nodes import scoped

logger = logging.getLogger(__name__)

#: ``{"turn", "done": {"<i>": {ok, noop, text, post_ids, code, photos}}}`` (``photos``: the chat photos it drew).
LEDGER_KEY = "_v2_ledger"
#: Each kind's adapter (module docstring).
ADAPTERS = {"create": run_create, "edit": run_edit, "thread": run_thread, "schedule": run_schedule,
            "accounts": run_accounts, "publish": run_publish, "manage": run_manage, "image": run_image,
            "media": run_media, "data": run_data, "posting_times": run_posting_times, "repeat": run_repeat,
            "auto_plug": run_auto_plug, "choice": run_choice, "library": run_library, "share": run_share,
            "published": run_published, "feed": run_feed, "label": run_label, "set": run_set,
            "notifications": run_notifications, "video": run_video, "audio": run_audio, "backdrop": run_backdrop,
            **edition_adapters.ADAPTERS}
#: The chip shown as each kind starts (front ``toolInfo.ts``: today's branch chips; the writers' and the
#: image model's own chips follow).
ACTION_CHIPS = {"create": "hand_off_to_writer", "edit": "edit_planner", "thread": "thread_planner",
                "schedule": "schedule_planner", "accounts": "schedule_planner", "publish": "schedule_planner",
                "manage": "manage_planner",
                "image": "image_planner", "media": "edit_planner", "data": "manage_planner",
                "posting_times": "manage_planner", "repeat": "schedule_planner", "auto_plug": "schedule_planner",
                "choice": "schedule_planner", "library": "manage_planner", "share": "manage_planner",
                "published": "edit_planner", "feed": "manage_planner",
                "label": "manage_planner", "set": "manage_planner", "notifications": "manage_planner", "renewal": "manage_planner",
                "support": "manage_planner",
                "video": "manage_planner", "audio": "manage_planner", "backdrop": "manage_planner"}
#: Kinds that change a post's text, parts or picture (``media`` too, but for its save to the library): a later save,
#: schedule or publish of the same post waits on it (today's edit-first and image-first rule: nothing goes out without the change asked with it).
CHANGES_POST = ("edit", "thread", "image", "backdrop")
#: Schedule ops that change a post's setup (its accounts, its network settings): a later send of the post
#: waits on them too ("publish it in this community": never published outside it), as today's refused setup
#: op skips its post's later ops (``schedule_setup_ops``).
SETUP_OPS = ("set_accounts", "set_settings")
#: Kinds whose turn is billed for its message: its price is reserved before the first action runs, so an image
#: drawn in the same batch never takes the credits the message needs.
BILLED_KINDS = ("create", "edit", "thread", "accounts")
#: Kinds that save, schedule or publish a post.
SENDS_POST = ("schedule", "publish", "manage")
SKIPPED_LINE = "I skipped one step: it needed the step before it, which didn't work."
FAILED_LINE = "One step didn't work this time."
#: An action ``apply_actions`` held for an account it could not tell (``apply_tool.held_on_accounts``).
HELD_LINE = ("I didn't do one step: I couldn't tell which of your connected accounts it's for. Name the account by "
             "its @handle and ask me again.")


def fixed_lines() -> set[str]:
    """The adapters' own English lines (a target not found, parts it lacks, an undo off the board): said in the
    reply's language, as the executor's own are."""
    from app.agents.graph.agent_v2.calendar_adapters import UNDO_OFF_BOARD_LINE
    from app.agents.graph.agent_v2.edit_adapters import NOT_FOUND_LINE, PARTS_LINE

    return {NOT_FOUND_LINE, PARTS_LINE, UNDO_OFF_BOARD_LINE}


def answered_by_code(action: Any, state: Any = None) -> bool:
    """An action that runs nothing and whose reply is code's fixed answer: ``delete_forever`` (only the user deletes
    forever, in their Archive: the forever line with its link). The agent's message beside it can only say the same
    again, so a batch of these alone is answered by their line alone — one message (two bubbles, both
    "delete it yourself in the Archive"); read from the typed op, never the message's words."""
    kind, op = getattr(action, "kind", ""), getattr(action, "op", "")
    # And a library delete: only the user deletes library files, in Media settings (its link); a
    # sent post's delete from its network: only the user, from the post's menu (its links); an
    # account's disconnect: only the user, on the Channels page (its link). An AI video: the
    # agent writes its message before code knows whether it starts, waits on its card (a confirm_first model) or is
    # refused, so its own line alone says which (live 12-03: "Generating your video…" over a refusal); cards that all
    # wait to be checked say the message too, once that is known (``_run_batch``: ``offered``).
    # An audio edit and a picture put on a background the same: refused or done, its number is known only then.
    # The Translate button's copies (``state``) too: the agent said one language was not needed above its new copy.
    if state is not None and kind == "edit" and getattr(action, "mode", "") == "translate":
        from app.agents.graph.pipeline.edit_planner_recovery import translate_click

        return translate_click(state)
    return kind in ("video", "audio", "backdrop") or (kind, op) in (("manage", "delete_forever"), ("library", "delete_files"), ("published", "delete"),
                          ("published", "comment"), ("published", "stop"),
                          ("manage", "disconnect"))


def _refs(action: dict) -> list[str]:
    out = [*(action.get("replaces") or []), *(action.get("targets") or [])]
    if action.get("target"):
        out.append(action["target"])
    return [str(r) for r in out]


def identities(ref: str, made: Optional[dict] = None, state: Any = None) -> set[str]:
    """Every name of the post ``ref`` names, as an action's refs and a result's ``refused`` write it: the ref
    itself; a ``$N``'s made posts (``"id:<board id>"``); a board post's calendar draft (``"cal:<draft id>"``) and a
    ``cal:`` post's board copy, read from the board now."""
    from app.agents.graph.agent_v2.refs import board_post
    from app.agents.graph.agent_v2.validate import resolve_board_ref

    text = str(ref or "").strip()
    out = {text}
    if text.startswith("$"):
        out |= {f"id:{pid}" for pid in (made or {}).get(int(text[1:]) if text[1:].isdigit() else -1) or []}
    elif state is not None and text.startswith("cal:"):
        known = board_post(state, text[4:].strip())
        out |= {f"id:{known}"} if known else set()
    elif state is not None:
        board_id, code = resolve_board_ref(state, text)
        out |= {f"id:{board_id}"} if board_id and not code else set()
    if state is not None:
        posts = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, dict)}
        for name in [n for n in out if n.startswith("id:")]:
            draft = (posts.get(name[3:]) or {}).get("saved_draft_id")
            out |= {f"cal:{draft}"} if draft else set()
    return out


def _names(refs: list[str], made: Optional[dict], state: Any) -> set[str]:
    return set().union(*(identities(r, made, state) for r in refs)) if refs else set()


def depends_on(action: dict, earlier: Optional[list[dict]] = None, made: Optional[dict] = None,
               state: Any = None) -> list[int]:
    """The batch numbers (1-based) of earlier actions this one waits on: those it names as ``$N`` (a setting's
    value too); for a save, schedule or publish, the earlier changes of a post it names too (:data:`CHANGES_POST`,
    :data:`SETUP_OPS`); for a thread, the earlier ``set_accounts`` of its post, whose accounts its parts were measured
    on (``validate.check_thread``) — by any of the post's names (:func:`identities`), never the ref's
    text alone."""
    refs = _refs(action)
    out = {int(r[1:]) for r in refs if r.startswith("$") and r[1:].isdigit()}
    # A setting's value "$N": the choice action N makes (``choice_adapters``).
    out |= {n for c in action.get("settings") or [] if isinstance(c, dict) and (n := choice_ref(c.get("value")))}
    # A library file "$N": the file library save_file action N saves (``library_save_file``).
    if (saved := file_ref(action.get("library_file"))) is not None:
        out.add(saved)
    # And an audio "$N" laid on a video or edited: what that action makes.
    audios = [*(action.get("audio") or []), *(p.get("audio") for p in action.get("parts") or [] if isinstance(p, dict))]
    out |= {made_by for a in audios if (made_by := file_ref(a)) is not None}
    if action.get("kind") == "video":  # and a video "$N": the clip save_file action N saves
        out |= saved_refs(action)
    if action.get("kind") == "backdrop":  # the pictures it frames and the background it is drawn on
        out |= {n for n in [*(action.get("from_images") or []), action.get("background_image")]
                if isinstance(n, int) and n > 0}
    if action.get("kind") in SENDS_POST:
        names = _names(refs, made, state)
        for n, other in enumerate(earlier or [], 1):
            changes = other.get("kind") in CHANGES_POST or (
                other.get("kind") == "schedule" and other.get("op") in SETUP_OPS) or (
                other.get("kind") == "media" and other.get("op") != "save_to_library")
            if changes and _names(_refs(other), made, state) & names:
                out.add(n)
    if action.get("kind") == "thread":
        names = _names(refs, made, state)
        out |= {n for n, other in enumerate(earlier or [], 1)
                if other.get("kind") == "schedule" and other.get("op") == "set_accounts"
                and _names(_refs(other), made, state) & names}
    return sorted(out)


def unheld(action: dict, failed: list[dict], made: Optional[dict], state: Any) -> Optional[list[str]]:
    """What of ``action`` may still run after earlier actions it waits on failed: None when none of it may (a
    failed change, a ``$N`` that made nothing); else its refs no failed action holds — a setup op refused on some
    posts (its ``refused``) holds only those, as today's refused setup op skips only its own post's later ops."""
    if any(not entry.get("refused") for entry in failed):
        return None
    held = set().union(*(set(entry["refused"]) for entry in failed))
    refs = [str(r) for r in (action.get("targets") or ([action["target"]] if action.get("target") else []))]
    kept = [r for r in refs if not identities(r, made, state) & held]
    return kept or None


def _skipped_line(failed: list[dict]) -> str:
    """What a skipped step says of the ``failed`` ones it needed: nothing when each was refused for credits, whose
    own line said it (or was itself skipped on that line)."""
    from app.services.turn_credits import CREDIT_LIMIT

    said = all(e.get("code") == CREDIT_LIMIT or (e.get("code") == "dependency_failed" and not e.get("text"))
               for e in failed)
    return "" if said else SKIPPED_LINE


def start_action(state: Any, n: int, search: dict) -> None:
    """Action ``n``'s switches and the per-turn keys today's router resets for one branch."""
    from app.agents.graph.pipeline.authorization import ASKS_TO_REPLACE_ALL_KEY
    from app.agents.graph.pipeline.create_place import PLACE_LATER_KEY, PLAN_ACTIONS_KEY
    from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
    from app.agents.graph.pipeline.regeneration import COMBINE_KEY, REGENERATE_IDS_KEY
    from app.agents.shared.constants import (
        ARCHIVE_OFFER_KEY, NO_REPLAN_KEY, NO_REWRITE_KEY, RUN_SCOPE_KEY, TURN_DRAW_QUEUE_KEY,
    )
    from app.agents.tools.handoff import HANDOFF_BRIEF_KEY, HANDOFF_POST_COUNT_KEY
    from app.agents.graph.pipeline.edit_first import EDIT_AFTER_KEY, EDIT_FIRST_KEY, EDIT_SKIPPED_KEY
    from app.agents.graph.pipeline.edit_plan_resolution import TO_SCHEDULE_KEY
    from app.agents.graph.pipeline.image_first import IMAGE_FIRST_KEY, IMAGE_FIRST_TEXT_KEY
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
    from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY
    from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY

    clear_action_settings(state)  # what its own words set is the adapter's to put
    state[RUN_SCOPE_KEY] = f"a{n}"
    state[NO_REPLAN_KEY] = True
    state[NO_REWRITE_KEY] = True
    state["_noop"] = False
    state["_turn_archived_count"] = 0
    state["_turn_archive_offered"] = 0
    state[REGENERATE_IDS_KEY] = []
    state[COMBINE_KEY] = False
    state[ASKS_TO_REPLACE_ALL_KEY] = False
    state[HANDOFF_BRIEF_KEY] = None
    state[HANDOFF_POST_COUNT_KEY] = 0
    state["_turn_destination_platform"] = None
    state[TURN_DESTINATION_ACCOUNT_KEY] = None
    state[PLAN_ACTIONS_KEY] = None
    state[PLACE_LATER_KEY] = None
    state[TURN_DRAW_QUEUE_KEY] = None
    state[PENDING_CREATED_KEY] = None
    # Each action's archive offer is read after it and all are one offer at the end (AV2-004).
    state[ARCHIVE_OFFER_KEY] = None
    # Today's edit-first and image-first hand-ons are the batch's order here: never set.
    for key in (EDIT_FIRST_KEY, EDIT_AFTER_KEY, EDIT_SKIPPED_KEY, EDIT_DONE_KEY, TO_SCHEDULE_KEY, IMAGE_FIRST_KEY,
                IMAGE_FIRST_TEXT_KEY):
        state[key] = None
    # The setup undo record is the executor's across actions (:func:`coalesce_setup_undo`).
    state[TURN_SETUP_UNDO_KEY] = []
    # The agent's own search this turn is every action's to reuse; one action's is not the next's.
    state["_web_search_result"] = search.get("result") or ""
    state["_web_search_sources"] = list(search.get("sources") or [])


def end_switches(state: Any) -> None:
    from app.agents.graph.pipeline.create_place import PLACE_LATER_KEY
    from app.agents.shared.constants import NO_REPLAN_KEY, NO_REWRITE_KEY, RUN_SCOPE_KEY

    clear_action_settings(state)
    state[PLACE_LATER_KEY] = None
    state[RUN_SCOPE_KEY] = None
    state[NO_REPLAN_KEY] = None
    state[NO_REWRITE_KEY] = None


def _keys(state: Any, prefix: str) -> list[str]:
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    return sorted(k for k in snapshot if str(k).startswith(prefix) and snapshot[k] is not None)


def barrier(state: Any) -> None:
    """What the action staged put on the board now: its new posts in their slots and the
    selection moved to the new post when the selected one went and one replaced it (``agent_runner``'s merge, which then
    finds nothing left), and its staged edits with their history (``edit_first.apply_staged_edits``)."""
    from app.agents.graph.pipeline.edit_first import apply_staged_edits
    from app.agents.tools.post_order import place_pending_posts

    keys = _keys(state, "_pending_post:")
    if keys:
        pending = [state.get(k) for k in keys]
        state["posts"] = place_pending_posts(list(state.get("posts") or []), pending)
        if state.get("_selection_replace_pending"):
            from app.agents.shared.selection import set_selection

            if len(pending) == 1:  # only a single replacement takes the selected post's place
                set_selection(state, [pending[0].get("id")])
            state["_selection_replace_pending"] = False
        for key in keys:
            state[key] = None
        state["_pending_post_count"] = 0
        logger.info("[GRAPH:v2] barrier: %d new post(s) on the board", len(keys))
    apply_staged_edits(state)


def _tools_called(ctx: Any) -> bool:
    """The agent called a read tool this turn (posts, a post's setup, a photo, the web, analytics); a refused
    ``apply_actions`` is no work, nor is ``read_link`` (:func:`failed_link_only` asks whether it read)."""
    from app.agents.graph.agent_v2.apply_tool import TOOL_NAME

    skipped = (TOOL_NAME, "read_link")
    session = getattr(ctx, "session", None)
    invocation = getattr(ctx, "invocation_id", None)
    for event in getattr(session, "events", None) or []:
        if invocation and getattr(event, "invocation_id", None) != invocation:
            continue
        calls = event.get_function_calls() if hasattr(event, "get_function_calls") else []
        if any(getattr(c, "name", "") not in skipped for c in calls or []):
            return True
    return False


def failed_link_only(state: Any, ctx: Any = None) -> bool:
    """A turn with no batch whose link could not be read (``LINK_READ_FAILED_KEY``, set this turn by ``read_link``)
    and whose agent did nothing else — no page read, no other read tool ran (:func:`_tools_called`): it only
    said so — free, as today's failed link read is (``finalize`` marks it), never a billed conversation turn (qa
    C1 round 1). An unreadable link beside a question the agent read data for is billed."""
    from app.agents.graph.agent_v2.tools import link_read_this_turn
    from app.agents.graph.pipeline.link_prefetch import LINK_READ_FAILED_KEY

    failed = state.get(LINK_READ_FAILED_KEY)
    if not (isinstance(failed, dict) and failed.get("url")):
        return False
    return ctx is None or not (_tools_called(ctx) or link_read_this_turn(ctx))


def _cancel_key(entry: Any) -> tuple:
    return (str(entry.get("connection_id")), entry.get("scheduled_at"), entry.get("mode") or "auto") \
        if isinstance(entry, dict) else (str(entry),)


def coalesce_setup_undo(kept: list, fresh: list) -> list:
    """The turn's setup undo record over its actions (AV2-003, ``setup_undo``'s invariant): one entry per board
    post, its before-state the earliest action's, the deliveries every action cancelled merged, each once
    (the same rows folded twice change nothing: a rescue folds the ledger with the current action's rows)."""
    rows = [dict(r) for r in kept or [] if isinstance(r, dict)]
    for entry in fresh or []:
        if not isinstance(entry, dict):
            continue
        same = next((r for r in rows if str(r.get("post_id")) == str(entry.get("post_id"))), None)
        if same is None:
            rows.append(dict(entry))
            continue
        merged = list(same.get("cancelled") or [])
        seen = {_cancel_key(c) for c in merged}
        merged += [c for c in entry.get("cancelled") or [] if _cancel_key(c) not in seen]
        same["cancelled"] = merged
        if not entry.get("chat"):  # a change of the post alone: its own receipt card
            same.pop("chat", None)
    return rows


def stopped_setup(state: Any) -> list:
    """The setup undo record of a chat v2 turn a Stop or failure cut off: the ledger's actions done, folded with
    the running action's own rows (``TURN_SETUP_UNDO_KEY``) — [] when the ledger is not this turn's. The rescue
    records it as the turn's undo, so settings and accounts already changed, and deliveries already cancelled,
    can be taken back."""
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY

    kept = state.get(LEDGER_KEY)
    if not (isinstance(kept, dict) and kept.get("turn") and kept.get("turn") == turn_id(state, None)):
        return []
    return coalesce_setup_undo(kept.get("setup") or [], state.get(TURN_SETUP_UNDO_KEY) or [])


def _ledger(state: Any, turn: str) -> dict:
    kept = state.get(LEDGER_KEY)
    return dict(kept.get("done") or {}) if isinstance(kept, dict) and kept.get("turn") == turn else {}


def _offer_posts(state: Any) -> tuple[list[dict], Optional[str]]:
    from app.agents.shared.constants import ARCHIVE_OFFER_KEY

    offer = state.get(ARCHIVE_OFFER_KEY)
    if not isinstance(offer, dict):
        return [], None
    return [p for p in offer.get("posts") or [] if isinstance(p, dict)], offer.get("kind")


#: Said to a create writer after the user's message when the batch has several actions: the
#: message asks for more than its brief (live 11-28: each writer of "a tea post for Threads and a
#: coffee post for Bluesky" noted that only one post is written per request).
ONE_OF_MANY = ("This message asks for several changes; each runs on its own. This request is only the "
               "one the brief below asks for: do just that, and say nothing of the others.")


class ActionContext:
    """The executor's context for one action of several: the same context, except the message a
    create writer reads ahead of its brief (``writers.run_writer_attempt`` reads ``user_content``)
    ends with :data:`ONE_OF_MANY`. Everything else is the executor's own context."""

    def __init__(self, ctx: Context, user_content: Any) -> None:
        self._ctx = ctx
        self.user_content = user_content

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ctx, name)


def action_context(ctx: Context, total: int) -> Any:
    """``ctx`` itself for a one-action batch (the writer reads the message as today), else an
    :class:`ActionContext`."""
    from google.genai import types

    turn = getattr(ctx, "user_content", None)
    if total < 2 or turn is None or not turn.parts:
        return ctx
    return ActionContext(ctx, types.Content(role="user", parts=[*turn.parts, types.Part(text=ONE_OF_MANY)]))


async def _run_one(ctx: Context, kind: str, action: Any, made: dict):
    adapter = ADAPTERS.get(kind)
    if adapter is None:  # the tool refuses an unsupported kind; a stale batch is said, not run
        yield ActionResult(ok=False, noop=True, text=FAILED_LINE, code="unsupported")
        return
    if await run_refusal(ctx.state, action):  # a generate_post request's acts, read again as each runs
        yield ActionResult(ok=False, noop=True, text=REFUSED_LINE, code="not_allowed")
        return
    async for item in adapter(ctx, action, made):
        yield item


#: The most a request kept across turns that ran nothing holds: its newest words.
KEPT_REQUEST_CHARS = 4000


def keep_request_for_next_turn(state: Any) -> None:
    """A turn that ran no action (the agent answered or asked in its own words) keeps its request quotable for
    the next turn alone, with the request it carried: "create 3 posts" → "which account?" → "go" still quotes
    "3" (the agent asked "how many posts?" again). A turn that ran a batch keeps nothing, so an
    earlier turn's count never carries into a new request."""
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY, PENDING_REQUEST_KEY

    message = state.get("_turn_message") or ""
    asked = state.get(ASKED_REQUEST_KEY) or ""
    kept = f"{asked}\n{message}" if asked else message
    state[PENDING_REQUEST_KEY] = kept[-KEPT_REQUEST_CHARS:]


async def executor_node(ctx: Context, node_input: Any):
    """Run this turn's batch (module docstring); nothing when the agent made none."""
    from app.agents.graph import format_turn
    from app.agents.graph.pipeline.usage_state import mark_noop
    from app.agents.graph.reply_language import localize_reply
    from app.services import turn_credits

    state = ctx.state
    turn = turn_id(state, getattr(ctx, "invocation_id", None))
    kept = state.get(BATCH_KEY)
    if not (isinstance(kept, dict) and kept.get("turn") == turn and kept.get("actions")):
        if failed_link_only(state, ctx):
            mark_noop(state)
        keep_request_for_next_turn(state)
        yield Event(output=None)
        return
    from app.services.llm import local_ai
    local_ai.rebind(state)
    raw = list(kept["actions"])
    actions = KeptBatch.model_validate({"actions": raw}).actions
    done = _ledger(state, turn)
    # A batch of formats alone costs the post assistant's price: one reservation, the turn noop (format_turn);
    # with a page or a video read for it, it is a turn as any other.
    only_format = all(format_turn.is_format(a) for a in actions) and not turn_credits.noted_reads(state)
    if not only_format and any(a.kind in BILLED_KINDS for a in actions):
        hold = await turn_credits.reserve({}, chat=True)
        if isinstance(hold, turn_credits.Shortfall):
            mark_noop(state)
            yield Event(message=note_reply(state, await localize_reply(state, turn_credits.refusal_line(hold))))
            yield Event(output=None)
            return
    refused = await format_turn.open_bill(state, turn) if only_format else None
    if refused:
        mark_noop(state)
        yield Event(message=note_reply(state, await localize_reply(state, refused)))
        yield Event(output=None)
        return
    state[format_turn.BATCH_KEY] = True
    try:
        async for event in _run_batch(ctx, state, turn, kept, actions, raw, done):
            yield event
    except BaseException:
        format_turn.close_bill_now(state)  # a Stop: the credit released, sync (an awaited hop may never run)
        raise
    finally:
        state[format_turn.BATCH_KEY] = None
    if only_format:
        await format_turn.close_bill(state)
        state["_noop"] = True
    yield Event(output=None)


#: An action held for the user's click (``click_gate``).
CLICK_CODE = "needs_click"


def _pinned_whole(ctx: Any, action: dict, made: dict) -> dict:
    """A held action with every ``$N`` as what action N made this turn — its posts, the choice a setting's value
    names (``choice_adapters.with_made_choices``), the file a voice's sample names (``library_save_file``): the
    click's turn has no batch to read them from, so it runs on real ids."""
    from app.agents.graph.agent_v2.choice_adapters import with_made_choices
    from app.agents.graph.agent_v2.library_save_file import saved_by_action

    out = click_gate.pinned(action, made)
    if out.get("kind") == "schedule" and out.get("op") == "set_settings":
        typed = Batch.model_validate({"actions": [out]}).actions[0]
        out["settings"] = [c.model_dump(exclude_defaults=True) for c in with_made_choices(ctx, typed).settings]
    if (saved := file_ref(out.get("library_file"))) is not None:
        files = saved_by_action(ctx)
        out["library_file"] = str(files.get(str(saved)) or files.get(saved) or "")
    return out


def waiting_for_click(ctx: Any, raw: list[dict], done: dict, confirm: set[int], placing: set[int]) -> list[dict]:
    """The actions the turn held for a click, in batch order, their ``$N`` refs pinned to what was made
    (:func:`_pinned_whole`): each held whole (one a failed step it needed skipped is not), and the schedule ops of
    each create whose placing was held, on the posts it made."""
    made = {int(k): list(v.get("post_ids") or []) for k, v in done.items()}
    out: list[dict] = []
    for n in sorted(confirm | placing):
        entry = done.get(str(n)) or {}
        if n in confirm and entry.get("code") == CLICK_CODE:
            out.append(_pinned_whole(ctx, raw[n - 1], made))
        elif n in placing and entry.get("ok"):
            out += click_gate.placing_actions(raw[n - 1], list(entry.get("post_ids") or []))
    return out


def _stills_on_cards(raw: list[dict], done: dict) -> set[int]:
    """The numbers of the batch's ``frame_at`` actions whose still went into a video offered on its card, unless it
    was kept in Media too (that is said)."""
    used: set[int] = set()
    for n, action in reversed(list(enumerate(raw, 1))):  # a picture drawn from the still for that video stands between
        if (done.get(str(n)) or {}).get("offered"):
            used |= {*(action.get("reference_images") or []), action.get("start_image"), action.get("end_image")}
        elif n in used and (done.get(str(n)) or {}).get("ok"):
            used |= set(action.get("from_images") or [])
    return {n for n, action in enumerate(raw, 1) if n in used and action.get("kind") == "video"
            and action.get("frame_at") is not None and not action.get("keep_frame") and (done.get(str(n)) or {}).get("ok")}


async def _run_batch(ctx: Context, state: Any, turn: str, kept: dict, actions: list, raw: list, done: dict):
    """The batch's actions in order and its one reply (module docstring); ``executor_node`` bills it."""
    from app.agents.graph.pipeline.archive_offer import make_offer
    from app.agents.graph.pipeline.blocker_line import RECORD_KEY, batch_line, start_record, take_record
    from app.agents.graph.pipeline.create_place import PLACE_LATER_KEY
    from app.agents.graph.pipeline.last_created import PENDING_CREATED_KEY
    from app.agents.graph.progress import progress_event
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
    from app.agents.graph.reply_language import localize_reply
    from app.services import turn_credits

    setup = list((state.get(LEDGER_KEY) or {}).get("setup") or []) if done else []
    search = {"result": state.get("_web_search_result"), "sources": state.get("_web_search_sources")}
    if kept.get("message") and not done and not all(answered_by_code(a, state) for a in actions):
        # A generation's answer carries it too (its offers: a carousel, a Pin, a video), shown beside or not.
        note_said(state, str(kept["message"]))
        if not kept.get("said_beside"):
            yield Event(message=str(kept["message"]))
    offers: list[dict] = []
    offer_kind: Optional[str] = None
    picks: list[tuple[str, str]] = []  # the models their words named, theirs from now on (``saved_models``)
    created: list[str] = []
    held = {int(n) for n in kept.get("held") or []}
    # What waits for the user's click (click_gate): held whole, or a create's own placing held after it runs.
    confirm = {int(n) for n in kept.get("confirm") or []}
    placing = {int(n) for n in kept.get("confirm_place") or []}
    total = len(actions)
    # A create's scheduling that waits for the batch's changes to its posts: a step of its own, numbered past the batch.
    waits = placed_later.plan(state, actions, raw, held | confirm | placing)
    later = {total + k: n for k, n in enumerate(waits, 1)}
    raw = [*raw, *(placed_later.step([f"${n}"]) for n in later.values())]
    actions = [*actions, *KeptBatch.model_validate({"actions": raw[total:]}).actions] if later else actions
    order = [s for n in range(1, total + 1) for s in (n, *(k for k, made_by in later.items() if waits[made_by] == n))]
    for n in order:
        action = actions[n - 1]
        if str(n) in done:
            logger.info("[GRAPH:v2] executor: action %d already done this turn, skipped", n)
            continue
        made = {int(k): list(v.get("post_ids") or []) for k, v in done.items()}
        if n in later:
            if not (posts := made.get(later[n])):
                continue  # nothing was written, as the create's own line says
            raw[n - 1] = placed_later.step(placed_later.new_posts(state, posts))
            action = action.model_copy(update={"targets": raw[n - 1]["targets"]})
        failed = [done.get(str(d)) or {} for d in depends_on(raw[n - 1], raw[:n - 1], made, state)
                  if not (done.get(str(d)) or {}).get("ok")]
        kept_refs = unheld(raw[n - 1], failed, made, state) if failed else None
        partial, record = False, None
        if failed and kept_refs is not None and len(kept_refs) < len(_refs(raw[n - 1])):
            # The posts a refused setup op holds are left out; the rest of the action runs.
            key = "targets" if getattr(action, "targets", None) else "target"
            action = action.model_copy(update={key: kept_refs if key == "targets" else kept_refs[0]})
            partial = True
        if n in held:
            result = ActionResult(ok=False, noop=True, text=HELD_LINE, code="held_account")
        elif failed and kept_refs is None:
            result = ActionResult(ok=False, noop=True, text=_skipped_line(failed), code="dependency_failed")
        elif n in confirm and click_gate.names_several(raw[n - 1], made):
            result = ActionResult(ok=False, noop=True, text=click_gate.SEVERAL_LINE, code="many_posts")
        elif n in confirm and (offered := click_gate.on_its_account(state, raw[n - 1])) is None:
            result = ActionResult(ok=False, noop=True, text=HELD_LINE, code="held_account")
        elif n in confirm:
            raw[n - 1] = offered
            state[BATCH_KEY] = {**kept, "actions": raw[:total]}  # a resumed run offers it for the same account
            result = ActionResult(ok=False, noop=True, text=click_gate.CLICK_LINE, code=CLICK_CODE)
        else:
            if n in placing:  # its posts stay on the board; the card's Approve schedules them
                action = action.model_copy(update={"place": None})
            start_action(state, n, search)
            state[PLACE_LATER_KEY] = n in waits or placed_later.sent_later(state, n, action, raw[:total])
            if len(actions) > 1:  # its "won't go out" posts are recorded; the one line ends the reply
                start_record(state)
            yield scoped(progress_event(ACTION_CHIPS.get(action.kind, "chat_agent")))
            result = None
            try:
                running = placed_later.run(ctx, raw[later[n] - 1], raw[n - 1]["targets"], action.targets) \
                    if n in later else _run_one(action_context(ctx, total), action.kind, action, made)
                async for item in running:
                    if isinstance(item, ActionResult):
                        result = item
                    else:
                        yield scoped(item)
            except Exception:
                logger.exception("[GRAPH:v2] executor: action %d (%s) failed", n, action.kind)
                result = ActionResult(ok=False, noop=True, text=FAILED_LINE, code="failed")
            result = result or ActionResult(ok=False, noop=True, text=FAILED_LINE, code="no_result")
            result.some_done = result.some_done or result.ok  # what it did, before a refused setup op's posts
            if partial:
                result.ok = False
                result.text = "\n\n".join(t for t in (result.text, await localize_reply(state, _skipped_line(failed)))
                                          if t)
                left = [r for r in _refs(raw[n - 1]) if r not in (kept_refs or [])]
                result.refused = list(dict.fromkeys([*result.refused, *left]))
            if result.ok:
                picks += saved_models.named(state, action)
            barrier(state)
            posts, kind = _offer_posts(state)
            offers += [p for p in posts if p not in offers]
            offer_kind = kind or offer_kind
            setup = coalesce_setup_undo(setup, state.get(TURN_SETUP_UNDO_KEY) or [])
            record = take_record(state)
            if n in placing and result.ok and result.post_ids:
                result.text = "\n\n".join(t for t in (result.text, await localize_reply(state, click_gate.CLICK_LINE))
                                          if t)
        created += result.post_ids
        done[str(n)] = {"ok": result.ok, "noop": result.noop, "text": result.text,
                        "post_ids": result.post_ids, "code": result.code, "refused": result.refused,
                        "line": record, "some_done": result.some_done, "photos": result.photos, "kind": action.kind,
                        "offered": result.offered}
        state[LEDGER_KEY] = {"turn": turn, "done": done, "setup": setup}
        logger.info("[GRAPH:v2] executor: action %d %s ok=%s noop=%s posts=%d code=%s", n, action.kind,
                    result.ok, result.noop, len(result.post_ids), result.code or "-")
    end_switches(state)
    state[RECORD_KEY] = None
    entries = [done[k] for k in sorted(done, key=int)]
    # A free action (a draft saved) that was done with what the turn read for it: the turn pays for the reads,
    # one done in part too (one of two posts saved).
    state["_noop"] = all(e["noop"] for e in entries) and not (
        any(e["ok"] or e.get("some_done") for e in entries) and turn_credits.noted_reads(state))
    state[TURN_SETUP_UNDO_KEY] = setup  # the runner's undo and receipt read the whole turn's
    click_gate.hold(state, waiting_for_click(ctx, raw, done, confirm, placing))  # its card, before the reply
    if offers:
        make_offer(state, offers, offer_kind or "create")
    if created:
        fact = state.get(PENDING_CREATED_KEY) or {}
        state[PENDING_CREATED_KEY] = {**fact, "post_ids": list(dict.fromkeys(created)),
                                      "count": max(1, len(created)), "options": False}
    lines = []
    # A still taken for a video of this batch is seen on that video's card: no line of its own (
    # 12-27: a line a still over the card, some untranslated).
    taken = _stills_on_cards(raw, done)
    entries = [done[k] for k in sorted(done, key=int) if int(k) not in taken]
    if kept.get("message") and not kept.get("said_beside") and entries and all(e.get("offered") for e in entries):
        # Held back until every card was known to wait (:func:`answered_by_code`): the plan and what its parts cost
        # together are in it alone (part 1's 83 credits read as the whole video's price).
        lines.append(str(kept["message"]).strip())
    for entry in entries:
        text = str(entry.get("text") or "").strip()
        if entry.get("code") in ("dependency_failed", "failed", "no_result", "unsupported",
                                 "held_account", "not_allowed", "many_posts", CLICK_CODE) \
                or text in fixed_lines():
            text = await localize_reply(state, text)
        if text and text not in lines:
            lines.append(text)
    if blockers := await batch_line(state, [e.get("line") for e in entries]):
        lines.append(await localize_reply(state, blockers))
    if chosen := await saved_models.keep(state, picks):
        lines.append(chosen)
    if lines:
        yield Event(message=note_reply(state, "\n\n".join(lines)))


__all__ = ["ADAPTERS", "LEDGER_KEY", "answered_by_code", "barrier", "coalesce_setup_undo", "depends_on", "executor_node",
           "failed_link_only", "identities", "start_action", "stopped_setup", "unheld"]
