"""An edit of one network's or one account's version of a post.

A post going to several accounts holds an own version per account where its text differs
(``per_connection_settings[id].parts_override``; an account without one goes out with the
shared text). The edit planner names the network (``EditOperation.network``) or, when the
user names accounts by handle, the accounts themselves (``EditOperation.connection_ids``:
"just for @anna_bsky"), and code scopes the op as the card's "Edit only for @handle" button
does:

* the named accounts get their own version — the writer edits the first one's own version,
  else the shared text, within its limit — and the shared text and every other account stay
  as they were, also when the named network is the post's main account's (delivery honours a
  main account's own version: ``post_variants.effective_post_parts``). A network that takes no
  multi-part posts goes out with part 1 of a shared thread until it has its own version; its
  edit ("make it all one post for LinkedIn") gives the writer every part, joined, and stores
  one post;
* a network named with several of the post's accounts on it gives each of them that version
  (D7); a handle narrows it to that account;
* a post going to one account only — or an op that covers every account of a post where none
  holds its own version — is edited in place: its text is its only version.

The card model replaces it.

Code accepts only ids of the user's accounts (``op_accounts.nameable_accounts``); an id that is
not theirs refuses the op. A handle on a network where the user has several accounts stands
when it is in the user's words this turn (``turn_quotes.said_handle``), a card's tab click, an
answer to the account question the last turn asked, or exactly the post's accounts there;
else the reply asks which, with the handles. An account the post does not go to yet is added
for its version (the user's one connected account on a named network, "and for Bluesky too").
An account the post already went out to keeps the text it took — the card PUT's 409
(``card_edit.card_sent_accounts``): such an op is refused, or narrowed to the accounts not yet
out, and the reply says which.

A network the post goes to no account on, with none connected or one Postory does not post to
(Mastodon), fails the op with the reason and what would give the post that version; the planner
keeps any network named (``network`` is a free name, not the registry's enum: with the enum a
Ukrainian "Mastodon" ask came back null and fell through to an edit of the whole post).

The accounts a post goes to are the card's (:func:`post_accounts`). The staged update
carries the settings, ``versions_kept`` and the accounts whose version this turn set
(``versions_set``): ``edit_versions.refresh_edited_versions`` never re-adapts those, and
re-adapts nothing when the shared text did not change. Each version set here is marked the
user's own (the post's ``own_versions``, ``sessions/post_updates.OWN_VERSIONS_KEY``), so a later
edit of the shared text keeps it too, on a saved card as well. Decided by the planner's fields,
ids and the post's and user's accounts only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from app.agents.graph.pipeline.edit_briefs import CONTENT_EDIT_OPS
from app.agents.graph.pipeline.post_accounts import Account, chat_accounts, outside_account, post_accounts
from app.agents.graph.pipeline.versions import account_profile, account_threads
from app.agents.shared.networks import canonical_platform, join_parts, network_name
from app.services.post_formats import PostFormatCard
from app.services.post_variants import CONTENT_OVERRIDE_KEY, PARTS_OVERRIDE_KEY, merge_parts_overrides, retarget_settings
from app.services.sessions.post_updates import OWN_VERSIONS_KEY, marked_own

logger = logging.getLogger(__name__)

#: A staged update whose versions this turn set itself: nothing re-adapted unless the shared
#: text changed too, and then never the accounts in :data:`VERSIONS_SET_KEY`.
VERSIONS_KEPT_KEY = "versions_kept"
#: The accounts whose own version this turn set (``edit_versions`` never re-adapts them).
VERSIONS_SET_KEY = "versions_set"
#: An op's ``failure_kind`` when the post has no version on the named network, or the reply must
#: ask which account: the reply gives the reason as guidance, never "Failed:".
NO_VERSION = "no_version"
#: An op's ``failure_kind`` when every account it names already went out (the card PUT's 409).
VERSION_SENT = "version_sent"
#: An op's ``failure_kind`` when it names an account id that is not the user's.
ACCOUNT_UNKNOWN = "account_unknown"
#: The failure kinds the reply says as guidance (``edit_finalize``), never "Failed:".
GUIDANCE_KINDS = frozenset({NO_VERSION, VERSION_SENT, ACCOUNT_UNKNOWN})
#: Ops a version scope applies to: the writer's, and a dictated text (``op="replace"``).
SCOPED_OPS = CONTENT_EDIT_OPS | {"replace"}
#: This turn's lines on whose version an edit set, and the accounts it added or left alone.
ADDED_ACCOUNTS_KEY = "_turn_added_accounts"

#: The reply's line for an op naming an account that is not the user's.
UNKNOWN_ACCOUNT_REASON = ("that account isn't one of your connected accounts, so I changed nothing — "
                          "name one of yours by its @handle.")


@dataclass(frozen=True)
class NetworkScope:
    """What one op edits: the own version of ``account_ids`` (on ``platform``)."""

    platform: str
    account_ids: list[str]
    parts: list[str]
    limit: Optional[int]
    #: Every account the post goes to, its main one first (:func:`post_accounts`).
    post_account_ids: list[str] = field(default_factory=list)
    #: Who the version is for, as the reply names it ("@anna (Bluesky)", "your X account").
    label: str = ""
    #: The shared thread's part count when ``parts`` is that thread joined for a network that takes
    #: one part (it went out with part 1 alone until now); 0 otherwise.
    joined_from: int = 0


@dataclass(frozen=True)
class ScopeRefusal:
    """Why an op edits nothing, and its ``failure_kind`` (:data:`GUIDANCE_KINDS`)."""

    reason: str
    kind: str = NO_VERSION


def _shared(post: dict) -> list[str]:
    return [p for p in post.get("parts") or [] if p and p.strip()] or [post.get("post") or ""]


def _own(post: dict, account_id: str) -> Optional[list[str]]:
    """The account's own version of ``post``: its parts, else its own text (the card's one-text version,
    ``content_override``); None when it takes the shared text. Reading the parts alone, an agent edit of the
    shared text re-adapted a Threads text typed on the card and dropped it."""
    entry = (post.get("per_connection_settings") or {}).get(str(account_id)) or {}
    parts = entry.get(PARTS_OVERRIDE_KEY)
    if isinstance(parts, list) and parts:
        return [str(p) for p in parts]
    text = entry.get(CONTENT_OVERRIDE_KEY)
    return [text] if isinstance(text, str) and text.strip() else None


def _handle_of(state: Any, account: Account) -> str:
    from app.agents.shared.connected_accounts import connected_accounts

    username = (account[2] or {}).get("username") if isinstance(account[2], dict) else None
    if not username:
        username = next((a.get("username") for a in connected_accounts(state) if str(a.get("id")) == account[0]), None)
    return f"@{str(username).lstrip('@')}" if username else ""


def account_label(state: Any, accounts: list[Account]) -> str:
    """The reply's name for ``accounts``: "@anna (Bluesky)", "@a and @b (X)", else "your X account"."""
    if not accounts:
        return ""
    names = list(dict.fromkeys(network_name(a[1]) for a in accounts))
    handles = [h for h in (_handle_of(state, a) for a in accounts) if h]
    if len(handles) == len(accounts):
        def joined(items: list[str]) -> str:
            return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"
        if len(names) == 1:
            return f"{joined(handles)} ({names[0]})"
        return joined([f"{h} ({network_name(a[1])})" for h, a in zip(handles, accounts)])
    return f"your {' and '.join(names)} account{'s' if len(accounts) > 1 else ''}"


def no_version_reason(state: Any, network: str) -> str:
    """Why the post has no ``network`` version, and what gives it one."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.networks import provider_of

    name = network_name(network)
    if provider_of(network) is None:
        return f"Postory does not post to {name}, so the post has no {name} version to change."
    if any(a.get("platform") == network for a in connected_accounts(state)):
        return (f"this post does not go to your {name} account, so it has no {name} version to change. "
                f"Add your {name} account to the post (Write for) and I will write one.")
    return (f"you have no {name} account connected, so this post has no {name} version. "
            f"Connect one on Channels, then ask again and I will write it.")


def _note(state: Any, line: str) -> None:
    state[ADDED_ACCOUNTS_KEY] = [*(state.get(ADDED_ACCOUNTS_KEY) or []), line]


def _ask_which(state: Any, network: str, handles: list[str], what: str = "this version is for") -> ScopeRefusal:
    """The "which account?" reply; the next turn may answer it with a pick (``ASKED_ACCOUNT_KEY``)."""
    from app.agents.shared.turn_quotes import PENDING_ACCOUNT_KEY, remember_asked_request

    remember_asked_request(state)
    state[PENDING_ACCOUNT_KEY] = True
    name = network_name(network)
    listed = " or ".join(f"@{h.lstrip('@')}" for h in handles if h)
    return ScopeRefusal(f"you have {len(handles)} {name} accounts — say which one {what}"
                        f"{f' ({listed})' if listed else ''}.")


def _add_account(state: Any, post: dict, network: str) -> Optional[Account | ScopeRefusal]:
    """The user's one connected ``network`` account, added to ``post`` for its version
    ("and for Bluesky too" after an X post); a question when they have several;
    None when they have none (``no_version_reason`` says how to connect one)."""
    from app.agents.shared.connected_accounts import connected_accounts

    on = [a for a in connected_accounts(state) if canonical_platform(a.get("platform")) == network]
    if len(on) > 1:
        return _ask_which(state, network, [str(a.get("username") or "") for a in on], "this post goes to")
    if not on:
        return None
    account = outside_account(state, str(on[0].get("id")))
    _note(state, f"Added your {network_name(network)} account to this post and wrote its {network_name(network)} version.")
    return account[0], network, account[2]


def account_ids_named(state: Any, ids: list[str]) -> list[str]:
    """The ids of ``connection_ids`` that are account ids: the user's, or any other id an account
    has (a UUID, ``SocialConnection.id``) — that one still refuses the op as not theirs. A value
    that is no id at all (the planner wrote prose, "none — the user named no account", split on
    its spaces) names no account, so the op is an edit of the shared text.
    Decided by the id's form, never its
    words."""
    from app.agents.graph.pipeline.op_accounts import nameable_accounts

    if not ids:
        return []
    allowed = nameable_accounts(state)
    kept = [i for i in ids if i in allowed or _is_uuid(i)]
    if len(kept) < len(ids):
        logger.info("[GRAPH:edit] connection_ids: %d value(s) that are no account id dropped", len(ids) - len(kept))
    return kept


def _is_uuid(value: str) -> bool:
    import uuid

    try:
        uuid.UUID(str(value))
    except ValueError:
        return False
    return True


def _named_accounts(state: Any, accounts: list[Account], ids: list[str]) -> list[Account] | ScopeRefusal:
    """The accounts ``connection_ids`` names (module docstring): only the user's; one of several on
    its network only when the user's words, a click, an answered question or the post settles it."""
    from app.agents.graph.pipeline.op_accounts import nameable_accounts
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.shared.constants import TURN_CONNECTION_IDS_KEY
    from app.agents.shared.turn_quotes import ASKED_ACCOUNT_KEY, said_handle

    if any(i not in nameable_accounts(state) for i in ids):
        return ScopeRefusal(UNKNOWN_ACCOUNT_REASON, ACCOUNT_UNKNOWN)
    connected = {str(a.get("id")): a for a in connected_accounts(state)}
    on_post = {a[0]: a for a in accounts}
    named = [on_post.get(i) or outside_account(state, i) for i in ids]
    clicked = {str(i) for i in state.get(TURN_CONNECTION_IDS_KEY) or [] if i}
    for network in dict.fromkeys(a[1] for a in named):
        picked = [a[0] for a in named if a[1] == network]
        users = [a for a in connected.values() if canonical_platform(a.get("platform")) == network]
        posts = [a[0] for a in accounts if a[1] == network]
        if (len(users) <= 1 or set(picked) <= clicked or state.get(ASKED_ACCOUNT_KEY)
                or all(said_handle(state, (connected.get(i) or {}).get("username")) for i in picked)
                or set(picked) == set(posts)):
            continue
        return _ask_which(state, network or "", [str((connected.get(i) or {}).get("username") or "")
                                                  for i in (posts or [str(a.get("id")) for a in users])])
    for account in named:
        if account[0] not in on_post:
            _note(state, f"Added {account_label(state, [account])} to this post for its own version.")
    return named


def sent_account_ids(state: Any, post: dict) -> dict[str, str]:
    """``{account id: "published" | "publishing" | "partial"}`` the card already went out to — the
    card PUT's own read for its 409 (``card_edit.card_sent_accounts``); {} for a card never saved."""
    user_id = state.get("_user_id")
    if not user_id or not (post.get("saved_draft_id") or post.get("db_post_id")):
        return {}
    import uuid

    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.card_edit import card_sent_accounts
    from app.services.sessions.posts import card_draft

    db = SessionLocal()
    try:
        user = db.get(User, uuid.UUID(str(user_id)))
        return card_sent_accounts(db, user, post, card_draft(db, user, post)) if user is not None else {}
    except Exception:
        logger.exception("[GRAPH:edit] sent accounts of post %s not read", post.get("id"))
        return {}
    finally:
        db.close()


def _base(state: Any, post: dict) -> dict:
    """``post`` as this turn's staged edit left it (an edit of the shared text runs first)."""
    staged = state.get(f"_pending_update:{post['id']}")
    if not isinstance(staged, dict):
        return post
    return {**post, "post": staged.get("content"), "parts": staged.get("parts", post.get("parts")),
            "per_connection_settings": staged.get("per_connection_settings", post.get("per_connection_settings")),
            OWN_VERSIONS_KEY: staged.get(OWN_VERSIONS_KEY, post.get(OWN_VERSIONS_KEY))}


def network_scope(state: Any, post: dict, op: Any) -> Optional[NetworkScope | ScopeRefusal]:
    """The op's scope, None for an edit of the post as a whole, or why it edits nothing — never
    an edit of another account's text in its place. Reads the DB (call off the loop)."""
    network = getattr(op, "network", None) or ""
    ids = account_ids_named(state, list(getattr(op, "account_ids", None) or []))
    if not (network or ids) or getattr(op, "op", None) not in SCOPED_OPS:
        return None
    accounts = post_accounts(state, post)
    if ids:
        named = _named_accounts(state, accounts, ids)
        if isinstance(named, ScopeRefusal):
            return named
        on = named
    else:
        if not accounts or (len(accounts) < 2 and accounts[0][1] in (None, network)):
            # One account (or none chosen) on that network: the post's text is its only version.
            return None
        on = [a for a in accounts if a[1] == network]
        if not on:
            added = _add_account(state, post, network)
            if not isinstance(added, tuple):
                return added or ScopeRefusal(no_version_reason(state, network))
            on = [added]
    accounts = [*accounts, *[a for a in on if a[0] not in {b[0] for b in accounts}]]
    sent = sent_account_ids(state, post)
    out = [a for a in on if sent.get(a[0]) in ("published", "publishing")]
    if out:
        on = [a for a in on if a not in out]
        line = f"{account_label(state, out)} already got this post, so its text can't change there."
        if not on:
            return ScopeRefusal(line, VERSION_SENT)
        _note(state, line[:1].upper() + line[1:])
    base = _base(state, post)
    every = [a[0] for a in accounts]
    if {a[0] for a in on} == set(every) and not any(_own(base, i) for i in every):
        return None  # every account it goes to shares the text: the text itself is the version
    profiles = [p for p in (account_profile(a[1], a[2]) for a in on) if p]
    limit = min(p.limit for p in profiles) if profiles else None
    shared = _shared(base)
    threads = all(account_threads(a[1], a[2]) for a in on)
    own = _own(base, on[0][0])
    joined = not own and len(shared) > 1 and not threads
    parts = own or ([join_parts(shared)] if joined else shared)
    return NetworkScope(on[0][1] or network, [a[0] for a in on], parts, limit, every, account_label(state, on),
                        joined_from=len(shared) if joined else 0)


def take_added_account_notes(state: Any) -> list[str]:
    notes = list(dict.fromkeys(state.get(ADDED_ACCOUNTS_KEY) or []))
    state[ADDED_ACCOUNTS_KEY] = None
    return notes


def scope_brief_note(scope: NetworkScope) -> str:
    """The writer's line on what it edits."""
    name = network_name(scope.platform)
    note = (f"This is the post's {name} version only: edit it for {name}. The post's other "
            "networks and accounts keep their own text.")
    if scope.joined_from:
        note += (f" {name} takes no multi-part posts: the text is all {scope.joined_from} parts of the "
                 f"shared thread, joined (without its own version only part 1 goes out there). Return it as "
                 f"ONE {name} post.")
    return note


def version_note(scope: NetworkScope) -> str:
    """The reply's line for a version an op set: whose it is, and that the rest stayed."""
    return (f"Only {scope.label or network_name(scope.platform)} got this version — the shared text and "
            "your other accounts stay as they were.")


def note_version(state: Any, scope: NetworkScope) -> None:
    """The turn's reply names whose version an op set (:func:`version_note`)."""
    _note(state, version_note(scope))


def version_text(scope: NetworkScope) -> tuple[str, Optional[list[str]]]:
    """``(text, thread parts or None)`` of the version the op edits, as ``_current_text_block``."""
    return scope.parts[0], (list(scope.parts) if len(scope.parts) > 1 else None)


def version_limit(
    scope: NetworkScope, user_limit: Optional[int], card: Optional[PostFormatCard] = None,
) -> tuple[Optional[int], Optional[str]]:
    """The version's limit: its network's (the main account's caps are not its), or the
    user's number under it; ``card``: the post format the version already keeps
    (``post_limits.fitting_format``) — the lower of it and the network's."""
    name = network_name(scope.platform)
    if user_limit is None and card and card.max_chars and (scope.limit is None or card.max_chars <= scope.limit):
        return card.max_chars, f"post format '{card.name}' limit ({card.max_chars} chars)"
    if user_limit is not None and (scope.limit is None or user_limit <= scope.limit):
        return int(user_limit), f"user-requested ({int(user_limit)} chars)"
    if scope.limit is None:
        return None, None
    return scope.limit, f"{name} platform limit ({scope.limit} chars)"


def _settings(state: Any, post: dict, scope: NetworkScope, overrides: dict, canonical: list[str]) -> dict:
    """The post's settings with ``overrides`` merged, on every account it goes to — never
    retargeted to the chat's accounts alone, which dropped a targeted version's mark."""
    ids = scope.post_account_ids or [a[0] for a in post_accounts(state, post)]
    settings = retarget_settings(post.get("per_connection_settings"), ids)
    return merge_parts_overrides(settings, overrides, canonical_parts=canonical)


def stage_network_version(state: Any, post: dict, scope: NetworkScope, parts: list[str]) -> dict:
    """Stage ``parts`` as ``scope``'s accounts' version of ``post``: the shared text
    and the other versions as they are. Returns the staged update."""
    from app.agents.tools.in_progress import add_in_progress_update

    # Another op of this turn staged the post first (the shared text, or another account's
    # version: ``edit_op_conflicts.run_in_post_order`` runs them in turn): this version merges
    # onto it, never over it.
    staged = state.get(f"_pending_update:{post['id']}")
    base = _base(state, post)
    shared = _shared(base)
    settings = _settings(state, base, scope, {a: parts for a in scope.account_ids}, shared)
    # The user's own version: an edit of the shared text keeps it (an id whose version is gone, unmarked).
    own = [str(a) for a in scope.account_ids if (settings.get(str(a)) or {}).get(PARTS_OVERRIDE_KEY)]
    marks = marked_own({**base, "per_connection_settings": settings}, add=own,
                       drop=[str(a) for a in scope.account_ids if str(a) not in own])
    update: dict[str, Any] = {
        **(staged if isinstance(staged, dict) else {}),
        "post_id": post["id"],
        "content": base.get("post") or "",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "per_connection_settings": settings,
        OWN_VERSIONS_KEY: marks,
        VERSIONS_KEPT_KEY: True,
        VERSIONS_SET_KEY: list(dict.fromkeys([*((staged or {}).get(VERSIONS_SET_KEY) or []
                                                if isinstance(staged, dict) else []), *scope.account_ids])),
    }
    if len(shared) > 1:
        update["parts"] = list(base.get("parts") or shared)
    state[f"_pending_update:{post['id']}"] = update
    state["_has_pending_update"] = True
    if state.get("_session_id"):
        add_in_progress_update(state["_session_id"], update)
    return update


def _accounts_block(state: Any) -> str:
    """The user's accounts by id, for ``connection_ids`` — whenever they hold more than one: a handle
    picks one of several on a network, and names the network of a one-account network too ("only
    for my @anna" with X and Threads; was: listed them only when a network held
    several, so a handle there named no account the planner could see and the edit was refused)."""
    from app.agents.shared.connected_accounts import connected_accounts

    accounts = connected_accounts(state)
    if len(accounts) < 2:
        return ""
    rows = "\n".join(f"- {a.get('id')}: {network_name(a.get('platform'))} @{str(a.get('username') or '').lstrip('@')}"
                     for a in accounts)
    return f"ACCOUNTS (id: network @handle — for connection_ids):\n{rows}\n"


def versions_block(state: Any) -> str:
    """The edit planner's view of the chat's networks, each post's accounts when they differ
    (a targeted version the chat does not hold, A4b), each post's own versions, and the user's
    accounts by id when they hold several (``connection_ids``)."""
    accounts = chat_accounts(state)
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict)]
    on = [post_accounts(state, post, contexts=False) for post in posts]
    if not accounts and not any(on):
        return ""
    names = [network_name(platform) for _id, platform, _c in accounts]
    chat_names = list(dict.fromkeys(names))
    lines: list[str] = []
    if len(accounts) == 1:
        lines.append(f"Networks this chat posts to: {names[0]} only — the post's text is its one version; "
                     "it has no version for any other network unless a post goes to it below.")
    elif accounts:
        lines.append(f"Networks this chat posts to: {', '.join(chat_names)} — {names[0]} takes the post's "
                     "text; every other network takes it too unless the post holds its own version below.")
    accounts_block = _accounts_block(state)
    for index, (post, its) in enumerate(zip(posts, on), 1):
        networks = list(dict.fromkeys(network_name(platform) for _id, platform, _c in its))
        if accounts_block and len(its) > 1:
            listed = ", ".join(f"{network_name(p)} {_handle_of(state, (i, p, c))}".strip() for i, p, c in its)
            lines.append(f"[{index}] goes to {listed} — each takes its text unless it holds its own version below.")
        elif networks and networks != chat_names:
            lines.append(f"[{index}] goes to {', '.join(networks)} — {networks[0]} takes its text; every "
                         "other network takes it too unless it holds its own version below.")
        seen = set()
        for account_id, platform, context in its:
            own = _own(post, account_id)
            key = account_id if accounts_block else platform
            if own and key not in seen:
                seen.add(key)
                who = f"{network_name(platform)} {_handle_of(state, (account_id, platform, context))}".strip() \
                    if accounts_block else network_name(platform)
                lines.append(f"[{index}] {who} version: {join_parts(own)}")
    return "\n".join(lines) + "\n\n" + (f"{accounts_block}\n" if accounts_block else "")


__all__ = [
    "ACCOUNT_UNKNOWN", "GUIDANCE_KINDS", "NO_VERSION", "SCOPED_OPS", "VERSIONS_KEPT_KEY", "VERSIONS_SET_KEY",
    "VERSION_SENT", "NetworkScope", "ScopeRefusal", "account_label", "network_scope", "note_version", "post_accounts",
    "scope_brief_note", "sent_account_ids", "stage_network_version", "version_note", "versions_block",
]
