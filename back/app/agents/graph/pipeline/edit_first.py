"""A text change asked together with a save or a schedule: made first, then the post saved.

"Make post 2 shorter and schedule it for Fri 9" and "fix the typo and save to drafts" are
SCHEDULE and MANAGE (the calendar and a save outrank an edit in the router's priority
rules), and the edit was dropped without a word. The router says the command also asks
for a text change in its own fields (``edit_requested`` with the ask's words in
``edit_quote``): :func:`start` keeps the branch to run after, the turn goes
through the EDIT (or THREAD_EDIT) branch, and its finalize (:func:`hand_on`) puts the
staged edits on the board — as ``agent_runner``'s merge does after the run — and hands
the turn on, so the saved or scheduled post carries the new text. The edit's reply leads
that branch's (``image_first.keep_text`` / ``with_image_text``, the same slot an image
made first uses), and the edit bills as any edit (``usage_state.mark_noop``).

A second request the save or schedule does not do — "remove post 2 and write one about
coffee" — is not chained: the router copies its words (``create_quote``) and the reply
says it was not done (:func:`not_done_line`).

A text change asked with a NEW post — "make post 1 shorter and write one about composting"
— is CREATE, and the create planner wrote the change as one more new post (often off the
asked topic) while post 1 stayed as it was. The router names both halves in
its fields (``edit_requested`` with ``edit_quote``, and ``create_quote``; or an EDIT with
``create_quote``): the edit runs first, as above, then the turn goes on to CREATE, whose
planner is told the change is done and writes only the new post (:func:`create_planner_line`);
the edit's reply leads the create's (:func:`create_reply`). An edit that fails still hands
on — the new post is written and the reply says what became of the change.

The other way round: "edit my Friday post" names a CALENDAR post the board lacks, which the
edit branch cannot see. The router says so (``edits_calendar_post``): the SCHEDULE branch
runs first, its open op brings the post onto the board, and
:func:`after_open` hands the turn to EDIT with that post selected for this turn only; the
edit's reply follows the schedule's (:func:`edit_reply`), the selection is put back.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from app.agents.graph.reply_language import quoted
from app.agents.shared.selection import set_selection, stored_ids

logger = logging.getLogger(__name__)

#: The branch ("MANAGE" / "SCHEDULE" / "CREATE") the edit branch hands the turn on to, this turn only.
EDIT_FIRST_KEY = "_turn_edit_first"
#: The router's quote-validated remaining management instruction, used only after this turn's edit completed.
MANAGE_REQUEST_KEY = "_turn_edit_manage_request"
#: The words of a request this turn's branch does not do, this turn only.
NOT_DONE_KEY = "_turn_not_done_quote"
#: The branches an edit may come first in.
THEN_BRANCHES = ("MANAGE", "SCHEDULE", "CREATE")
#: The edit branches: an EDIT or THREAD_EDIT that also asks for a new post goes on to CREATE.
EDIT_BRANCHES = ("EDIT", "THREAD_EDIT")
#: The words of this turn's text change and of its new-post ask, when the edit runs before
#: CREATE: ``{"edit": str, "create": str}``, this turn only.
MIXED_QUOTES_KEY = "_turn_edit_then_create"
#: This turn edits a calendar post once the SCHEDULE branch opened it: the selection to put back
#: after (``{"selected": <id or None>}``), or None.
EDIT_AFTER_KEY = "_turn_edit_after_open"
#: Why a text change the router read in a save or schedule was not made ("no_post" / "unproven"),
#: this turn only: the reply says so in one line (:func:`skipped_line`), never a post saved
#: unedited without a word.
EDIT_SKIPPED_KEY = "_turn_edit_skipped"
#: The requests a text change was made first for — this turn's message and the asked one it
#: answered — read by the next turn alone (:data:`EDITED_LAST_KEY`): a next turn answering the
#: question this turn ended on ("which account?") never makes that change again. A turn in that
#: chain of questions carries it on (:func:`start`); a later turn sending the same words is a
#: new request.
EDITED_FOR_KEY = "_edit_first_done_for"
#: :data:`EDITED_FOR_KEY` as the last turn left it, this turn only (:func:`start_turn`).
EDITED_LAST_KEY = "_turn_edit_first_done_last"
#: This turn's text change when its words are the request the last turn asked about, not this
#: turn's message ("edit my Friday draft: shorten it" → "which one?" → "the 12:00 one"): the edit
#: planner is told the change (:func:`edit_planner_line`), this turn only.
ASKED_EDIT_KEY = "_turn_asked_edit_quote"
#: The board numbers of the posts an open for this turn's text change put on the board when it opened
#: several: no change is made, the reply asks which one (:func:`skipped_line`), this turn only.
OPENED_SEVERAL_KEY = "_turn_edit_opened_several"


def start_turn(state: Any) -> None:
    """Clear this turn's marks (``routing.domain_entry_node``)."""
    from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY

    state[EDIT_FIRST_KEY] = None
    state[MANAGE_REQUEST_KEY] = None
    state[NOT_DONE_KEY] = None
    state[EDIT_AFTER_KEY] = None
    from app.agents.graph.pipeline.edit_post_ids import DROPPED_KEY
    from app.agents.graph.pipeline.image_first import IMAGE_SKIPPED_KEY

    state[DROPPED_KEY] = None
    state["_turn_edit_to_schedule"] = None  # edit_plan_resolution.TO_SCHEDULE_KEY
    state[MIXED_QUOTES_KEY] = None
    state[EDIT_DONE_KEY] = False
    state[EDIT_SKIPPED_KEY] = None
    state[IMAGE_SKIPPED_KEY] = None
    state[ASKED_EDIT_KEY] = None
    state[OPENED_SEVERAL_KEY] = None
    state[EDITED_LAST_KEY] = state.get(EDITED_FOR_KEY) or []
    state[EDITED_FOR_KEY] = None


def _quote(state: Any, node_input: Any, field: str, asked_ok: bool = False) -> str:
    """The router's ``field`` quote when its words are this turn's (``asked_ok``: or the request
    the last turn asked about), else ""."""
    from app.agents.graph.route_decision import _as_dict
    from app.agents.shared.turn_quotes import words_in_order_this_turn

    quote = _as_dict(node_input).get(field)
    return quote.strip() if isinstance(quote, str) and words_in_order_this_turn(
        state, quote, asked_ok=asked_ok) else ""


def _made_last_turn(state: Any, asked: Any) -> bool:
    """Whether the last turn made the change of ``asked`` (the request it asked about): ``asked`` is
    a request it edited for — or one carried on with an answer after it (a chain of questions)."""
    asked = str(asked or "")
    return bool(asked) and any(
        text and (asked == text or asked.startswith(f"{text}\n")) for text in state.get(EDITED_LAST_KEY) or [])


def _made_for(state: Any, node_input: Any) -> list[str]:
    """The requests the last turn made its text change for (:data:`EDITED_LAST_KEY`) whose words the router's
    ``edit_quote`` is — a provenance check, as :func:`_quote`: a time answer after "make post 1
    shorter and schedule it for <a past day>" quotes the change that turn made, whatever it kept as asked (:
    nothing kept, the change was called "not made"). [] when none."""
    from app.agents.graph.route_decision import _as_dict
    from app.agents.shared.turn_quotes import within_quote

    quote = _as_dict(node_input).get("edit_quote")
    if not isinstance(quote, str) or not quote.strip():
        return []
    return [text for text in state.get(EDITED_LAST_KEY) or [] if text and within_quote(quote, text)]


def _carry_asked(state: Any, change: str) -> None:
    """This turn makes the change ``change`` of the request the last turn asked about: the edit
    planner is told it, and a question this turn ends on keeps that request."""
    from app.agents.shared.turn_quotes import CARRIES_ASKED_KEY

    state[ASKED_EDIT_KEY] = change
    state[CARRIES_ASKED_KEY] = True


def _start_plain_edit(state: Any, node_input: Any) -> None:
    """A board edit picked by an answer to "which one?" ("add a question at the end of post 7" →
    "post 1"): the router carries the change from the asked request (``edit_quote``); code checks
    it is that request's words. Never for a create."""
    from app.agents.graph.route_decision import parse_route_flag
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

    if not state.get(ASKED_REQUEST_KEY) or not parse_route_flag(node_input, "edit_requested"):
        return
    if _quote(state, node_input, "edit_quote"):
        return  # this turn's own words: the planner reads them
    change = _quote(state, node_input, "edit_quote", asked_ok=True)
    if change:
        _carry_asked(state, change)


def _edit_route(state: Any, node_input: Any, intent: str) -> str:
    """A structural change can add the first follow-up under a single root post. A content-only
    THREAD_EDIT still needs an existing thread; the router's typed flag decides, never message words."""
    from app.agents.graph.route_decision import parse_route_flag

    thread = parse_route_flag(node_input, "thread_structure") or (intent == "THREAD_EDIT" and any(
        len(p.get("parts") or []) > 1 for p in state.get("posts") or []))
    return "THREAD_EDIT" if thread else "EDIT"


def edit_and_create(state: Any, intent: str, node_input: Any) -> Optional[dict]:
    """``{"edit": …, "create": …}`` when this command changes a post on the board AND asks for a
    new post, else None: a post on the board, no button turn, and both halves named
    in this turn's words — a CREATE's ``edit_requested`` with its ``edit_quote`` and a
    ``create_quote``, or an EDIT's (THREAD_EDIT's) ``create_quote``. ``route_mapper`` asks it
    before the regenerate ids: the edited post is changed in place, never regenerated."""
    from app.agents.graph.route_decision import parse_route_flag
    from app.agents.shared.constants import TURN_INTENT_KEY

    if intent != "CREATE" and intent not in EDIT_BRANCHES:
        return None
    if not state.get("posts") or state.get(TURN_INTENT_KEY):
        return None
    create = _quote(state, node_input, "create_quote")
    if not create:
        return None
    edit = _quote(state, node_input, "edit_quote")
    if intent == "CREATE" and not (parse_route_flag(node_input, "edit_requested") and edit):
        return None
    if edit and edit.casefold() == create.casefold():
        return None  # one ask read twice: the router's intent stands
    return {"edit": edit, "create": create}


def _start_create(state: Any, intent: str, node_input: Any) -> Optional[str]:
    """The edit branch this turn runs before CREATE, or None (:func:`edit_and_create`;
    a turn regenerating or combining posts stays that)."""
    from app.agents.graph.pipeline.regeneration import REGENERATE_IDS_KEY

    quotes = None if state.get(REGENERATE_IDS_KEY) else edit_and_create(state, intent, node_input)
    if not quotes:
        return None
    state[EDIT_FIRST_KEY] = "CREATE"
    state[MIXED_QUOTES_KEY] = quotes
    route = _edit_route(state, node_input, intent)
    logger.info("[GRAPH] edit then create: %s first, then CREATE", route)
    return route


def start(state: Any, intent: str, node_input: Any) -> Optional[str]:
    """The edit branch ("EDIT" / "THREAD_EDIT") this turn runs before ``intent``'s save,
    schedule or new post, or None: the router's ``edit_requested`` with an ``edit_quote`` of
    this turn's words (a field set by mistake never rewrites a post), and a post on the board.
    Also keeps a ``create_quote`` a save or schedule will not do. An edit that also asks for
    a new post goes on to CREATE (:func:`_start_create`)."""
    from app.agents.graph.route_decision import parse_route_flag

    from app.agents.graph.route_decision import _as_dict
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

    state[EDIT_FIRST_KEY] = None
    state[MANAGE_REQUEST_KEY] = None
    state[NOT_DONE_KEY] = None
    state[EDIT_AFTER_KEY] = None
    state[MIXED_QUOTES_KEY] = None
    state[EDIT_SKIPPED_KEY] = None
    state[ASKED_EDIT_KEY] = None
    if intent == "CREATE" or intent in EDIT_BRANCHES:
        route = _start_create(state, intent, node_input)
        if route is None and intent in EDIT_BRANCHES:
            _start_plain_edit(state, node_input)
        return route
    if intent not in THEN_BRANCHES:
        return None
    state[NOT_DONE_KEY] = _quote(state, node_input, "create_quote") or None
    # The request the last turn asked about ("which account?", "which one?") may name the change,
    # unless that turn already made it ("make it shorter and save it" → the pick).
    # Whether the change was made is structured state — the requests the last turn edited for — never whether a
    # request was kept as asked.
    asked = state.get(ASKED_REQUEST_KEY)
    made = _made_last_turn(state, asked)
    if made:  # this turn answers a question about a change already made: a next question keeps it so
        from app.agents.shared.turn_quotes import CARRIES_ASKED_KEY

        state[EDITED_FOR_KEY] = [asked]
        state[CARRIES_ASKED_KEY] = True
    if not parse_route_flag(node_input, "edit_requested"):
        return None
    raw = _as_dict(node_input).get("edit_quote")
    asked_with_words = isinstance(raw, str) and bool(raw.strip())
    now = _quote(state, node_input, "edit_quote")
    made_for = [] if now or made else _made_for(state, node_input)
    if made_for:  # the change the last turn made, quoted again by an answer: made, nothing to redo or say
        state[EDITED_FOR_KEY] = made_for
        made = True
    from_asked = "" if now or made else _quote(state, node_input, "edit_quote", asked_ok=bool(asked))
    if not (now or from_asked):
        logger.info("[GRAPH] edit first: edit_requested without this turn's quote — %s runs alone (made=%s)",
                    intent, made)
        state[EDIT_SKIPPED_KEY] = "unproven" if asked_with_words and not made else None
        return None
    if from_asked:
        _carry_asked(state, from_asked)
    if intent == "SCHEDULE" and parse_route_flag(node_input, "edits_calendar_post"):
        chosen = stored_ids(state)  # one post as its id, several as their list
        state[EDIT_AFTER_KEY] = {"selected": chosen[0] if len(chosen) == 1 else chosen or None}  # SCHEDULE opens it first
        return None
    posts = state.get("posts") or []
    if not posts:
        state[EDIT_SKIPPED_KEY] = "no_post"
        return None
    state[EDIT_FIRST_KEY] = intent
    if intent == "MANAGE":
        state[MANAGE_REQUEST_KEY] = _quote(state, node_input, "manage_quote") or None
    return _edit_route(state, node_input, intent)


def then_branch(state: Any) -> Optional[str]:
    """The branch this turn's edit comes before, or None (a plain edit turn)."""
    value = state.get(EDIT_FIRST_KEY)
    return value if value in THEN_BRANCHES else None


def apply_staged_edits(state: Any) -> None:
    """This turn's staged edits (``_pending_update:<id>``) put on the board now, each old
    text kept in history — ``agent_runner``'s merge, run early so the save or schedule
    after reads the new text; the runner then finds none left to merge."""
    from app.services.sessions.post_updates import merge_post_update

    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    keys = sorted(k for k in snapshot if str(k).startswith("_pending_update:") and snapshot[k])
    if not keys:
        return
    now = datetime.now().isoformat()
    posts = [dict(p) for p in state.get("posts") or []]
    archived = list(state.get("archived_posts") or [])
    threads = list(state.get("_thread_shadow_sync") or [])
    for key in keys:
        update = snapshot[key]
        for i, post in enumerate(posts):
            if post.get("id") != update.get("post_id"):
                continue
            archived.append({
                "id": str(uuid.uuid4()), "post": post.get("post", ""),
                "parts": post.get("parts"), "is_thread": post.get("is_thread", False),
                "created_at": post.get("created_at", now), "updated_at": post.get("updated_at", now),
                "archived_at": now, "model": post.get("model"), "original_post_id": post.get("id"),
                # Undo puts each account's own version back too (post_undo), as the runner's copy does.
                "per_connection_settings": post.get("per_connection_settings"),
                "requested_char_limit": post.get("requested_char_limit"),  # undo restores it
            })
            posts[i] = merge_post_update(post, {**update, "updated_at": update.get("updated_at", now)}, now)
            if posts[i].get("is_thread") and posts[i].get("db_post_id"):
                threads.append(post.get("id"))
            break
        state[key] = None
    state["posts"] = posts
    state["archived_posts"] = archived
    if threads:
        state["_thread_shadow_sync"] = list(dict.fromkeys(threads))
    logger.info("[GRAPH] edit first: %d staged edit(s) put on the board before the next branch", len(keys))


#: Said after an edit that changed nothing, in place of the save or schedule it came before.
NOT_SAVED_LINE = "So I haven't saved or scheduled it yet."


async def hand_on(state: Any, message: str, changed: bool, model_written: bool = False) -> Optional[str]:
    """After the edit's reply is composed: the route of the branch to run next (the edit put
    on the board and its reply kept to lead that branch's), or None — no edit-first turn, or
    the edit failed (then the save or schedule waits: ``NOT_SAVED_LINE``). ``changed``: the
    edit updated, added or kept (already met the ask) a post."""
    from app.agents.graph.pipeline.image_first import keep_text
    from app.agents.graph.pipeline.usage_state import EDIT_DONE_KEY
    from app.agents.graph.reply_language import localize_reply
    from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

    then = then_branch(state)
    if then is None or not (changed or then == "CREATE"):
        return None
    if changed:
        apply_staged_edits(state)
        state[EDIT_DONE_KEY] = True
        state[EDITED_FOR_KEY] = [text for text in (state.get("_turn_message"), state.get(ASKED_REQUEST_KEY)) if text]
    else:
        state["_noop"] = False  # the failed edit is said; the new post bills as any create
    keep_text(state, await localize_reply(state, message, model_written=model_written))
    logger.info("[GRAPH] edit first: edit done, on to %s", then)
    return then


def _opened(results: list[dict]) -> list[dict]:
    """The open results that put a calendar post on the board (or found it there)."""
    return [r for r in results
            if r.get("op") == "open" and r.get("code") in ("opened", "already_on_board") and r.get("session_post_id")]


def opens_for_edit(state: Any, results: list[dict]) -> bool:
    """This turn's open put the one post its text change is for on the board: the edit runs next."""
    return isinstance(state.get(EDIT_AFTER_KEY), dict) and len(_opened(results)) == 1


def settle_open(state: Any, results: list[dict]) -> None:
    """Before the schedule reply is composed: an open for this turn's text change that put several posts on the
    board makes no change — the reply asks which one (:func:`skipped_line`) and the request is kept, so the pick
    carries the change on. The edit then does not run (:func:`after_open`)."""
    from app.agents.shared.turn_quotes import remember_asked_request

    opened = _opened(results)
    if not isinstance(state.get(EDIT_AFTER_KEY), dict) or len(opened) < 2:
        return
    remember_asked_request(state)
    state[EDIT_SKIPPED_KEY] = "several"
    state[OPENED_SEVERAL_KEY] = [int(r["board_n"]) for r in opened if r.get("board_n")]


async def after_open(state: Any, results: list[dict], message: str) -> bool:
    """After the SCHEDULE reply is composed (localized): whether the turn goes on to EDIT — an
    edit asked for a calendar post this turn's open op put on the board (or found there). That
    post is selected for the edit and the reply kept to lead the edit's."""
    from app.agents.graph.pipeline.image_first import keep_text

    if not isinstance(state.get(EDIT_AFTER_KEY), dict):
        return False
    opened = [r.get("session_post_id") for r in _opened(results)]
    if len(opened) != 1:
        state[EDIT_AFTER_KEY] = None
        return False
    set_selection(state, [opened[0]])
    keep_text(state, message)
    logger.info("[GRAPH] edit after open: calendar post on the board as %s, on to EDIT", opened[0])
    return True


def edit_reply(state: Any, message: str, changed: bool) -> str:
    """The edit's reply after an open (:func:`after_open`): led by the schedule's, the
    selection put back as it was, the turn billed when the edit changed the post; else as given."""
    from app.agents.graph.pipeline.image_first import IMAGE_FIRST_TEXT_KEY, keep_text

    after = state.get(EDIT_AFTER_KEY)
    if not isinstance(after, dict):
        return message
    if changed:
        from app.agents.shared.turn_quotes import ASKED_REQUEST_KEY

        _receipt_reads_the_edit(state, state.get("selected_post_id"))
        state[EDITED_FOR_KEY] = [text for text in (state.get("_turn_message"), state.get(ASKED_REQUEST_KEY)) if text]
    was = after.get("selected")
    set_selection(state, [was] if isinstance(was, str) else was or [])
    state[EDIT_AFTER_KEY] = None
    lead = state.get(IMAGE_FIRST_TEXT_KEY)
    keep_text(state, "")
    if changed:
        state["_noop"] = False  # the schedule's open is free; the edit bills as any edit
    return f"{lead}\n\n{message}" if isinstance(lead, str) and lead.strip() else message


def _receipt_reads_the_edit(state: Any, post_id: Any) -> None:
    """The open's receipt (this turn's, the last logged) shows the post as the edit left it, not as
    it was opened."""
    from app.agents.graph.pipeline.archive_offer import _preview
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    post = next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == str(post_id)), None)
    log = list(state.get(ACTION_CARDS_LOG_KEY) or [])
    if post is None or not log:
        return
    staged = state.get(f"_pending_update:{post_id}")  # the edit's text, merged onto the board after the turn
    if isinstance(staged, dict) and staged.get("content"):
        post = {**post, "post": staged["content"], "parts": staged.get("parts", post.get("parts"))}
    text = _preview((post.get("parts") or [None])[0] or post.get("post"))
    cards = [dict(c, preview=text) if c.get("kind") == "receipt" and str(c.get("session_post_id")) == str(post_id)
             and text else c for c in log[-1].get("cards") or []]
    state[ACTION_CARDS_LOG_KEY] = [*log[:-1], {**log[-1], "cards": cards}]


def create_planner_line(state: Any) -> str:
    """The create planner's line when this turn's text change ran first, else ""."""
    quotes = state.get(MIXED_QUOTES_KEY)
    if then_branch(state) != "CREATE" or not isinstance(quotes, dict):
        return ""
    edit = f" (“{quotes['edit']}”)" if quotes.get("edit") else ""
    return (f"THE CHANGE TO THE POSTS ON THE BOARD THIS MESSAGE ASKS FOR{edit} IS ALREADY HANDLED: code made it "
            "before this step. Write ONLY the new post(s) this part asks for, on its own topic: "
            f"“{quotes.get('create', '')}”. Never a post for that change, never regenerate, rewrite or archive a post "
            "on the board, adds_details false.\n\n")


def remember_post_question(state: Any) -> None:
    """The edit (a plain one, one before a save or schedule, or after an open) ended on "which
    post?": its request is quotable next turn, so the pick carries the change on. One
    before a new post keeps nothing (a create never inherits an earlier turn's words)."""
    from app.agents.shared.turn_quotes import remember_asked_request

    if then_branch(state) != "CREATE":
        remember_asked_request(state)


def asked_change(state: Any) -> str:
    """This turn's text change when it is the asked request's (:data:`ASKED_EDIT_KEY`), else ""."""
    quote = state.get(ASKED_EDIT_KEY)
    return quote if isinstance(quote, str) else ""


def edit_planner_line(state: Any) -> str:
    """The edit (or thread) planner's lines: the change to make when its words are the request the
    last turn asked about, and when a new post is written after this edit;
    else ""."""
    asked = asked_change(state)
    line = (f"THE CHANGE TO MAKE — the user's request the last reply asked about: “{asked}”. The User message "
            "below answers that question (which post, which account): make this change to the post it names, or the "
            "selected post — never ask what to change.\n\n") if asked else ""
    line += opened_line(state)
    then = then_branch(state)
    if then in ("MANAGE", "SCHEDULE"):
        # "Make post 1 shorter and schedule it for …": the planner refused the whole message as a calendar ask and
        # the change was not made.
        what = "SAVE THE POST TO DRAFTS" if then == "MANAGE" else "SCHEDULE OR MOVE THE POST"
        line += (f"THIS MESSAGE ALSO ASKS TO {what}: code does that right after this step. Plan only the change to the "
                 "post's text — never an error, a calendar_ask or a question about the save or the schedule.\n\n")
    quotes = state.get(MIXED_QUOTES_KEY)
    if then != "CREATE" or not isinstance(quotes, dict):
        return line
    edit = f": “{quotes['edit']}”" if quotes.get("edit") else ""
    return line + (f"THIS MESSAGE ALSO ASKS FOR A NEW POST (“{quotes.get('create', '')}”): code writes it after this "
                   f"step. Plan only the change to the posts already on the board{edit} — no operation for the new "
                   "post, no translation or copy for it, never an error or a question about it.\n\n")


def opened_line(state: Any) -> str:
    """The edit planner's line after an open (:func:`after_open`): code found the calendar post the user named
    and opened it as the SELECTED board post — the planner refused it because the answer named a calendar time
    the board does not show ("The 16:00 draft isn't among the active posts"). "" otherwise."""
    selected = state.get("selected_post_id")
    if not isinstance(state.get(EDIT_AFTER_KEY), dict) or not selected:
        return ""
    n = next((i for i, p in enumerate(state.get("posts") or [], 1)
              if isinstance(p, dict) and str(p.get("id")) == str(selected)), None)
    if n is None:
        return ""
    return (f"CODE ALREADY OPENED THE POST THE USER MEANS: the calendar post their words name (by its day, time, "
            f"network or first words, which the board does not show) is now on the board as post {n}, the SELECTED "
            f"post (id {selected}). Make the change there, on post {n} — never refuse it or ask which post because a "
            "day, time or network in the message matches no board post.\n\n")


def writer_turn(state: Any, turn: Any) -> Any:
    """The message a create writer reads ahead of its brief: after this turn's edit, only the
    new-post ask's words — the change's ("starts with 'Hot tip:'") went into the new post too;
    else ``turn`` as given. Only the create fan-out sends a writer the message."""
    from google.genai import types

    quotes = state.get(MIXED_QUOTES_KEY)
    if then_branch(state) != "CREATE" or not isinstance(quotes, dict) or not quotes.get("create"):
        return turn
    return types.Content(role="user", parts=[types.Part(text=str(quotes["create"]))])


def create_reply(state: Any, message: str) -> str:
    """The create's reply led by the edit that ran first this turn (already localized), else as given."""
    from app.agents.graph.pipeline.image_first import IMAGE_FIRST_TEXT_KEY, keep_text

    lead = state.get(IMAGE_FIRST_TEXT_KEY) if then_branch(state) == "CREATE" else None
    if not isinstance(lead, str) or not lead.strip():
        return message
    keep_text(state, "")
    return f"{lead}\n\n{message}" if message and message.strip() else lead


#: The reply's line for a text change asked and not made, by :data:`EDIT_SKIPPED_KEY`.
SKIPPED_LINES = {
    "no_post": "I didn't change the text: there's no post in this chat to edit.",
    "unproven": "I didn't change the text this time — send the change as its own message and I'll make it.",
}


def skipped_line(state: Any) -> str:
    """One line for a text change this command asked for and code did not make, or ""."""
    if state.get(EDIT_SKIPPED_KEY) == "several":  # the open put several posts on the board (:func:`settle_open`)
        numbers = [f"post {n}" for n in state.get(OPENED_SEVERAL_KEY) or []]
        if len(numbers) < 2:
            return "Which one should I make the change in? Say its number."
        return f"Which one should I make the change in: {', '.join(numbers[:-1])} or {numbers[-1]}?"
    return SKIPPED_LINES.get(str(state.get(EDIT_SKIPPED_KEY) or ""), "")


def not_done_line(state: Any) -> str:
    """The reply's line for a request this turn did not do, or ""."""
    quote = state.get(NOT_DONE_KEY)
    if not isinstance(quote, str) or not quote:
        return ""
    return f"I haven't done {quoted(quote)} yet: send it as its own message and I'll do it."


__all__ = ["ASKED_EDIT_KEY", "EDITED_FOR_KEY", "EDIT_AFTER_KEY", "EDIT_FIRST_KEY", "EDIT_SKIPPED_KEY", "MIXED_QUOTES_KEY", "NOT_DONE_KEY", "NOT_SAVED_LINE",
           "OPENED_SEVERAL_KEY", "THEN_BRANCHES",
           "after_open", "apply_staged_edits", "asked_change", "create_planner_line", "create_reply", "edit_and_create", "edit_planner_line",
           "edit_reply", "hand_on", "not_done_line", "opened_line", "opens_for_edit", "remember_post_question", "settle_open", "skipped_line",
           "start", "start_turn", "then_branch", "writer_turn"]
