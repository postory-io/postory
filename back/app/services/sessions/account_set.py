"""A chat's accounts: each post owns its own; "Write for" is the default for new posts.

A Studio post goes to its own accounts — its main account (``social_connection_id``), each ``target`` mark of
its ``per_connection_settings`` and ``accounts_set`` — and only a change to that post changes them (its card
picker, its editor dialog, the agent's ``schedule set_accounts`` on it, MCP ``update_draft``, API v1 drafts).
The chat's "Write for" (``accounts.chat_account_ids``: the main one first, at most
:data:`~accounts.MAX_CHAT_ACCOUNTS`) is only the default a NEW post is written for; changing it
(:func:`set_default`: "Write for", a send carrying the composer's pick, the agent's ``accounts`` action) writes
the chat's keys alone and never moves a post. What the chat shows (the Plan tab, the agent's calendar context,
its prompt) is derived: the default and every account the board's posts go to (:func:`posts_account_ids`).

A post that has no accounts of its own reads the chat's main one (``studio_drafts.card_connection_id``), or in
a chat never touched the account it was written for (:func:`legacy_main`) and the chat's others
(:func:`legacy_chat_accounts`). So before any default is written, every such post — on the board and in
``archived_posts`` (History restores them as they are) — is pinned to exactly what it reads then
(:func:`pin_board`), and the chat takes :data:`SET_VERSION_KEY`; a post that reads no account is pinned to none
(``accounts_cleared``), so a later default never fills it. Every new post is stamped the same way when it is
made (:func:`stamp`). An AI app's chat (``drafts_only``) is never changed here.

"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional

from app.models.user import User

logger = logging.getLogger(__name__)

#: The chat's board was pinned once (:func:`pin_board`): ``legacy_main`` / ``legacy_chat_accounts`` no longer read.
SET_VERSION_KEY = "_account_set_v"

#: Refusal codes (the routes' 409 ``code``, the agent's result codes).
LAST_ACCOUNT = "last_account"
TOO_MANY = "too_many_accounts"
NOT_FOUND = "account_not_found"
NOT_AVAILABLE = "network_not_available"
DRAFTS_ONLY = "drafts_only"


class SetRefused(Exception):
    """A default change that cannot run: ``code`` for the client, ``message`` for the user."""

    def __init__(self, code: str, message: str, **fields: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields


@dataclass
class DefaultChange:
    """What :func:`set_default` did: the default before and after."""

    before: list[str]
    ids: list[str]

    @property
    def added(self) -> list[str]:
        return [i for i in self.ids if i not in self.before]

    @property
    def removed(self) -> list[str]:
        return [i for i in self.before if i not in self.ids]

    @property
    def changed(self) -> bool:
        return self.ids != self.before


def drafts_only(state: Mapping[str, Any]) -> bool:
    """An AI app's chat (``generate_post``): its accounts are never changed here."""
    from app.services.studio_placement import MCP_ORIGIN, STUDIO_ORIGIN_KEY

    return state.get(STUDIO_ORIGIN_KEY) == MCP_ORIGIN


def legacy_main(state: Mapping[str, Any], post: Mapping[str, Any]) -> Optional[str]:
    """The account a post on no account of its own was written for, in a chat never pinned (a post
    written for Threads in a chat whose main account is now Instagram stays Threads): the user's first account on
    its ``content_platform`` when the chat's main one is on another network. None once the chat is pinned (every
    post then carries its main account) or when the chat's main one stands."""
    from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY, load_connected_accounts
    from app.agents.shared.networks import canonical_platform

    if state.get(SET_VERSION_KEY) or post.get("social_connection_id") or not state.get("social_connection_id"):
        return None
    network = canonical_platform(post.get("content_platform"))
    if not network or canonical_platform(state.get("social_connection_platform")) == network:
        return None
    accounts = state.get(CONNECTED_ACCOUNTS_KEY)
    if not isinstance(accounts, list):
        try:
            accounts = load_connected_accounts(state.get("_user_id")) if state.get("_user_id") else []
        except Exception:
            logger.exception("[ACCOUNT_SET] connected accounts read failed for a legacy post")
            accounts = []
    return next((str(a["id"]) for a in accounts
                 if a.get("id") and canonical_platform(a.get("platform")) == network), None)


def legacy_chat_accounts(state: Mapping[str, Any], post: Mapping[str, Any]) -> list[str]:
    """A card no one chose accounts for (made before ``accounts_set``, no mark), on the chat's main account, in a
    chat never pinned: the chat's other accounts, which an edit re-adapts its versions for, as it did before.
    [] once pinned (:func:`stamp` wrote them out as marks)."""
    from app.agents.tools.post_limits import main_account_id
    from app.services.sessions.accounts import chat_account_ids
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, ACCOUNTS_SET_KEY

    if state.get(SET_VERSION_KEY) or post.get(ACCOUNTS_SET_KEY) or post.get(ACCOUNTS_CLEARED_KEY):
        return []
    if _marked(post):
        return []
    chat = chat_account_ids(state)
    return chat[1:] if len(chat) > 1 and main_account_id(state, post) == chat[0] else []


def _marked(post: Mapping[str, Any]) -> list[str]:
    return [str(cid) for cid, e in (post.get("per_connection_settings") or {}).items()
            if isinstance(e, Mapping) and e.get("target") is True]


def stamp(state: Mapping[str, Any], post: Any) -> Any:
    """``post`` with the accounts it reads now written out as its own (module docstring): its main account (its
    own, else :func:`legacy_main`, else the chat's main), the chat's others it reads (:func:`legacy_chat_accounts`)
    as ``target`` marks, ``accounts_set``; a post that reads no main account but has marks takes the first as its
    main; one that reads none at all is ``accounts_cleared``. A post already explicit, or an AI app's chat's, comes
    back as it is."""
    from app.agents.tools.post_limits import main_account_id
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY, ACCOUNTS_SET_KEY

    if not isinstance(post, Mapping) or post.get(ACCOUNTS_CLEARED_KEY) or drafts_only(state):
        return post
    extra = legacy_chat_accounts(state, post)
    if post.get("social_connection_id") and not extra:
        return post
    main = main_account_id(state, post) or None
    settings = {k: dict(v) if isinstance(v, Mapping) else v for k, v in (post.get("per_connection_settings") or {}).items()}
    marked = _marked(post)
    if main is None and not marked:
        return {**post, "social_connection_id": None, ACCOUNTS_CLEARED_KEY: True}
    if main is None:
        main_id = marked[0]
        settings[main_id] = {k: v for k, v in settings[main_id].items() if k != "target"}
    else:
        main_id = str(main)
    for cid in extra:
        if cid != main_id:
            settings[cid] = {**(settings.get(cid) or {}), "target": True}
    out = {**post, "social_connection_id": main_id}
    if settings != (post.get("per_connection_settings") or {}):
        out["per_connection_settings"] = settings
    if extra or main is None:
        out[ACCOUNTS_SET_KEY] = True
    return out


def off_gone_main(post: Mapping[str, Any], live: Iterable[str]) -> dict[str, Any]:
    """``post`` without its own main account, which was disconnected: left with none it would read the chat's main
    one, a move. Its first other ``target`` mark among ``live`` (the user's accounts) becomes
    its main one, its other marks as they were; with none it is cleared, as a card's last untick
    (``card_edit.tick_accounts``). "First" is by id, the order JSONB keeps and its saved draft reads
    (``post_variants.draft_main``). Versions and settings stay."""
    from app.services.sessions.card_edit import sync_primary_settings, tick_accounts
    from app.services.studio_drafts import MAIN_GONE_KEY

    gone = str(post.get("social_connection_id"))
    out = {**post, "social_connection_id": None,
           "per_connection_settings": {k: dict(v) for k, v in (post.get("per_connection_settings") or {}).items()
                                       if isinstance(v, Mapping)}}
    marked = sorted(cid for cid in _marked(post) if cid != gone)
    main = next((cid for cid in marked if cid in set(live)), None)
    tick_accounts(out, [main, *(cid for cid in marked if cid != main)] if main else [])
    if main:
        sync_primary_settings(out, set())
    else:
        out[MAIN_GONE_KEY] = True
    return out


def pin_board(state: Any) -> bool:
    """Every post on the board and in ``archived_posts`` stamped (:func:`stamp`) against ``state`` as it is now —
    before a new default is written — and the chat marked :data:`SET_VERSION_KEY`. ``state`` is written in place;
    True when a post changed. An AI app's chat: nothing."""
    if drafts_only(state):
        return False
    changed = False
    for key in ("posts", "archived_posts"):
        before = list(state.get(key) or [])
        after = [stamp(state, p) for p in before]
        if any(a is not b for a, b in zip(after, before)):
            state[key] = after
            changed = True
    state[SET_VERSION_KEY] = 1
    if changed:
        logger.info("[ACCOUNT_SET] board pinned before a default change")
    return changed


def pin_delta(state: Mapping[str, Any]) -> dict[str, Any]:
    """The state keys :func:`pin_board` writes for ``state`` (never written itself): {} when nothing to pin."""
    if drafts_only(state) or state.get(SET_VERSION_KEY) and not _unpinned(state):
        return {}
    work = {**dict(state), "posts": list(state.get("posts") or []),
            "archived_posts": list(state.get("archived_posts") or [])}
    changed = pin_board(work)
    out: dict[str, Any] = {} if state.get(SET_VERSION_KEY) else {SET_VERSION_KEY: 1}
    if changed:
        out.update(posts=work["posts"], archived_posts=work["archived_posts"])
    return out


def _unpinned(state: Mapping[str, Any]) -> bool:
    return any(stamp(state, p) is not p for key in ("posts", "archived_posts") for p in state.get(key) or [])


def _write_chat(db, user: User, state: Any, ids: list[str]) -> list[str]:
    """The chat's account keys for ``ids`` (the main one first); the ids it holds."""
    from app.services.session_connection_state import build_social_connection_state
    from app.services.sessions.accounts import accounts_state, primary_fields, resolve_accounts

    rows = resolve_accounts(db, user, ids)
    state.update(primary_fields(rows[0] if rows else None))
    state["_social_connection_data"] = build_social_connection_state(db, rows[0], user) if rows else None
    state.update(accounts_state(db, user, rows))
    return [str(r.id) for r in rows]


def _wanted(current: list[str], ids: Optional[Iterable[Any]], add: Iterable[Any], remove: Iterable[Any]) -> list[str]:
    if ids is not None:
        return list(dict.fromkeys(str(i) for i in ids if i))
    gone = {str(i) for i in remove or []}
    out = [i for i in current if i not in gone]
    return list(dict.fromkeys([*out, *(str(i) for i in add or [] if i and str(i) not in gone)]))


def set_default(db, user: User, state: Any, *, ids: Optional[Iterable[Any]] = None,
                add: Iterable[Any] = (), remove: Iterable[Any] = ()) -> DefaultChange:
    """The chat's default accounts set to ``ids`` (the main one first), or changed by ``add`` / ``remove`` (a delta
    on the default as the server holds it), in ``state`` (written in place; the caller saves it): the board pinned
    first (:func:`pin_board`), then the chat's keys; no post moves. Removing the main account makes the first one
    left the main one. Raises :class:`SetRefused`: no account left, past the cap, an account not the user's, a
    network they may not use, an AI app's chat."""
    from app.services.sessions.accounts import MAX_CHAT_ACCOUNTS, chat_account_ids, require_accounts_open, \
        resolve_accounts

    if drafts_only(state):
        raise SetRefused(DRAFTS_ONLY, "An AI app started this chat, so its accounts can't change here.")
    current = chat_account_ids(state)
    wanted = _wanted(current, ids, add, remove)
    if not wanted:
        raise SetRefused(LAST_ACCOUNT, "A chat needs at least one account.")
    if len(wanted) > MAX_CHAT_ACCOUNTS:
        raise SetRefused(TOO_MANY, f"A chat writes for at most {MAX_CHAT_ACCOUNTS} accounts.",
                         max=MAX_CHAT_ACCOUNTS, count=len(wanted))
    rows = resolve_accounts(db, user, wanted)
    if len(rows) != len(wanted):
        raise SetRefused(NOT_FOUND, "One of those accounts isn't connected anymore.",
                         connection_ids=[i for i in wanted if i not in {str(r.id) for r in rows}])
    try:
        require_accounts_open(user, rows)
    except Exception as exc:  # CodedHTTPException 403
        raise SetRefused(NOT_AVAILABLE, "That network is not available to this account yet.") from exc
    pin_board(state)
    if wanted != current:
        _write_chat(db, user, state, wanted)
    logger.info("[ACCOUNT_SET] default %s -> %s", current, wanted)
    return DefaultChange(before=current, ids=wanted)


def posts_account_ids(state: Mapping[str, Any]) -> list[str]:
    """Every account the board's posts go to (each one's main account and ticked ones), in board order."""
    from app.services.sessions.card_change import _accounts_of

    return list(dict.fromkeys(a for p in state.get("posts") or [] if isinstance(p, Mapping)
                              for a in _accounts_of(state, p)))


def shown_account_ids(state: Mapping[str, Any]) -> list[str]:
    """What the chat shows (the Plan tab, the agent's calendar context): the default, then the posts' accounts."""
    from app.services.sessions.accounts import chat_account_ids

    return list(dict.fromkeys([*chat_account_ids(state), *posts_account_ids(state)]))


def on_response(posts: list, state: Mapping[str, Any]) -> list:
    """The response's board posts (``SessionPost``) with each one's main account written out (its own, else the
    one the card reads: ``studio_drafts.card_connection_id``), so the client computes none."""
    from app.services.studio_drafts import card_connection_id

    raw = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, Mapping)}
    legacy = [p for p in posts if not p.social_connection_id and not p.accounts_cleared]
    if legacy and not state.get(SET_VERSION_KEY) and state.get("_user_id"):
        from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY, load_connected_accounts

        if not isinstance(state.get(CONNECTED_ACCOUNTS_KEY), list):
            try:  # read once for every legacy post, never kept in the state
                state = {**state, CONNECTED_ACCOUNTS_KEY: load_connected_accounts(state.get("_user_id"))}
            except Exception:
                logger.exception("[ACCOUNT_SET] connected accounts read failed for the response")
    out = []
    for post in posts:
        source = raw.get(str(post.id))
        if source is None or post.social_connection_id or post.accounts_cleared:
            out.append(post)
            continue
        main = card_connection_id(state, source)
        out.append(post.model_copy(update={"social_connection_id": str(main) if main else None}))
    return out


def next_main(db, user: User, state: Mapping[str, Any], live: Iterable[str],
              written: Optional[dict] = None) -> dict[str, Any]:
    """The state keys that make the chat's next live account its main one, its main account being disconnected, as:
    func:`set_default` drops a main one: the board pinned first, then the chat's keys (``state`` is
    never written). A post that read the gone account is on none, never on the next one: pinned against the
    gone account alone, so nothing it did not go to is ticked, then taken off it (:func:`off_gone_main`; a tick of
    its own stays). {} when the main one lives, none is left, or in an AI app's chat. ``live``: the user's
    accounts; ``written``: a caller's cache of the chat's keys by their accounts, for many chats."""
    from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY
    from app.services.sessions.accounts import IDS_KEY, MAX_CHAT_ACCOUNTS

    live = set(live)
    main, ids = state.get("social_connection_id"), state.get(IDS_KEY)
    wanted = [i for i in dict.fromkeys(ids) if isinstance(i, str) and i in live] if isinstance(ids, list) else []
    if not wanted or str(main) in live or drafts_only(state):
        return {}
    wanted = wanted[:MAX_CHAT_ACCOUNTS]
    work = {key: state.get(key) for key in (*CHAT_KEYS, CONNECTED_ACCOUNTS_KEY)}
    work.update({"_user_id": str(user.id), IDS_KEY: [str(main)] if main else []})
    boards = {key: list(state.get(key)) for key in ("posts", "archived_posts") if isinstance(state.get(key), list)}
    work.update(boards)
    pin_board(work)
    out: dict[str, Any] = {SET_VERSION_KEY: work[SET_VERSION_KEY]}
    for key, before in boards.items():
        after = [off_gone_main(p, live) if isinstance(p, Mapping) and p.get("social_connection_id")
                 and str(p["social_connection_id"]) not in live else p for p in work[key]]
        if any(a is not b for a, b in zip(after, before)):
            out[key] = after
    written = {} if written is None else written
    chat = written.get(tuple(wanted))
    if chat is None:
        chat = written[tuple(wanted)] = {}
        _write_chat(db, user, chat, wanted)
    logger.info("[ACCOUNT_SET] main %s is disconnected: default -> %s", main, wanted)
    return {**out, **chat}


def user_account_ids(db, user_id: Any) -> set[str]:
    """Every account the user has connected, but one paused past the plan's channels."""
    from app.models.social_connection import SocialConnection
    from app.services.plan_limits import paused_connection_ids

    paused = paused_connection_ids(db, user_id)
    return {str(cid) for (cid,) in db.query(SocialConnection.id).filter(SocialConnection.user_id == user_id)
            if cid not in paused}


def restore_chat(db, user: User, state: Any, ids: Iterable[Any]) -> list[str]:
    """The chat's default put back to ``ids`` (an undo of the agent's ``accounts`` action)."""
    return _write_chat(db, user, state, [str(i) for i in ids if i])


CHAT_KEYS = ("social_connection_id", "social_connection_platform", "social_connection_username",
             "social_connection_avatar_url", "_social_connection_data", "social_connection_ids",
             "_account_contexts", SET_VERSION_KEY)


__all__ = [
    "CHAT_KEYS", "DefaultChange", "LAST_ACCOUNT", "SET_VERSION_KEY", "SetRefused", "drafts_only",
    "legacy_chat_accounts", "legacy_main", "next_main", "off_gone_main", "on_response", "pin_board", "pin_delta",
    "posts_account_ids", "restore_chat", "set_default", "shown_account_ids", "stamp", "user_account_ids",
]
