"""Media, data and the default account through the MCP operations' own code.

* **media attach_url** — the image or video at a link the user sent (or a link, or its ref, one of this chat's
  own connector calls answered: ``tool_connectors_toolset.connector_link``, ``library_save_file.find_link``) onto a
  board post's card (its saved draft,
  else its media shadow: ``chat_attachments.attach.card_target``), by the one URL attach every surface runs
  (``posts.media_from_url.attach_media_from_url`` with MCP's guarded fetch, ``media_fetch.fetch_media``: https
  only, public hosts, sniffed type, size caps), under the card's own locks and status rule (``attach._locked``),
  as a library file goes on (``post_library``). A connector's file is kept in the user's Media too (``source``
  connector, kept in the library: one ask, both).
* **media use_version** — a chat photo in place of another version of its image on the board's posts
  (``post_replace.swap``, the card's Replace), undoable (``media_undo``).
* **media save_to_library** — the post's media into the library (``save_media_to_library``'s body).
* **manage set_default_account** — the default account AI apps and the API use (``set_default_account``'s body).
* **data** — a refresh of an account's data (``account_data.refresh_channel``: the same ``start_refresh`` and
  poller as ``start_import``, as the user's own chat). A paid one runs only on the user's yes to a price THIS
  adapter told them: its reply line states the price and leaves an offer for THAT account
  (:data:`OFFER_KEY`, one per account, so one turn may quote several) bound to the chat, that charge and the
  user turn it was told in; the next user turn's ``data`` refresh of that account carries ``confirmed_price``
  (the model's reading of their yes) equal to it, and spends that account's offer alone. An
  offer lives to the end of the next user turn: any later turn finds it expired. That charge is the most
  ``start_refresh`` may start a new run for (``max_charge``; 0 with no offer: a free cache read only, else a
  fresh quote). ``cancel_refresh`` is ``cancel_import``'s body, then always the run's own final state
  (``get_import_run``'s body): what it brought and charged, a run that had already finished too;
  ``auto_update`` answers what ``update_import_settings`` does: there are none.
* **data rebuild_profile** — the app's "Refresh writing profile" by ``refresh_voice_profile``'s own body
  (``voice_refresh_ops``: its checks, its price, its single-use confirmation and its detached run).
  The same offer rule (never on its own, 1 credit on the user's yes): a call with no agreed price
  is the operation's quote, told with what the rebuild replaces and keeps, leaving an offer under
  ``voice:<connection id>``; the yes next turn quotes again (a fresh confirmation, the price at most the one
  told) and spends that confirmation at once — one run, charged only when a profile is built.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, AsyncIterator, Optional, Union

from google.adk.events import Event

from app.agents.graph.agent_v2.actions import DataAction, ManageAction, MediaAction
from app.agents.graph.agent_v2.adapters import ActionResult
from app.agents.graph.agent_v2.edit_adapters import NOT_FOUND_LINE
from app.agents.graph.agent_v2.refs import resolve
from app.edition_text import sold

logger = logging.getLogger(__name__)

ATTACH_FAILED_LINE = "The file at that link couldn't be added to the post."
ATTACH_NOT_FOUND_LINE = "That file isn't among this chat's connector results, so it wasn't added."
SAVE_FAILED_LINE = "That file couldn't be saved to your media library."
NOT_ON_POST_LINE = "That file isn't on that post."
NO_MEDIA_LINE = "That post has no media to save."
AUTO_UPDATE_LINE = ("Postory has no automatic updates: nothing refreshes your data in the background. Ask me to "
                    "refresh an account when you want its latest posts and numbers.")
#: The prices of refreshes told the user, each waiting for their yes on the next turn (module docstring):
#: ``{connection_id: {"session", "charge", "invocation"}}``.
OFFER_KEY = "_v2_refresh_offers"
CANCEL_REQUESTED_LINE = ("I've asked the refresh to stop: it keeps what it saved and is charged nothing if it "
                         "stops. A refresh already on its last step may still finish and be charged; ask me in a "
                         "minute how it ended.")


async def _said(state: Any, text: str) -> str:
    from app.agents.graph.reply_language import localize_reply

    return await localize_reply(state, text) if text else ""


def _where(state: Any, post_id: str) -> str:
    from app.agents.graph.pipeline.turn_headline import board_number

    number = board_number([p for p in state.get("posts") or [] if isinstance(p, dict)], post_id)
    return f"post {number}" if number else "the post"


def _bump_media(state: Any, post_id: str, card_id: Optional[str], created: bool) -> None:
    """The board card shows its new media: its media revision moved (and its new shadow linked)."""
    state["posts"] = [
        {**p, **({"db_post_id": card_id} if created and card_id else {}), "media_rev": int(p.get("media_rev") or 0) + 1}
        if isinstance(p, dict) and str(p.get("id")) == post_id else p
        for p in state.get("posts") or []
    ]


async def _connector_url(ctx: Any, value: str) -> tuple[str, str, str, str]:
    """``(url, source, refusal, connection name)`` for an ``attach_url`` value: a connector result's ref, or a link
    this chat's connector calls answered (``tool_connectors_toolset.connector_link``), resolved from THIS user's call
    log of THIS chat (``library_save_file.find_link``) and marked ``connector``; else the user's own link as given
    (``chat``)."""
    from app.agents.graph.agent_v2.library_save_file import find_link, is_ref
    from app.agents.tools.tool_connectors_toolset import LINKS_KEY, connector_link

    ref = value if is_ref(value) else None
    if ref is None:
        if not connector_link(ctx.state, value):
            return value, "chat", "", ""
        kept = (ctx.state.get(LINKS_KEY) or {}).get("links") or {}
        ref = next((r for r, url in kept.items() if url == value), None)

    def read() -> Optional[tuple[str, str]]:
        from app.database import SessionLocal

        db = SessionLocal()
        try:
            hit = find_link(db, uuid.UUID(str(ctx.state.get("_user_id"))), str(ctx.session.id), ref or "")
            return (hit[0]["url"], hit[1]) if hit else None
        finally:
            db.close()

    try:
        hit = await asyncio.to_thread(read)
    except Exception:  # noqa: BLE001 - said as not found
        logger.warning("[GRAPH:v2] attach_url ref not read", exc_info=True)
        hit = None
    if hit:
        return hit[0], "connector", "", hit[1]
    if is_ref(value):
        return "", "", ATTACH_NOT_FOUND_LINE, ""
    return value, "connector", "", ""  # a link this chat's calls answered, its row not read: the Connector folder


def _attach_url(user_id: str, state: dict, post: dict, url: str, alt: str,
                part: int = 1, source: str = "chat", connector: str = "") -> tuple[bool, Optional[str], bool, str]:
    """``(added, card post id, shadow made, refusal)`` on one worker thread (module docstring); ``part``: the thread
    part it goes on (``media_from_url``'s own part check and room rule)."""
    from fastapi import HTTPException

    from app.database import SessionLocal
    from app.mcp.errors import McpFailure
    from app.mcp.media_fetch import refuse_non_web_url
    from app.models.user import User
    from app.services import media_library
    from app.services.chat_attachments.attach import AttachRefused, _locked, card_target
    from app.services.delivery_rearm import release_for_owner_edit
    from app.services.posts.media_from_url import attach_media_from_url

    try:
        refuse_non_web_url(url)
    except McpFailure as exc:
        return False, None, False, exc.message
    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        if user is None:
            return False, None, False, ATTACH_FAILED_LINE
        try:
            target, created = card_target(db, user, state, post)
        except AttachRefused as refused:
            db.rollback()
            return False, None, False, refused.message

        def relock():
            locked = _locked(db, user, target.id)
            release_for_owner_edit(db, user_id=user.id, post_id=locked.id)
            return locked

        try:
            # The unlocked card first: the locks are taken after the download, never across it (media_from_url).
            row, duplicate = attach_media_from_url(db, user, target, url=url, part=part, relock=relock,
                                                   source=source)
        except (AttachRefused, McpFailure) as exc:
            db.rollback()
            return False, str(target.id), created, exc.message
        except HTTPException as exc:  # quota, the per-post cap, mid-publish
            db.rollback()
            detail = exc.detail if isinstance(exc.detail, str) else (exc.detail or {}).get("message")
            return False, str(target.id), created, detail or ATTACH_FAILED_LINE
        if alt.strip():
            media_library.set_alt_text(db, row, alt.strip())
            db.commit()
        if source == "connector":
            _keep_in_media(db, user, row, connector, duplicate)
        else:
            media_library.register_media(db, row, source="chat")
        return True, str(target.id), created, ""
    except Exception:
        db.rollback()
        logger.exception("[GRAPH:v2] media from a link not attached to %s", post.get("id"))
        return False, None, False, ATTACH_FAILED_LINE
    finally:
        db.close()


def _keep_in_media(db, user, row, connector: str, duplicate: bool) -> None:
    """A connector's file on a post, kept in the user's Media (explicit: kept, on the Media page) and, when new,
    filed in the connection's own folder (``broker_files.into_connector_folder``); a file the user already had
    stays where it is; a full library leaves it on the post alone (the attach stands)."""
    from app.services import media_library
    from app.services.tool_connectors.broker_files import REFUSALS, into_connector_folder

    try:
        asset, twin = media_library.link_post_file(db, user, row, explicit=True, source="connector")
        db.commit()
    except REFUSALS:
        db.rollback()
        logger.info("[GRAPH:v2] attach_url: a connector's file not kept in Media (library refused)")
        media_library.register_media(db, row, source="connector")
        return
    # Made by this attach's own confirm (it marks a new file ``connector``), never a file the user already had or
    # one their own upload of the same bytes made while this one was storing.
    if not (duplicate or twin) and asset.source == "connector" and asset.created_at >= row.created_at:
        into_connector_folder(db, asset, connector)


def _use_version(user_id: str, session_id: str, state: dict, photo_id: str, post_ids: Optional[list[str]]) -> tuple:
    """``(photo number, [what became of each post], the state's delta)`` (``post_replace.swap``; its own DB session)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.chat_attachments import post_replace

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        number, done = post_replace.swap(db, user, session_id, state, photo_id, post_ids)
        return number, done, post_replace.swapped_delta(state, photo_id, done)
    finally:
        db.close()


def version_line(number: int, done: list) -> str:
    """What a photo put in place of another version came to, post by post."""
    from app.services.chat_attachments import post_replace as pr

    def posts(numbers: list) -> str:
        return f"post{'s' if len(numbers) != 1 else ''} {', '.join(str(n) for n in numbers)}"

    by: dict[str, list] = {}
    for d in done:
        if d.number:
            by.setdefault("swapped" if d.swaps else d.code or "", []).append(d.number)
    lines = []
    if by.get("swapped"):
        lines.append(f"Put photo {number} in place of the other version on {posts(by['swapped'])}.")
    if by.get(pr.ALREADY):
        lines.append(f"Photo {number} is already on {posts(by[pr.ALREADY])}.")
    if by.get(pr.NO_VERSION):
        one = len(by[pr.NO_VERSION]) == 1
        lines.append(f"{posts(by[pr.NO_VERSION]).capitalize()} {'holds' if one else 'hold'} no other version of it.")
    if by.get(pr.POST_CLOSED):
        one = len(by[pr.POST_CLOSED]) == 1
        lines.append(f"{posts(by[pr.POST_CLOSED]).capitalize()} went out, so {'its' if one else 'their'} image stays.")
    other = [n for code, ns in by.items() if code not in ("swapped", pr.ALREADY, pr.NO_VERSION, pr.POST_CLOSED) for n in ns]
    if other:
        lines.append(f"{posts(other).capitalize()} couldn't take it right now.")
    return " ".join(lines) or f"No post here holds another version of photo {number}."


async def _run_use_version(ctx: Any, action: MediaAction, made: dict) -> AsyncIterator[ActionResult]:
    """A chat photo in place of another version of its image on board posts, no draw."""
    from app.agents.graph.pipeline import media_undo
    from app.agents.graph.pipeline.photo_notes import live_entries
    from app.services.chat_attachments.attach import AttachRefused

    state = ctx.state
    refs = [*action.targets, *([action.target] if action.target.strip() else [])]
    post_ids: Optional[list[str]] = None
    if refs:
        targets = await resolve(state, refs, made, on_board=True)
        if targets.code or not targets.board:
            yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
            return
        post_ids = list(dict.fromkeys(targets.board))
    entry = next((e for e in live_entries(state) if e["n"] == action.photo), None)
    if entry is None:
        yield ActionResult(ok=False, noop=True, text=await _said(state, f"There's no photo {action.photo} in this chat."),
                           code="no_such_photo")
        return
    before = await media_undo.snapshot(state)
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    try:
        number, done, delta = await asyncio.to_thread(
            _use_version, str(state.get("_user_id")), str(state.get("_session_id")), snapshot, str(entry["id"]), post_ids)
    except AttachRefused as refused:
        yield ActionResult(ok=False, noop=True, text=await _said(state, refused.message), code=refused.code)
        return
    for key, value in delta.items():
        state[key] = value
    if before is not None and (after := await media_undo.snapshot(state)) is not None:
        media_undo.record(state, before, after)
    swapped = [d for d in done if d.swaps]
    logger.info("[GRAPH:v2] media use_version photo %s: %d of %d posts", number, len(swapped), len(done))
    yield ActionResult(ok=bool(swapped), noop=True, text=await _said(state, version_line(number, done)),
                       code="" if swapped else next((d.code for d in done if d.code), "no_version"))


async def run_media(ctx: Any, action: MediaAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    state = ctx.state
    if action.op == "use_version":
        async for item in _run_use_version(ctx, action, made):
            yield item
        return
    targets = await resolve(state, [action.target], made, on_board=True)
    if targets.code or len(targets.board) != 1:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code=targets.code or "not_found")
        return
    post_id = targets.board[0]
    post = next((p for p in state.get("posts") or [] if str(p.get("id")) == post_id), None)
    if post is None:
        yield ActionResult(ok=False, noop=True, text=NOT_FOUND_LINE, code="not_found")
        return
    if action.op == "attach_url":
        snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)
        from app.agents.graph.pipeline.post_media import no_later_parts_line

        part = max(1, action.part)
        url, source, missing, connector = await _connector_url(ctx, action.url.strip())
        if missing:
            yield ActionResult(ok=False, noop=True, text=await _said(state, missing), code="not_found")
            return
        added, card_id, created, refusal = await asyncio.to_thread(
            _attach_url, str(state.get("_user_id")), snapshot, post, url, action.alt, part, source, connector)
        if added:
            _bump_media(state, post_id, card_id, created)
        elif created and card_id:  # the shadow made for it stays the card's
            state["posts"] = [{**p, "db_post_id": card_id} if isinstance(p, dict) and str(p.get("id")) == post_id
                              else p for p in state.get("posts") or []]
        logger.info("[GRAPH:v2] media attach_url onto %s: added=%s", post_id, added)
        where = f"part {part} of {_where(state, post_id)}" if part > 1 else _where(state, post_id)
        later = no_later_parts_line(state, post, part) if added else ""
        what = f"the {connector} file" if connector else "the connector's file" if source == "connector" \
            else "the file from your link"
        if not added and source == "connector" and refusal:
            from app.agents.graph.agent_v2.library_save_file import file_label

            refusal = f"{file_label(connector, url=url)} wasn't added: {refusal}"
        text = f"Added {what} to {where}.{f' {later}' if later else ''}" if added else refusal
        yield ActionResult(ok=added, noop=True, text=await _said(state, text), code="" if added else "refused")
        return
    async for item in _save_to_library(ctx, action, post_id):
        yield item


async def _save_to_library(ctx: Any, action: MediaAction, post_id: str) -> AsyncIterator[ActionResult]:
    from app.agents.graph.pipeline import post_media
    from app.agents.tools.account_data import AccountDataError, chat_caller, run_op

    state = ctx.state
    await post_media.load(state)
    held = [str(m.get("id")) for m in post_media.stashed(state).get(post_id) or []]
    wanted = [str(m).strip() for m in action.media if str(m).strip()] or held
    where = _where(state, post_id)
    if not wanted:
        yield ActionResult(ok=False, noop=True, text=await _said(state, NO_MEDIA_LINE), code="no_media")
        return
    if any(m not in held for m in wanted):
        yield ActionResult(ok=False, noop=True, text=await _said(state, NOT_ON_POST_LINE), code="not_on_post")
        return
    caller = chat_caller(state)
    saved, lines = 0, []
    for media_id in wanted:
        try:
            await run_op("save_media_to_library", caller, media_id=media_id)
            saved += 1
        except AccountDataError as exc:
            lines.append(exc.message if exc.code == "media_library_full" else SAVE_FAILED_LINE)
            if exc.code == "media_library_full":
                break
    logger.info("[GRAPH:v2] media save_to_library from %s: %d of %d", post_id, saved, len(wanted))
    if saved:
        lines.insert(0, f"Saved {'the file' if saved == 1 else f'{saved} files'} from {where} to your media library.")
    yield ActionResult(ok=bool(saved) and saved == len(wanted), noop=True,
                       text=await _said(state, " ".join(dict.fromkeys(lines))), code="" if saved else "refused")


async def run_default_account(ctx: Any, action: ManageAction) -> AsyncIterator[ActionResult]:
    """``set_default_account``'s body for the account the action names, or ``clear`` for "none"."""
    from app.agents.graph.agent_v2.account_reads import pick_account
    from app.agents.tools.account_data import AccountDataError, chat_caller, run_op

    state = ctx.state
    wanted = action.account.strip()
    clear = wanted.lower() == "none"
    # Only an id of the user's; empty never falls back to the chat's account here.
    connection = pick_account(state, wanted)[0] if wanted and not clear else None
    if not clear and connection is None:
        yield ActionResult(ok=False, noop=True, text=await _said(state, "Which account should be the default?"),
                           code="needs_account")
        return
    try:
        body = await run_op("set_default_account", chat_caller(state), connection_id=connection, clear=clear)
    except AccountDataError as exc:
        yield ActionResult(ok=False, noop=True, text=await _said(state, exc.message), code=exc.code)
        return
    chosen = (body.get("default_account") or {}).get("label")
    text = (f"Your default account is now {chosen}: AI apps and the API use it when you name no account."
            if chosen else "Your default account is cleared: AI apps and the API ask which account when you name "
            "none.")
    yield ActionResult(ok=True, noop=True, text=await _said(state, text))


def _label(state: Any, connection_id: str) -> str:
    from app.agents.graph.agent_v2.tools import _account_names

    return _account_names(state).get(str(connection_id), "the account")


def _new_line(new: Any) -> str:
    counts = {k: v for k, v in (new or {}).items() if isinstance(v, int) and v} if isinstance(new, dict) else {}
    if not counts:
        return "nothing new"
    return ", ".join(f"{v} new {_ONE.get(k, k) if v == 1 else k}".replace("_", " ") for k, v in counts.items())


#: A refresh's ``new`` streams (``import_runs_ops``) by their one-item word: "1 new reply", never "1 new replies".
_ONE = {"posts": "post", "replies": "reply", "received_replies": "received_reply"}


def short_line(what: str, price: Any, left: Any) -> str:
    """A paid act (``what``) the credits do not cover: its price, what is left and the Buy credits link."""
    from app.services.turn_credits import buy_link

    cost, balance = float(price or 1), float(left or 0)
    return (f"{what} needs {cost:g} credit{'s' if cost != 1 else ''} and you have {balance:g}."
            f"\n\n{buy_link(cost, balance)}")


def _unpaid(charge: float, left: Any) -> bool:
    """The balance known cannot pay ``charge``: its yes is never asked."""
    return isinstance(left, (int, float)) and left < charge


def refresh_line(result: dict, name: str) -> str:
    """What a refresh did, said to the user from its result (``account_data.refresh_channel``'s codes)."""
    error = result.get("error")
    if error == "credit_limit":
        return short_line(f"A refresh of {name}", result.get("price"), result.get("credits_available"))
    if error == "reconnect":
        return f"{name} needs to be reconnected before it can be refreshed (ask me for the link)."
    if error == "refresh_not_supported":
        return f"Postory keeps no data for {name}, so there is nothing to refresh."
    if error == "provider_busy":
        return sold(
            "The data provider is busy right now; ask me again in a few minutes.",
            "X is limiting this server's reads right now (HTTP 429); ask me again in a few minutes.",
        )
    if error == "refresh_active":
        return f"{name} is being rebuilt right now; ask me again in a few minutes."
    if error:
        return f"{name} couldn't be refreshed now."
    status = result.get("status")
    if status == "cached":
        return f"{name} was refreshed under an hour ago, so its data is current."
    if status == "running":
        return (f"The refresh of {name} is still running: it costs 1 credit when it lands, nothing if it fails. "
                "Ask me in a minute what it brought.")
    if status == "failed":
        return f"The refresh of {name} didn't work."
    return f"Refreshed {name}: {_new_line(result.get('new'))}; {_cost(result)}."


def _cost(body: dict) -> str:
    charged = float(body.get("credits_charged") or 0)
    return f"{charged:g} credit{'s' if charged != 1 else ''} charged" if charged else "nothing charged"


def cancel_line(run: dict, already_finished: bool) -> str:
    """What a cancel came to, said from the run's own state after it (``get_import_run``'s body)."""
    from app.services.x_data import runs

    status = str(run.get("status") or "")
    if status in runs.ACTIVE_STATUSES:
        return CANCEL_REQUESTED_LINE
    brought = f"it brought {_new_line(run.get('new'))}; {_cost(run)}."
    if status == "cancelled":
        return f"The refresh is stopped: {brought}"
    if status == "failed":
        return f"The refresh didn't work, so there was nothing to stop: {brought}"
    if already_finished:
        return f"That refresh had already finished, so there was nothing to stop: {brought}"
    return f"The refresh finished before it could stop: {brought}"


async def run_data(ctx: Any, action: DataAction, made: dict) -> AsyncIterator[Union[Event, ActionResult]]:
    from app.agents.tools.account_data import AccountDataError, chat_caller, run_op

    state = ctx.state
    caller = chat_caller(state)
    if action.op == "auto_update":
        yield ActionResult(ok=True, noop=True, text=await _said(state, AUTO_UPDATE_LINE))
        return
    if action.op == "rebuild_profile":
        async for item in _rebuild_profile(ctx, action, caller):
            yield item
        return
    if action.op == "cancel_refresh":
        run_id, finished, body = action.run_id.strip(), False, None
        try:
            body = await run_op("cancel_import", caller, run_id=run_id)
        except AccountDataError as exc:
            if exc.code != "already_finished":
                yield ActionResult(ok=False, noop=True, text=await _said(state, exc.message), code=exc.code)
                return
            finished = True
        try:  # the run's own state after the cancel: what it brought and charged, never the cancel's word alone
            body = await run_op("get_import_run", caller, run_id=run_id)
        except AccountDataError as exc:
            if body is None:
                yield ActionResult(ok=False, noop=True, text=await _said(state, exc.message), code=exc.code)
                return
        yield ActionResult(ok=not finished, noop=True, text=await _said(state, cancel_line(body, finished)),
                           code="already_finished" if finished else "")
        return
    async for item in _refresh(ctx, action, caller):
        yield item


def _session_id(ctx: Any) -> str:
    return str(getattr(getattr(ctx, "session", None), "id", "") or "")


def _previous_user_invocation(ctx: Any) -> Optional[str]:
    """The invocation of the user's last message before this turn (the session's events, never their words)."""
    current = getattr(ctx, "invocation_id", None)
    for event in reversed(getattr(getattr(ctx, "session", None), "events", None) or []):
        if getattr(event, "author", None) == "user" and getattr(event, "invocation_id", None) != current:
            return getattr(event, "invocation_id", None)
    return None


def _live_offers(ctx: Any) -> tuple[dict, Optional[str]]:
    """``(this chat's offers still alive, the previous user turn)``: an offer told this turn or on the user's
    previous one lives; an older or foreign one has expired at the turn boundary (module docstring)."""
    stored = ctx.state.get(OFFER_KEY)
    current, previous = getattr(ctx, "invocation_id", None), _previous_user_invocation(ctx)
    live = {str(conn): offer for conn, offer in (stored.items() if isinstance(stored, dict) else ())
            if isinstance(offer, dict) and offer.get("session") == _session_id(ctx)
            and offer.get("invocation") and offer.get("invocation") in (current, previous)}
    return live, previous


def offered_last_turn(state: Any) -> bool:
    """The chat's last turn priced a refresh or a rebuild and waits for the user's yes: the send's
    credit gate lets the answer in under a message's price (``sessions.chat``)."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    turn, offers = state.get(TURN_RECORD_KEY), state.get(OFFER_KEY)
    task = turn.get("task_id") if isinstance(turn, dict) else None
    return bool(task) and any(isinstance(o, dict) and o.get("turn") == task
                              for o in (offers.values() if isinstance(offers, dict) else ()))


def take_offer(ctx: Any, connection_id: str) -> Optional[dict]:
    """This chat's offer for ``connection_id`` told on the user's previous turn, spent now; every other
    account's offer stays theirs, and expired ones leave the state (module docstring)."""
    live, previous = _live_offers(ctx)
    offer = live.get(connection_id)
    usable = offer is not None and offer.get("invocation") == previous and float(offer.get("charge") or 0) > 0
    if usable:
        live.pop(connection_id)
    ctx.state[OFFER_KEY] = live
    return offer if usable else None


def _leave_offer(ctx: Any, key: str, charge: float) -> None:
    """An offer of ``charge`` under ``key`` for the user's yes next turn; the other live offers stay."""
    from app.agents.shared.constants import TURN_RECORD_KEY

    live, _ = _live_offers(ctx)
    turn = ctx.state.get(TURN_RECORD_KEY)
    ctx.state[OFFER_KEY] = {**live, key: {"session": _session_id(ctx), "charge": charge,
                                          "turn": turn.get("task_id") if isinstance(turn, dict) else None,
                                          "invocation": getattr(ctx, "invocation_id", None)}}


def _agreed(offer: Optional[dict], confirmed: Optional[float], charge: float) -> bool:
    """The user's yes (``confirmed_price``, the model's reading of it) to the price told, and no more now."""
    return (offer is not None and confirmed is not None and float(confirmed) == float(offer["charge"])
            and charge <= float(offer["charge"]))


async def _quote(ctx: Any, connection_id: str, name: str, charge: float, left: Any) -> ActionResult:
    """The price told the user, and the offer it leaves for their yes on this account (module docstring); a
    price the balance cannot pay is refused, no yes asked."""
    if _unpaid(charge, left):
        text = short_line(f"A refresh of {name}", charge, left)
        return ActionResult(ok=False, noop=True, text=await _said(ctx.state, text), code="credit_limit")
    _leave_offer(ctx, connection_id, charge)
    have = f" (you have {left:g})" if isinstance(left, (int, float)) else ""
    text = (f"A refresh of {name} fetches its latest posts, numbers and comments for {charge:g} credit"
            f"{'s' if charge != 1 else ''}{have}. Say yes and I'll refresh it.")
    return ActionResult(ok=False, noop=True, text=await _said(ctx.state, text), code="needs_yes")


async def _refresh(ctx: Any, action: DataAction, caller: Any) -> AsyncIterator[ActionResult]:
    """A refresh: free at once from the cache; paid only on the yes to the price told (module docstring)."""
    from app.agents.graph.agent_v2.account_reads import pick_account
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.tools.account_data import AccountDataError, refresh_channel, run_op
    from app.mcp.common import ARCHIVE_PLATFORMS

    state = ctx.state
    connection, refused = pick_account(state, action.account, tuple(ARCHIVE_PLATFORMS))
    if refused or not connection:
        text = (refused or {}).get("message") or "Which account should I refresh?"
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code="needs_account")
        return
    name = _label(state, connection)
    offer = take_offer(ctx, connection)
    try:
        quote = await run_op("preflight_import", caller, connection_id=connection)
    except AccountDataError as exc:
        yield ActionResult(ok=False, noop=True, text=await _said(state, exc.message), code=exc.code)
        return
    charge = float(quote.get("charge_now") or 0)
    confirmed = action.confirmed_price
    if charge > 0:
        if not _agreed(offer, confirmed, charge):
            logger.info("[GRAPH:v2] data refresh %s: priced %g (offer %s, confirmed %s)", connection, charge,
                        offer and offer.get("charge"), confirmed)
            yield await _quote(ctx, connection, name, charge, quote.get("credits_available"))
            return
        max_charge = float(offer["charge"])
    else:
        max_charge = 0.0  # a free read of the cache; a run that would charge is quoted first
    account = next(({"account_id": connection, "platform": a.get("platform"), "username": a.get("username")}
                     for a in connected_accounts(state) if str(a.get("id")) == connection), None)
    result = await refresh_channel(state, connection, account, max_charge=max_charge)
    if result.get("error") == "price_not_confirmed":
        yield await _quote(ctx, connection, name, float(result.get("price") or 0), quote.get("credits_available"))
        return
    logger.info("[GRAPH:v2] data refresh %s: %s %s (max %g)", connection, result.get("status"),
                result.get("error") or "", max_charge)
    ok = not result.get("error") and result.get("status") != "failed"
    yield ActionResult(ok=ok, noop=True, text=await _said(state, refresh_line(result, name)),
                       code="" if ok else str(result.get("error") or "failed"))


#: ``refresh_voice_profile``'s refusal codes, said to the user (its own words address an AI app).
VOICE_REFUSALS = {
    "voice_needs_posts": "{name} doesn't have enough posts in Postory yet for a writing profile; a refresh of its "
                         "data brings its latest posts.",
    "import_active": "{name}'s data is refreshing right now; ask me again in a minute.",
    "reconnect_required": "{name} needs to be reconnected before its writing profile can be rebuilt (ask me for "
                          "the link).",
}
#: What a rebuild replaces and keeps (``voice_refresh_ops._replaces``, said to the user).
VOICE_REPLACES_LINE = ("It writes the automatic writing profile and bio again from its newest posts; what you wrote "
                       "yourself, your instructions and saved posts stay.")
VOICE_FAILED_LINE = "The writing profile of {name} couldn't be rebuilt now."


def voice_line(body: dict, name: str) -> str:
    """What the rebuild came to, from its run (``voice_refresh_ops._run_body``)."""
    status = str(body.get("status") or "")
    if body.get("joined") or body.get("replayed"):
        return f"A rebuild of {name}'s writing profile was already running; nothing more was charged."
    if status == "completed":
        return f"Rebuilt the writing profile of {name}: {_cost(body)}."
    if status in ("failed", "cancelled", "partial"):
        return f"The writing profile of {name} couldn't be built this time."
    return (f"The writing profile of {name} is being rebuilt: 1 credit, charged only if it's built. Ask me in a "
            "minute how it went.")


async def _rebuild_profile(ctx: Any, action: DataAction, caller: Any) -> AsyncIterator[ActionResult]:
    """The writing profile rebuilt only on the yes to the price told (module docstring)."""
    from app.agents.graph.agent_v2.account_reads import pick_account
    from app.agents.tools.account_data import AccountDataError, run_op
    from app.mcp.common import ARCHIVE_PLATFORMS

    state = ctx.state
    connection, refused = pick_account(state, action.account, tuple(ARCHIVE_PLATFORMS))
    if refused or not connection:
        text = (refused or {}).get("message") or "Which account's writing profile should I rebuild?"
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code="needs_account")
        return
    name = _label(state, connection)
    key = f"voice:{connection}"
    offer = take_offer(ctx, key)

    def refusal(exc: AccountDataError) -> str:
        if exc.code == "credit_limit":
            return short_line(f"Rebuilding the writing profile of {name}", exc.fields.get("credits_needed"),
                              exc.fields.get("credits_available"))
        return VOICE_REFUSALS.get(exc.code, VOICE_FAILED_LINE).format(name=name)

    try:
        quote = await run_op("refresh_voice_profile", caller, connection_id=connection)
    except AccountDataError as exc:
        yield ActionResult(ok=False, noop=True, text=await _said(state, refusal(exc)), code=exc.code)
        return
    if quote.get("status") == "running":  # a start now would only join it
        yield ActionResult(ok=True, noop=True, text=await _said(state, voice_line({"joined": True}, name)))
        return
    charge = float(quote.get("price_credits") or 0)
    left = quote.get("balance_credits")
    if charge > 0 and _unpaid(charge, left):
        text = short_line(f"Rebuilding the writing profile of {name}", charge, left)
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code="credit_limit")
        return
    if not _agreed(offer, action.confirmed_price, charge):
        logger.info("[GRAPH:v2] voice rebuild %s: priced %g (offer %s, confirmed %s)", connection, charge,
                    offer and offer.get("charge"), action.confirmed_price)
        _leave_offer(ctx, key, charge)
        have = f" (you have {left:g})" if isinstance(left, (int, float)) else ""
        text = (f"Rebuilding the writing profile of {name} costs {charge:g} credit{'s' if charge != 1 else ''}"
                f"{have}. {VOICE_REPLACES_LINE} Say yes and I'll rebuild it.")
        yield ActionResult(ok=False, noop=True, text=await _said(state, text), code="needs_yes")
        return
    try:
        body = await run_op("refresh_voice_profile", caller, connection_id=connection,
                            confirmation_token=quote["confirmation_token"])
    except AccountDataError as exc:
        yield ActionResult(ok=False, noop=True, text=await _said(state, refusal(exc)), code=exc.code)
        return
    logger.info("[GRAPH:v2] voice rebuild %s: run %s %s", connection, body.get("run_id"), body.get("status"))
    ok = body.get("status") not in ("failed", "cancelled", "partial")
    yield ActionResult(ok=ok, noop=True, text=await _said(state, voice_line(body, name)),
                       code="" if ok else "failed")


__all__ = ["AUTO_UPDATE_LINE", "CANCEL_REQUESTED_LINE", "OFFER_KEY", "cancel_line", "refresh_line", "run_data",
           "run_default_account", "run_media", "take_offer", "voice_line"]
