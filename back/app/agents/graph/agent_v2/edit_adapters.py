"""Edit and thread actions through today's apply nodes.

* **edit** with ``mode="format"`` — no plan and no writer: the fast formatter on each target (:func:`run_format`).
* **edit** — the action is the ``EditPlan`` the edit planner would have written: one op per resolved board
  post (``refs``), ``scope="all"`` so neither ``edits._scope_to_selection`` again nor
  ``edit_post_ids.scope_to_named_post`` drops a post the action names, and every op's id on the board, so
  ``snap_post_ids``' fallback never runs. Then ``edit_dispatch`` -> ``draw`` -> ``edit_finalize``, as the
  edit branch's edges run them.
* **thread** — the ``ThreadEditPlan`` the thread planner would have written (the agent writes the parts it
  adds or edits; a wording rewrite with no length leaves them empty for the edit writer; its ops, numbered in
  order, renumbered to the thread as it stood: :func:`part_ops`), then
  ``thread_apply`` -> ``edit_finalize`` (the thread branch's ``thread_finalize`` is that node). Its re-plans
  return None under ``NO_REPLAN_KEY``: the agent's plan stands or is refused with today's lines.
"""

from __future__ import annotations

import logging
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import EditAction, ThreadAction
from app.agents.graph.agent_v2.adapters import ActionResult, _Step, agent_read, error_code, run_step
from app.agents.graph.agent_v2.refs import resolve

logger = logging.getLogger(__name__)

#: A target the action could not reach (``refs.Targets.code``), said in place of the change.
NOT_FOUND_LINE = "I couldn't find that post, so nothing was changed."


def _length(state: Any, post_id: str) -> Optional[int]:
    """The board post's text length now (an edit staged this turn counts); None for a thread."""
    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), None)
    staged = state.get(f"_pending_update:{post_id}") or {}
    if post is None or len(staged.get("parts") or post.get("parts") or []) > 1:
        return None
    return len(str(staged.get("content") if "content" in staged else post.get("post") or ""))


def said_by_length(state: Any, before: dict[str, Optional[int]]) -> None:
    """An updated post whose receipt has no words for its change says what the edit did to it: its length
    before and after. The receipt is the result's, never the agent's own words for it — those said the
    user's message back ("…")."""
    from app.agents.graph.pipeline.edit_length import measured_change
    from app.agents.graph.pipeline.last_created import TURN_DONE_KEY

    done = []
    for entry in state.get(TURN_DONE_KEY) or []:
        pid = str(entry.get("post_id"))
        was, now = before.get(pid), _length(state, pid)
        if entry.get("kind") == "updated" and not entry.get("change") and was is not None and now not in (None, was):
            entry = {**entry, "change": measured_change([was, now])}
        done.append(entry)
    state[TURN_DONE_KEY] = done


def edit_plan(action: EditAction, post_ids: list[str], media: Optional[dict] = None) -> dict:
    """The ``EditPlan`` for ``action`` on ``post_ids`` (module docstring); ``media``: its media fields on the one
    post it names (:func:`media_fields`), no text op when it gives no instruction. No change note: the
    receipt says what the edit did (:func:`said_by_length`)."""
    from app.agents.graph.pipeline.schemas import EditPlan, EditOperation

    translate = action.mode == "translate"
    language = action.language.strip()
    ops = [EditOperation(
        post_id=pid, op=action.mode, instruction=action.instruction.strip(),
        target_language=language if translate else "",
        edit_reach="part" if action.keeps_rest else "whole",
        relative_length=action.length if action.char_limit is None else "",
        relative_percent=action.length_percent if action.char_limit is None else 0,
        relative_length_quote=agent_read(action.length or action.length_percent), network=action.network,
    ) for pid in post_ids] if action.instruction.strip() else []
    return EditPlan(
        **(media or {}), operations=ops, scope="all",
        user_char_limit=action.char_limit, char_limit_quote=agent_read(action.char_limit is not None),
        char_limit_is_max=action.char_limit_max,
        length_counts="post_characters" if action.char_limit is not None else "",
        output_language=language if language and not translate else None,
        output_language_quote=agent_read(language and not translate),
    ).model_dump()


def library_ids(action: EditAction) -> list[str]:
    """The library files an edit puts on its post, in order, none twice."""
    return list(dict.fromkeys(i for i in (v.strip() for v in (action.library_file, *action.library_files)) if i))


def has_media(action: EditAction) -> bool:
    return bool(action.photos or library_ids(action) or action.remove_media or action.alt_for.strip())


def media_fields(state: Any, action: EditAction, post_id: str) -> dict:
    """The ``EditPlan`` media fields for ``action`` on ``post_id``: its board place, the chat photos, and the
    library file and the post's media by the numbers today's lists give the ids get_post_setup showed (read this
    turn: ``post_media.load`` and ``post_library.load`` first). An id no list holds is a number past its end, so
    today's step says the post or library has no such file."""
    from app.agents.graph.agent_v2.adapters import batch_covers
    from app.agents.graph.pipeline import post_library, post_media

    board = [str(p.get("id")) for p in state.get("posts") or []]
    held = [str(m.get("id")) for m in post_media.stashed(state).get(post_id) or []]
    files = [str(f.get("id")) for f in post_library.stashed(state) or []]

    def number(ids: list[str], one: str) -> int:
        return ids.index(one) + 1 if one in ids else len(ids) + 1

    alt = action.alt_for.strip()
    # A photo the batch makes a YouTube cover is never also put on a post (adapters.batch_covers).
    covers = batch_covers(state)
    photos = [n for n in action.photos if n not in covers]
    return {
        "referenced_position": board.index(post_id) + 1,
        "photos_add": photos, "photos_replace": bool(photos and action.photos_replace),
        "photo_to_post": bool(photos),
        "library_add": number(files, library_ids(action)[0]) if library_ids(action) else 0,
        "media_remove": [number(held, m) for m in action.remove_media],
        "alt_text_for": (-1 if alt == "all" else number(held, alt)) if alt else 0,
        "alt_text_value": action.alt_text.strip() if alt else "",
    }


def _media_rev(state: Any, post_id: str) -> tuple[int, int]:
    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), {})
    return int(post.get("media_rev") or 0), len(state.get("posts") or [])


def _summary_changed(summary: Any) -> bool:
    return isinstance(summary, dict) and bool(summary.get("updated") or summary.get("created")
                                              or summary.get("media_changed"))


def _result(state: Any, summary: Any, final: _Step) -> ActionResult:
    noop = bool(state.get("_noop"))
    return ActionResult(ok=_summary_changed(summary), noop=noop, text=final.message, code=error_code(summary))


async def run_format(state: Any, post_ids: list[str], *, localized: bool = True) -> ActionResult:
    """``mode="format"``: each post fixed and formatted by the fast formatter (``format_post.format_board_post``:
    every text, thread part and account version in place, its saved draft written against the version read
    before the model call), never a writer; one fixed line a post. The posts are formatted at once (each its
    own draft, staged keys and bill note; two in a row took 4.2 s); the first failure cancels the
    rest. The turn bills (``format_turn``). Posts it changed that won't go out end it on the edit's line
    (``blocker_line.edit_line``). The reply is in the turn's language unless the caller's finalizer
    says it (``localized`` False)."""
    import asyncio

    from app.agents.graph import format_turn
    from app.agents.graph.format_post import format_board_post, reply_line
    from app.agents.graph.pipeline.blocker_line import edit_line
    from app.agents.graph.pipeline.turn_headline import board_number, merged_board
    from app.agents.graph.reply_language import localize_reply

    user_id = str(state.get("_user_id") or "")
    board = merged_board(state)  # each post's number, read before any is staged
    targets = [(pid, next((p for p in state.get("posts") or [] if str(p.get("id")) == pid), None),
                board_number(board, pid)) for pid in post_ids]

    async def one(post_id: str, post: Optional[dict], n: Optional[int]) -> tuple[str, int]:
        timing: dict[str, Any] = {"n": n}
        code, kept = await format_board_post(state, post, user_id, timing) if post and user_id else ("gone", 0)
        if "before" in timing:
            format_turn.note(state, timing["before"], timing["after"], failed=timing.get("outcome") == "model_error")
        logger.info("[GRAPH:v2] format: post=%s n=%s outcome=%s texts=%d", post_id, n, code,
                    len(timing.get("before") or []))
        return code, kept

    tasks = [asyncio.ensure_future(one(*t)) for t in targets]
    try:
        outcomes = list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        raise
    codes = [code for code, _kept in outcomes]
    changed = "formatted" in codes
    failed = any(c in ("failed", "refused", "changed_elsewhere", "publishing", "gone") for c in codes)
    lines = [reply_line(code, n, kept) for (code, kept), (_pid, _post, n) in zip(outcomes, targets)]
    text = "\n\n".join(lines)  # a paragraph each: the chat renders a single newline as a space
    if changed and (line := await edit_line(state)):
        text = f"{text}\n\n{line}"
    text = await localize_reply(state, text) if localized else text
    return ActionResult(ok=changed or not failed, noop=not changed, text=text,
                        code="" if changed or not failed else "format_failed")


NOT_SAVED_LINE = "That file wasn't saved to Media, so it wasn't put on the post."


async def run_edit(ctx: Any, action: EditAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.agent_v2.library_save_file import file_ref, saved_by_action
    from app.agents.graph.agent_v2.named_settings import model_gone_line, set_for_edit, writer_gone
    from app.agents.graph.finalize import edit_finalize_node
    from app.agents.graph.pipeline import post_media
    from app.agents.graph.pipeline.edit_briefs import CONTENT_EDIT_OPS
    from app.agents.graph.pipeline.edits import edit_dispatch_node
    from app.agents.graph.pipeline.image_draw import draw_node
    from app.agents.graph.pipeline.post_library import LIBRARY_MORE_KEY
    from app.agents.graph.pipeline.turn_notes import with_video_note
    from app.agents.graph.reply_language import localize_reply

    state = ctx.state
    state["_turn_intent"] = "EDIT"
    targets = await resolve(state, action.targets, made, on_board=True)
    if targets.code or not targets.board:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
        return
    if action.mode == "format":
        yield await run_format(state, targets.board)
        return
    if writer_gone(state, action):
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, model_gone_line()), code="unknown_model")
        return
    set_for_edit(state, action)
    if (saved := file_ref(action.library_file)) is not None:  # "$N": the file save_file action N saved
        asset = saved_by_action(ctx).get(str(saved))
        if not asset:
            yield ActionResult(ok=False, noop=True, text=await localize_reply(state, NOT_SAVED_LINE), code="not_saved")
            return
        action = action.model_copy(update={"library_file": asset})
    await post_media.load(state)  # edit_context's read: the posts' media, for the edit's media lines
    media, before = None, None
    if has_media(action):
        from app.agents.graph.pipeline import post_library

        if named := library_ids(action):
            await post_library.load(state, named)
        media = media_fields(state, action, targets.board[0])
        before = _media_rev(state, targets.board[0])
    lengths = {pid: _length(state, pid) for pid in targets.board}
    step = _Step()
    # The thread part its photos or library file go on (post_media.media_part).
    state[post_media.MEDIA_PART_KEY] = max(1, action.part) if media is not None else None
    state[LIBRARY_MORE_KEY] = library_ids(action)[1:]
    try:
        async for event in run_step(edit_dispatch_node, ctx,
                                    edit_plan(action, targets.board, media), step):
            yield event
    finally:
        state[post_media.MEDIA_PART_KEY] = None
        state[LIBRARY_MORE_KEY] = None
    said_by_length(state, lengths)
    summary = step.output
    if action.instruction.strip() and action.mode in CONTENT_EDIT_OPS:
        summary = with_video_note(state, summary, action.from_source)
    if before is not None and _media_rev(state, targets.board[0]) != before:
        # A media change is no text edit: its post's media_rev (or a new draft for a post gone out) says it ran.
        summary = {**(summary if isinstance(summary, dict) else {}), "media_changed": True}
    drawn = _Step(output=summary)
    async for event in run_step(draw_node, ctx, summary, drawn):
        yield event
    final = _Step()
    async for event in run_step(edit_finalize_node, ctx, drawn.output, final):
        yield event
    yield _result(state, summary, final)


#: Part ops whose numbers the post does not have, at the step they run.
PARTS_LINE = "That post doesn't have those parts, so nothing was changed."
#: A fragment edit whose piece the part (as the ops before left it) does not hold.
FRAGMENT_LINE = "I couldn't find those words in that part, so nothing was changed."


class PartsError(ValueError):
    """A part op that cannot run on the thread as the ops before it left it: ``code`` is ``validate``'s."""

    def __init__(self, code: str, step: int) -> None:
        super().__init__(code)
        self.code = code
        self.step = step


def _splice(text: str, fragment: str, words: str) -> Optional[str]:
    """``text`` with its first copy of ``fragment`` replaced by ``words`` ("" takes it out), every other character
    as it stood; None when ``text`` holds no copy. The copy is matched exactly, else with only the spaces between its
    characters free (a copied span, never a reading of the words). A piece taken out whole with its line
    takes its line break too; one taken out of a line leaves one space at the join."""
    import re

    at, end = text.find(fragment), -1
    if fragment and at >= 0:
        end = at + len(fragment)
    else:
        pieces = fragment.split()
        found = re.search(r"\s+".join(re.escape(p) for p in pieces), text) if pieces else None
        if found is None:
            return None
        at, end = found.span()
    before, after = text[:at], text[end:]
    if words:
        return before + words + after
    if (not before or before.endswith("\n")) and (not after or after.startswith("\n")):
        return (before + after[1:]) if after else before.rstrip("\n")
    if before.endswith((" ", "\t")) and after.startswith((" ", "\t")):
        return before.rstrip(" \t") + " " + after.lstrip(" \t")
    return before + after


def _merge(cur: list[dict], at: int, text: str, texts: Optional[list[str]], step: int) -> None:
    """Part ``at`` (0-based) and the part after it as one item in ``cur``: ``text``, else the two texts joined as
    they are; the item keeps the earlier part's place and takes the later one's original parts (``absorbs``), so
    their media go together, the earlier's first (edit + remove deleted the second part's media)."""
    first, second = cur[at], cur[at + 1]

    def now(item: dict) -> Optional[str]:
        if "text" in item:
            return item["text"]
        return texts[item["orig"] - 1] if texts and item["orig"] and item["orig"] <= len(texts) else None

    joined = text.strip()
    if not joined:
        pieces = [now(first), now(second)]
        if any(p is None for p in pieces):
            raise PartsError("needs_text", step)
        joined = "\n\n".join(p.strip() for p in pieces)
    if first["orig"]:
        survivor = {**first, "absorbs": [*first.get("absorbs", []), *([second["orig"]] if second["orig"] else []),
                                         *second.get("absorbs", [])]}
    else:  # a part added by this action holds no media: the later part's place is the merged one's
        survivor = second
    cur[at] = {**survivor, "text": joined, "fixed": False}
    cur.pop(at + 1)


def part_ops(ops: list, count: int, texts: Optional[list[str]] = None,
             merges: Optional[dict] = None) -> tuple[list[dict], list[int]]:
    """The agent's part ops — in order, each numbering the parts as the ops before left them — as today's thread
    plan ops, whose numbers are the thread's as it stood (``thread_edits._apply_order_key``: edits, removes, adds,
    then one reorder), and the original parts whose new text the user's ask fixes: their own words
    (``their_words``), or a piece of the part changed in place (``fragment``, spliced here into the part as the ops
    before left it, ``texts`` the thread's parts) — so its other words stand byte for byte. Raises
    :class:`PartsError` for a part the thread does not have at that step (qa D1: "swap 2 and 3, replace 4,
    delete 5" written in order), or a fragment that part does not hold."""
    cur: list[dict] = [{"orig": i} for i in range(1, count + 1)]
    for step, op in enumerate(ops, 1):
        # A single post's one part may be edited (a split: part 1 cut to its first piece, the rest added).
        if op.op not in ("add", "edit") and len(cur) <= 1:
            raise PartsError("not_a_thread", step)
        if op.op == "delay":
            if not 2 <= op.part <= len(cur):
                raise PartsError("root_delay" if op.part == 1 else "no_such_part", step)
            if "delay_seconds" not in op.model_fields_set:
                raise PartsError("needs_delay", step)
            cur[op.part - 1]["delay_seconds"] = op.delay_seconds
        elif op.op == "add":
            if op.at and not 1 <= op.at <= len(cur) + 1:
                raise PartsError("no_such_part", step)
            item = {"orig": None, "text": op.text, "fixed": op.their_words}
            if "delay_seconds" in op.model_fields_set and op.delay_seconds is not None:
                if op.at == 1:
                    raise PartsError("root_delay", step)
                item["delay_seconds"] = op.delay_seconds
            cur.insert(op.at - 1, item) if op.at else cur.append(item)
        elif op.op == "merge":
            if not 1 <= op.part < len(cur):
                raise PartsError("no_such_part", step)
            _merge(cur, op.part - 1, op.text, texts, step)
        elif op.op in ("remove", "edit"):
            if not 1 <= op.part <= len(cur):
                raise PartsError("no_such_part", step)
            if op.op == "remove":
                cur.pop(op.part - 1)
                continue
            item = cur[op.part - 1]
            if "delay_seconds" in op.model_fields_set and op.delay_seconds is not None:
                if op.part == 1:
                    raise PartsError("root_delay", step)
                item["delay_seconds"] = op.delay_seconds
            fragment = (getattr(op, "fragment", "") or "").strip()
            if fragment:
                now = item["text"] if "text" in item else (texts or [])[item["orig"] - 1] \
                    if texts and item["orig"] and item["orig"] <= len(texts) else None
                spliced = _splice(now, fragment, op.text.strip()) if now is not None else None
                if spliced is None or not spliced.strip():
                    raise PartsError("fragment_not_found" if spliced is None else "needs_text", step)
                # Only the piece changes: the part's text stays fixed unless an earlier op of the call rewrote it.
                cur[op.part - 1] = {**item, "text": spliced, "fixed": "text" not in item or bool(item.get("fixed"))}
            else:
                cur[op.part - 1] = {**item, "text": op.text, "fixed": op.their_words}
        elif sorted(op.order) == list(range(1, len(cur) + 1)):
            cur = [cur[i - 1] for i in op.order]
        else:
            raise PartsError("no_such_part", step)
    kept = [i["orig"] for i in cur if i["orig"]]
    out: list[dict] = [{"action": "edit", "index": i["orig"], "content": i["text"]}
                       for i in sorted((i for i in cur if i["orig"] and "text" in i), key=lambda i: i["orig"])]
    out += [{"action": "remove", "index": i} for i in range(1, count + 1) if i not in kept]
    moved = kept != sorted(kept)
    added = [(place, i) for place, i in enumerate(cur) if not i["orig"]]
    if moved:
        # Today's reorder runs last and keeps added parts at the end: new parts go there, or the order is two steps.
        if any(cur[place + 1:] and any(j["orig"] for j in cur[place + 1:]) for place, _ in added):
            raise PartsError("parts_order", len(ops))
        out += [{"action": "add", "position": 0, "content": i["text"]} for _, i in added]
        out.append({"action": "reorder", "order": kept})
    else:
        # Each new part at its slot among the parts kept, the highest first (same slot: the last first).
        slots = [(sum(1 for j in cur[:place] if j["orig"]) + 1, i) for place, i in added]
        out += [{"action": "add", "position": slot, "content": i["text"]} for slot, i in reversed(slots)]
    out += [{"action": "delay", "index": n, "delay_seconds": i["delay_seconds"]}
            for n, i in enumerate(cur, 1) if n > 1 and "delay_seconds" in i]
    fixed = sorted(i["orig"] for i in cur if i["orig"] and i.get("fixed") and "text" in i)
    if merges is not None:
        # ``{surviving original part: [original parts merged into it]}``: their media go with it (thread_part_media).
        merges.update({i["orig"]: list(i["absorbs"]) for i in cur if i["orig"] and i.get("absorbs")})
    return out, fixed


def thread_plan(action: ThreadAction, post_id: str, parts: list[str],
                merges: Optional[dict] = None) -> tuple[dict, list[int]]:
    """The ``ThreadEditPlan`` for ``action`` on a post of ``parts`` (:func:`part_ops`), and the parts whose new text
    the user's ask fixes (their words, a fragment spliced); ``merges`` takes the merged parts."""
    planned, fixed = part_ops(action.ops, len(parts), parts, merges)
    return plan_of(action, post_id, planned).model_dump(), fixed


def plan_of(action: ThreadAction, post_id: str, planned: list[dict]) -> Any:
    """The ``ThreadEditPlan`` of these planned ops: the one ``thread_apply`` runs and ``validate`` measures. The
    length the user asked for covers the action's own post alone (``thread_caps.scoped_posts``)."""
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan, ThreadOperation

    ops = [ThreadOperation(action=op["action"], post_id=post_id, position=op.get("position", 0),
                           index=op.get("index", 0), content=op.get("content", ""), order=op.get("order", []),
                           delay_seconds=op.get("delay_seconds"))
           for op in planned]
    asked = action.char_limit is not None
    return ThreadEditPlan(
        operations=ops, rewrites_wording=action.rewrite, covers_every_part=action.every_part,
        char_limit=action.char_limit, char_limit_quote=agent_read(action.char_limit is not None),
        char_limit_post_ids=[post_id] if asked else [], length_counts="post_characters" if asked else "",
    )


def said_as_split(state: Any, post_id: str, before: list[str]) -> None:
    """A thread change that left the post's words as they were, in order, over more parts is said as a split
    ("Updated post 2: split into 3 parts."), never as its edit ops ("rewrote part 1", qa D1): the post's parts
    before and after, compared word for word."""
    from app.agents.graph.pipeline.last_created import TURN_DONE_KEY
    from app.agents.tools.post_core import current_parts

    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), None)
    after = [str(p) for p in current_parts(post)] if post else []
    if len(after) <= len(before) or " ".join(after).split() != " ".join(before).split():
        return
    state[TURN_DONE_KEY] = [{**entry, "change": f"split into {len(after)} parts"}
                            if entry.get("post_id") == post_id and entry.get("kind") == "updated" else entry
                            for entry in state.get(TURN_DONE_KEY) or []]


async def run_thread(ctx: Any, action: ThreadAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.graph.agent_v2.named_settings import model_gone_line, set_for_thread, writer_gone
    from app.agents.graph.finalize import edit_finalize_node
    from app.agents.graph.pipeline.thread_edits import thread_apply_node
    from app.agents.graph.pipeline.turn_notes import with_video_note
    from app.agents.graph.reply_language import localize_reply

    state = ctx.state
    state["_turn_intent"] = "THREAD_EDIT"
    targets = await resolve(state, [action.target], made, on_board=True)
    if targets.code or len(targets.board) != 1:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
        return
    if writer_gone(state, action):
        yield ActionResult(ok=False, noop=True, text=await localize_reply(state, model_gone_line()), code="unknown_model")
        return
    set_for_thread(state, action)
    from app.agents.graph.pipeline.thread_kept_words import THEIR_PARTS_KEY
    from app.agents.graph.pipeline.thread_part_media import PART_MERGES_KEY
    from app.agents.tools.post_core import current_parts

    post_id = targets.board[0]
    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), None)
    merges: dict = {}
    try:
        plan, theirs = thread_plan(action, post_id, [str(p) for p in current_parts(post)] if post else [], merges)
    except PartsError as exc:
        logger.info("[GRAPH:v2] thread: op %d refused (%s)", exc.step, exc.code)
        yield ActionResult(ok=False, noop=True, text=FRAGMENT_LINE if exc.code == "fragment_not_found"
                           else PARTS_LINE, code=exc.code)
        return
    # The parts the user's ask fixes (their own words, a piece changed in place) lose their old words by their ask
    # (thread_kept_words) and never go to the edit writer (thread_rewrites).
    state[THEIR_PARTS_KEY] = {post_id: theirs} if theirs else None
    # Parts merged into one keep both parts' media on it (thread_part_media).
    state[PART_MERGES_KEY] = {post_id: {str(k): v for k, v in merges.items()}} if merges else None
    before = [str(p) for p in current_parts(post)] if post else []
    step = _Step()
    try:
        async for event in run_step(thread_apply_node, ctx, plan, step):
            yield event
    finally:
        state[THEIR_PARTS_KEY] = None
        state[PART_MERGES_KEY] = None
    said_as_split(state, post_id, before)
    # Only new wording can take facts in: the parts moved, removed, merged as they are or the user's own cannot.
    words = any(op.op in ("add", "edit", "merge") and not op.their_words and (op.text.strip() or action.rewrite)
                for op in action.ops)
    summary = with_video_note(state, step.output, action.from_source and words)
    final = _Step()
    async for event in run_step(edit_finalize_node, ctx, summary, final):
        yield event
    yield _result(state, summary, final)


__all__ = ["FRAGMENT_LINE", "PARTS_LINE", "PartsError", "edit_plan", "part_ops", "plan_of", "run_edit", "run_format", "run_thread", "thread_plan"]
