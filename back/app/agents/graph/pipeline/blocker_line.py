"""One line at a turn's end when a post it wrote or changed won't go out (§9 item 5).

A create, edit or setup turn whose post has blockers for its ticked accounts ends with ONE code-built line naming
them — from ``services/sessions/card_issues`` (the card popover's verdict; the money gates, a plan pause and
TikTok's preview consent are left out there), never from words. No blocker: no line. It ends on
"say \"fix them\"", but when every issue is a text too long (``fit_offer``: split into parts or shortened, the
user picks), when every issue is a reconnect, or every one no account
(a "fix them" turn was charged and fixed nothing), it names the user's own step: the Channels page,
or, with accounts connected, the card's channel picker. The read is one ``card_issues`` per post (each account's
preflight), in a worker thread with its own read-only session, at most :data:`MAX_POSTS` posts.

Where each turn's reply is assembled, the line is added: ``finalize.create_finalize_node`` (this turn's new posts),
``finalize.edit_finalize_node`` (the posts its edits staged; not when a save or schedule runs next — that branch's
reply ends the turn), ``edit_adapters.run_format`` (the posts a format changed), ``schedule_finalize`` (the posts a
setup op changed and no issues read, fix or placing op of the turn already answered for). In a chat v2 batch of
several actions those only record their posts
(:data:`RECORD_KEY`); the executor adds one line at the reply's end, about the board as the batch left it
(:func:`batch_line`).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Iterable, Mapping, Optional

logger = logging.getLogger(__name__)

MAX_POSTS = 10
#: What the running action of a chat v2 batch of several actions would say its line about, recorded instead of said:
#: ``{"changed": [post ids], "answered": [post ids]}`` (:func:`record`). The executor sets it before each action and
#: takes it after (:func:`take_record`). None (a v1 turn, a batch of one action): each finalizer says its own line.
RECORD_KEY = "_turn_line_record"
#: The ok setup results whose post gets the line (``schedule_setup_ops``, ``schedule_settings_ops``).
SETUP_CODES = ("accounts_set", "shared_text_used", "setting_set")
#: Ops whose own reply already names what holds the post back: no second line for that post.
ANSWERED_OPS = ("show_issues", "fix_issues", "schedule", "schedule_next_slot", "publish_now", "save_draft")
#: Those that answer for their post whatever came of them: they show its issues. Any other answers when it ran.
SHOWS_ISSUES_OPS = ("show_issues", "fix_issues")
#: A placing op's refusals that say it themselves: the post goes to no account.
NO_ACCOUNT_CODES = ("needs_account", "no_account")

#: The issue of a post on no account (``card_issues``).
NO_CHANNEL = "no_channel"
#: The codes of a part with no words; its place is the issue's field ("parts[1].text").
_NO_TEXT = ("empty_part", "no_parts")
_PART_FIELD = re.compile(r"parts\[(\d+)\]\.text")
#: A board post's name as :func:`blockers_for` builds it.
_NUMBERED_POST = re.compile(r"post (\d+)")


def _uuid(value: Any):
    import uuid

    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def read_blockers(user_id: Any, state: Any, posts: list[dict]) -> list[list[dict]]:
    """Each post's issues (``card_issues``), in a worker thread; a post that cannot be read has none (logged)."""
    from app.database import SessionLocal
    from app.models.user import User
    from app.services.sessions.card_issues import card_issues

    db = SessionLocal()
    try:
        user = db.get(User, _uuid(user_id)) if _uuid(user_id) else None
        if user is None:
            return [[] for _ in posts]
        base = state.to_dict() if hasattr(state, "to_dict") else dict(state)
        out = []
        for post in posts:
            try:
                out.append(card_issues(db, user, base, post))
            except Exception:  # noqa: BLE001 — a line the reply lacks never fails the turn
                logger.exception("[GRAPH] blockers of post %s not read", post.get("id"))
                db.rollback()
                out.append([])
        return out
    finally:
        db.rollback()
        db.close()


def _why(state: Any, issue: Mapping) -> str:
    from app.agents.graph.pipeline import schedule_settings as specs
    from app.agents.shared.connected_accounts import connected_accounts

    kind, code, field = issue.get("kind"), str(issue.get("code") or ""), str(issue.get("field") or "")
    if kind == "reconnect":
        return "needs a reconnect"
    if kind == "media":
        # By its code: a missing file is "needs media"; any other media issue (a video too long, a
        # file too large, a set the network refuses) shows the server's own message, which names the case's
        # limit — shown, never parsed (a 6-minute video on Threads read "needs media").
        if code == "media_required":
            return "needs media"
        if code == "required_media_kind":
            return "needs a video"  # the one required kind (YouTube's video)
        message = " ".join(str(issue.get("message") or "").split()).rstrip(".")
        return message or "its media"
    if code == "text_too_long":
        return "too long"
    if code == "setting_required":
        account = next((a for a in connected_accounts(state) if str(a.get("id")) == str(issue.get("account_id"))), {})
        return f"needs its {specs.label(account.get('platform'), field.removeprefix('settings.'))}"
    if kind == "accounts":
        return "not posting now"  # network_paused, the one account code that reaches a line
    if code in _NO_TEXT:
        part = _PART_FIELD.fullmatch(field)
        n = int(part.group(1)) + 1 if part else 1
        return "needs text" if n == 1 else f"part {n} needs text"
    # Any other code (a description over its bytes or with < or >, too many links, a title or tags the network
    # refuses, a thread it doesn't take…) says the server's own message, as media does — shown, never parsed.
    # A bare "its text" named nothing to fix.
    message = " ".join(str(issue.get("message") or "").split()).rstrip(".")
    return message or ("a setting it can't take" if kind == "settings" else "its text can't go out as it is")


def _reasons(state: Any, issues: list[dict]) -> dict[str, list[str]]:
    """``{account id: its reasons}``, each once, in the issues' order. Empty text on an account that also lacks the
    media it needs, on a network where media may go out with no words, is that same gap: no reason of its own."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.services.publish_media_meta import MEDIA_WITHOUT_TEXT

    platforms = {str(a.get("id")): a.get("platform") for a in connected_accounts(state)}
    needs_media = {str(i.get("account_id")) for i in issues if i.get("code") == "media_required"}
    out: dict[str, list[str]] = {}
    for issue in issues:
        cid = str(issue.get("account_id"))
        if (issue.get("code") == "empty_part" and issue.get("field") == "parts[0].text" and cid in needs_media
                and platforms.get(cid) in MEDIA_WITHOUT_TEXT):
            continue
        why, bucket = _why(state, issue), out.setdefault(cid, [])
        if why not in bucket:
            bucket.append(why)
    return out


def _post_number(name: str) -> Optional[int]:
    """The board number in a name :func:`blockers_for` built ("post 2"); None for a post off the board."""
    numbered = _NUMBERED_POST.fullmatch(name)
    return int(numbered.group(1)) if numbered else None


def _posts_label(numbers: list[int]) -> str:
    """"post 2", "posts 1 and 3", "posts 1–3", "posts 1–3 and 5"."""
    runs: list[list[int]] = []
    for n in sorted(set(numbers)):
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    words = [w for run in runs for w in ([f"{run[0]}–{run[-1]}"] if len(run) > 2 else [str(n) for n in run])]
    if len(set(numbers)) == 1:
        return f"post {words[0]}"
    return "posts " + (words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}")


def _choose_step(state: Any, posts: int) -> str:
    """What the user does about ``posts`` posts on no account: connect a channel when they have none (no picker is
    shown then), else the card's own picker."""
    from app.agents.shared.connected_accounts import none_connected
    from app.agents.shared.state_helpers import CHANNELS_LINK

    if none_connected(state):
        return f"connect a channel in {CHANNELS_LINK} to publish or schedule {'it' if posts == 1 else 'them'}"
    return f"pick a channel on {'its card' if posts == 1 else 'their cards'}"


def line_for(state: Any, named: list[tuple[str, list[dict]]], posts: Optional[list[dict]] = None) -> str:
    """The one line for ``[(post name, its issues)]`` ("post 2"; ``posts``: those posts themselves), or "" when none is held back. Board posts held for
    the same reasons on the same accounts share one clause (three posts read as three identical
    clauses); the clauses go by post number, a post off the board last and on its own."""
    from app.agents.graph.pipeline.schedule_card_ops import _label

    #: {what holds the posts: (the board numbers, the name off the board, their reasons — None: no account)}
    held: dict[Any, tuple[list[int], str, Optional[dict[str, list[str]]]]] = {}
    for index, (name, issues) in enumerate(named):
        if not issues:
            continue
        no_account = any(i.get("code") == NO_CHANNEL for i in issues)
        whys = None if no_account else _reasons(state, issues)
        number = _post_number(name)
        same = None if whys is None else frozenset((cid, frozenset(w)) for cid, w in whys.items())
        group = held.setdefault((index if number is None else "", same), ([], name, whys))
        if number is not None:
            group[0].append(number)
    parts = []
    for numbers, name, whys in sorted(held.values(), key=lambda g: (not g[0], min(g[0], default=0))):
        who = _posts_label(numbers) if numbers else name
        if whys is None:
            parts.append(f"{who} {'go' if len(set(numbers)) > 1 else 'goes'} to no account yet")
            continue
        accounts = [f"{_label(state, cid) or 'an account'} ({', '.join(w)})" for cid, w in whys.items()]
        listed = accounts[0] if len(accounts) == 1 else f"{', '.join(accounts[:-1])} and {accounts[-1]}"
        parts.append(f"{who} can't go out yet on {listed}")
    if not parts:
        return ""
    named_issues = [i for _, issues in named for i in issues]
    if all(i.get("kind") == "reconnect" for i in named_issues):
        # The agent can't reconnect an account (fix_issues answers only "reconnect it on the Channels page."):
        # no "fix them" turn to send the user into.
        held = {str(i.get("account_id")) for i in named_issues}
        return f"Heads-up: {'; '.join(parts)} — reconnect {'it' if len(held) == 1 else 'them'} on the Channels page."
    if all(i.get("code") == NO_CHANNEL for i in named_issues):  # nor choose where a post goes
        return f"Heads-up: {'; '.join(parts)} — {_choose_step(state, len(named_issues))}."
    from app.agents.graph.pipeline.fit_offer import heads_up_tail

    if offer := heads_up_tail(state, [issues for _name, issues in named], posts or []):
        return f"Heads-up: {'; '.join(parts)}. {offer}"
    from app.agents.graph.reply_language import FIX_THEM_SLOT  # the command in the words the user types

    return f"Heads-up: {'; '.join(parts)} — say {FIX_THEM_SLOT} and I'll fix what I can."


def _board_number(state: Any, post_id: Any) -> Optional[int]:
    return next((n for n, p in enumerate(state.get("posts") or [], 1)
                 if isinstance(p, dict) and str(p.get("id")) == str(post_id)), None)


async def blockers_for(state: Any, posts: list[dict], names: Optional[list[str]] = None,
                       most: int = MAX_POSTS) -> str:
    """The line for ``posts`` (module docstring), "" for none — named by their board number, else ``names``."""
    posts = [p for p in posts if isinstance(p, dict) and p.get("id")][:most]
    user_id = state.get("_user_id")
    if not posts or not user_id:
        return ""
    try:
        found = await asyncio.to_thread(read_blockers, user_id, state, posts)
    except Exception:  # noqa: BLE001
        logger.exception("[GRAPH] blockers not read")
        return ""
    from app.agents.graph.pipeline.held_text import without_said

    named = []
    for index, (post, issues) in enumerate(zip(posts, found)):
        issues = without_said(state, post.get("id"), issues)  # the user's text kept too long: its note says it
        n = _board_number(state, post.get("id"))
        name = f"post {n}" if n else (names[index] if names and index < len(names) else "the new post")
        named.append((name, issues))
    return line_for(state, named, posts)


def record(state: Any, changed: Iterable[Any] = (), answered: Iterable[Any] = ()) -> bool:
    """In a chat v2 batch of several actions (:data:`RECORD_KEY`): the running action's posts kept for the one line
    at its end — ``changed`` it would speak for, ``answered`` its own reply spoke for. False (nothing kept) outside
    one: the caller says its line."""
    kept = state.get(RECORD_KEY)
    if not isinstance(kept, Mapping):
        return False
    fresh = {"changed": list(changed)[:MAX_POSTS], "answered": list(answered)}
    state[RECORD_KEY] = {key: list(dict.fromkeys([*(kept.get(key) or []), *(str(i) for i in ids)]))
                         for key, ids in fresh.items()}
    return True


def start_record(state: Any) -> None:
    state[RECORD_KEY] = {"changed": [], "answered": []}


def take_record(state: Any) -> Optional[dict]:
    """The action's record, for its ledger entry; None when the batch keeps none."""
    kept = state.get(RECORD_KEY)
    return dict(kept) if isinstance(kept, Mapping) else None


async def batch_line(state: Any, records: Iterable[Optional[Mapping]]) -> str:
    """The one line of a chat v2 batch, from its actions' records in order, on the board as it stands now: the posts
    changed and not answered for since (one changed after it was answered is in); one off the board is left out."""
    pending: dict[str, None] = {}
    for kept in records:
        for post_id in (kept or {}).get("changed") or []:
            pending[str(post_id)] = None
        for post_id in (kept or {}).get("answered") or []:
            pending.pop(str(post_id), None)
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) in pending]
    return await blockers_for(state, posts, most=len(posts))  # each action recorded MAX_POSTS at most


def _pending(state: Any, prefix: str) -> list[str]:
    every = state.to_dict() if hasattr(state, "to_dict") else dict(state)
    return sorted(k for k in every if str(k).startswith(prefix) and every[k])


async def create_line(state: Any) -> str:
    """The line for this turn's new posts (``_pending_post:<id>``, merged onto the board after the run)."""
    posts = [state.get(k) for k in _pending(state, "_pending_post:")]
    posts = sorted([p for p in posts if isinstance(p, dict)], key=lambda p: str(p.get("created_at") or ""))
    if record(state, changed=[p.get("id") for p in posts if p.get("id")]):
        return ""
    board = len(state.get("posts") or [])
    names = [f"post {board + i}" for i in range(1, len(posts) + 1)] if len(posts) > 1 else ["the new post"]
    return await blockers_for(state, posts, names)


async def edit_line(state: Any) -> str:
    """The line for the posts this turn's edits staged, as the run's merge will leave them."""
    from app.agents.graph.pipeline.edit_drafts import _board_after_turn

    posts = [post for post, key in _board_after_turn(state) if key and key.startswith("_pending_update:")]
    if record(state, changed=[p.get("id") for p in posts if p.get("id")]):
        return ""
    return await blockers_for(state, posts)


def _answered_posts(state: Any, answers: list[Mapping]) -> list[str]:
    """The board posts these results (:data:`ANSWERED_OPS`) answered for: shown, or placed; a placing op that did not
    run says nothing of what holds its post, but that it has no account. A calendar post's: the board post it is."""
    ran = [r for r in answers if r.get("ok") or r.get("op") in SHOWS_ISSUES_OPS or r.get("code") in NO_ACCOUNT_CODES]
    drafts = {str(p.get("saved_draft_id")): str(p.get("id")) for p in state.get("posts") or []
              if isinstance(p, dict) and p.get("saved_draft_id")}
    found = [str(r.get("session_post_id") or drafts.get(str(r.get("post_id"))) or "") for r in ran]
    return [post_id for post_id in found if post_id]


async def setup_line(state: Any, results: Iterable[Mapping]) -> str:
    """The line for the board posts a setup op of this turn changed, but those another op answered for."""
    results = list(results)
    answers = [r for r in results if r.get("op") in ANSWERED_OPS]
    answered = {str(r.get("session_post_id")) for r in answers}
    ids = list(dict.fromkeys(str(r.get("session_post_id")) for r in results
                             if r.get("ok") and r.get("code") in SETUP_CODES and r.get("session_post_id")))
    if record(state, changed=ids, answered=_answered_posts(state, answers)):
        return ""
    posts = [p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) in ids
             and str(p.get("id")) not in answered]
    return await blockers_for(state, posts)


__all__ = ["MAX_POSTS", "RECORD_KEY", "batch_line", "blockers_for", "create_line", "edit_line", "line_for",
           "read_blockers", "record", "setup_line", "start_record", "take_record"]
