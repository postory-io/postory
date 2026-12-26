"""An edit re-adapts the post's per-network versions (D7 leftover).

A post written for several accounts holds a version per extra network
(``versions.py``: ``per_connection_settings[id].parts_override``). An EDIT or
THREAD_EDIT turn rewrites the shared text only, so without this the Threads and
Bluesky versions kept the text from before the edit and went out stale.

After an edit branch stages its updates (``_pending_update:<post_id>``, merged by
the runner after the run), each edited post that goes to two or more accounts — its
own (``post_accounts.post_accounts``: the chat's, and each targeted version, so an
X-only chat's post "for X and Threads" too) — gets its versions built
again from the edited text — the same ``build_versions`` a new post gets (profile dedupe, registry rules, account style, length retry,
split), billed the same per stored version — and the update carries the new
``per_connection_settings`` for the merge (``agent_runner``). A THREAD_EDIT writes
the board post directly (``post_core.apply_thread_edit_core``) and stages no update:
its edited posts are named (``direct_ids``), rebuilt from the board as it now stands
and their settings written onto the board post. A translation the edit added
(``_pending_post:<id>`` with ``translated_from``) is a new post and gets its versions
the same way, written onto the staged post.

A version this turn set is never re-adapted: an update an edit of
one network's or account's version staged (``network_edit``, ``versions_kept``) is left
as it is unless the shared text changed in the same turn ("shorter, and set the Threads
text to: …"), and then every other account follows the shared text while the accounts
in ``versions_set`` keep the version this turn gave them. A version the user asked for
or made on the card (the post's ``own_versions``, ``sessions/post_updates.OWN_VERSIONS_KEY``:
"just for @x2", a dictated text, the card's "Edit only for @handle", a hand edit in the
Calendar composer) stays, and so does any own version on the main account's network
(adapted versions are only ever written for another network's profile, so one there is
the user's) and the main account's own version (``build_versions`` never writes it). The reply names the ticked accounts whose earlier own version the edit of
the shared text did not reach, so no one is surprised it did not change there.
An own version is its parts or its one text (``content_override``, the card's), and it stays as stored.
An edit of a post sets no setting it lacked — no title or tags filled in; a translation,
a new post, gets them as a written post does.

A one-piece edit of the shared text (the staged update's :data:`KEEP_EDIT_KEY`, ``edit_keep``) is not re-adapted
where the post goes word for word: an extra account that showed the shared text, or whose stored parts
are its own words split by code, follows the edited text by code (:func:`followers`) — split where over, as a new
post of the user's own words is, kept whole where it was held whole over its limit, free, with no writer. An
adapted version keeps its parts and the words the change does not touch: the change is made in it by code where its
words stand once, else by the writer, which gets the version itself (``version_piece``).

An unmarked version of the main account, or of an account on its profile, that is the shared words split by code
("Split to fit", ``post_fit``; :func:`main_splits`) is the shared text there: after any edit of it, it is
split again by code, or shown as it is where it fits.

The versions are reserved before their writers run: a post whose versions the balance does not
cover keeps its edit, and its other accounts take the edited text as it is (split by code, free), so none goes
out with the text from before; the reply says why (:data:`VERSIONS_REFUSED_LINE`).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Iterable, Mapping, Optional

from app.agents.graph.pipeline.edit_first import asked_change
from app.agents.graph.pipeline.held_text import mark_said
from app.agents.graph.pipeline.network_edit import VERSIONS_KEPT_KEY, VERSIONS_SET_KEY, _own, _shared, account_label
from app.agents.graph.pipeline.network_titles import apply_staged_titles
from app.agents.graph.pipeline.post_accounts import post_accounts
from app.agents.graph.pipeline.post_format_rules import version_format
from app.services import turn_credits
from app.services.post_variants import PARTS_OVERRIDE_KEY
from app.services.sessions.post_updates import OWN_VERSIONS_KEY, own_version_ids
from app.agents.graph.pipeline.version_piece import piece_versions
from app.agents.graph.pipeline.versions import (
    Writer,
    account_profile,
    _account_style,
    _model_writer,
    account_instructions,
    base_account_instructions,
    shared_writer_instructions,
    build_versions,
    remember_thread_notes,
    version_count,
    THREAD_NOTE_SAID_KEY,
)
from app.services.post_length import post_length
from app.services.sessions.accounts import NETWORK_VERSIONS_KEY

logger = logging.getLogger(__name__)

#: A staged update of a one-piece ("keep") edit: every word it did not touch is the post's own (``edits``).
KEEP_EDIT_KEY = "keep_edit"
#: Said with ``turn_credits.refusal_line`` when a post's versions were not rewritten for credits.
VERSIONS_REFUSED_LINE = "I didn't adapt the text for your other networks, so they have it as it is."
_PENDING_UPDATE = "_pending_update:"
_PENDING_POST = "_pending_post:"


def _writer_slug(state: Any, post: dict):
    # Deferred: edits.py imports this module (its edit_dispatch_node calls it).
    from app.agents.graph.pipeline.edits import _writer_slug_for_post

    return _writer_slug_for_post(state, post)


def shortened_caps(before: dict, edited: dict, accounts: list) -> dict[str, int]:
    """``{extra account id: its version's longest part}`` when the edit made the post's text
    shorter than ``before`` (by length, in the main account's count), else ``{}``: a
    re-adapted version is then no longer than it was. The turn's request alone did not hold
    it — "Make it shorter" took X 227→220 and Threads 190→194."""
    main = accounts[0][1] if accounts else None
    size = lambda parts, platform: sum(post_length(platform, p) for p in parts)  # noqa: E731
    if size(_shared(edited), main) >= size(_shared(before), main):
        return {}
    return {str(aid): max(post_length(platform, p) for p in (_own(before, aid) or _shared(before)))
            for aid, platform, _context in accounts[1:]}


def main_splits(shared: list[str], post: dict, accounts: list) -> set[str]:
    """The main account, and each account on its profile, whose unmarked own version is ``shared`` (the post's text
    before the edit) split by code: no writer makes these, and they follow the shared text (module docstring)."""
    if not accounts:
        return set()
    main, marks = account_profile(accounts[0][1], accounts[0][2]), set(own_version_ids(post))
    settings = post.get("per_connection_settings") or {}
    return {
        str(aid) for index, (aid, platform, context) in enumerate(accounts)
        if (index == 0 or (main is not None and account_profile(platform, context) == main))
        and str(aid) not in marks
        and (parts := (settings.get(str(aid)) or {}).get(PARTS_OVERRIDE_KEY)) and _words(parts) == _words(shared)
    }


def kept_versions(before: dict, edited: dict, accounts: list, set_ids: Iterable[str],
                  splits: Iterable[str] = ()) -> tuple[dict, list]:
    """``({account id: its own version that stays}, [accounts whose earlier own version stays])`` for
    a post whose shared text an edit changed (module docstring): each account in ``set_ids`` with the
    version this turn gave it (on ``edited``), each one whose own version (on ``before``) the user
    asked for (marked) or that is on the main account's profile, and the main account's own version,
    which no re-adapt writes — but for those that follow the shared text (``splits``: :func:`main_splits`)."""
    set_ids = {str(i) for i in set_ids}
    splits = set(splits)
    main = account_profile(accounts[0][1], accounts[0][2]) if accounts else None
    marks = set(own_version_ids(before))
    keep: dict[str, list[str]] = {}
    kept: list = []
    for index, account in enumerate(accounts):
        aid = str(account[0])
        if aid in set_ids:
            if index and (own := _own(edited, aid)):
                keep[aid] = own
            continue
        own = _own(before, aid)
        if not own or aid in splits:
            continue
        # A one-text version (``content_override``) only a person writes — the card, the composer, the API;
        # an adapted version is always parts — so it is the user's, marked or not.
        typed = not ((before.get("per_connection_settings") or {}).get(aid) or {}).get(PARTS_OVERRIDE_KEY)
        marked = aid in marks or typed
        if index == 0:
            kept.append(account)
        elif marked or (main is not None and account_profile(account[1], account[2]) == main):
            keep[aid] = own
            kept.append(account)
    return keep, kept


def _words(parts: Iterable[str]) -> str:
    """The text with no whitespace: parts split by code hold the same characters (a hard cut adds a gap)."""
    return "".join("".join(str(p).split()) for p in parts)


def followers(before: dict, accounts: list) -> dict[str, str]:
    """``{extra account id: how it showed the post's text word for word before the edit}``, for a one-piece edit:
    "shared" (no own version), "whole" (no own version, the one post over its limit, held there whole where its
    network threads) or "split" (its stored parts are the shared text's, whitespace aside). Not one whose version
    reads otherwise: that one was adapted."""
    shared = _shared(before)
    out: dict[str, str] = {}
    for aid, platform, context in accounts[1:]:
        own = _own(before, aid)
        if own:
            if _words(own) == _words(shared):
                out[str(aid)] = "split"
            continue
        profile = account_profile(platform, context)
        over = profile is not None and any(post_length(profile.platform, p) > profile.limit for p in shared)
        out[str(aid)] = "whole" if over and len(shared) == 1 else "shared"
    return out


def written_for(before: Optional[dict], accounts: list) -> set[str]:
    """The extra accounts whose version before the edit was written for them (its words differ from the shared
    text, not a split of it): an edit rewrites those again; every other account takes the edited shared text by
    code (``versions.build_versions``)."""
    if not before:
        return set()
    shared = _words(_shared(before))
    return {str(aid) for aid, _platform, _context in accounts[1:]
            if (own := _own(before, aid)) and _words(own) != shared}


def joined_for(before: Optional[dict], shared: list[str], accounts: list) -> set[str]:
    """The extra accounts that showed ``shared`` (the post's parts before the edit) as one post joined by code (its
    link in a part of its own: ``versions.build_versions(join_ids=…)``): they show the edited parts the same way."""
    if not before or len(shared) < 2:
        return set()
    return {str(aid) for aid, _platform, _context in accounts[1:]
            if len(own := _own(before, aid) or []) == 1 and _words(own) == _words(shared)}


def kept_line(state: Any, kept: list) -> str:
    """The reply's line for the accounts that keep their own text after an edit of the shared text."""
    if not kept:
        return ""
    verb = "keeps its" if len(kept) == 1 else "keep their"
    return f"{account_label(state, kept)} {verb} own text, so this edit didn't change it there."


def board_revisions(state: Any) -> dict:
    """``{board post id: updated_at}``, to tell afterwards which posts an edit changed."""
    return {p.get("id"): p.get("updated_at") for p in state.get("posts") or [] if isinstance(p, dict)}


def changed_since(state: Any, before: dict) -> list[str]:
    """The board posts whose ``updated_at`` moved since ``before`` (:func:`board_revisions`)."""
    return [
        p.get("id") for p in state.get("posts") or []
        if isinstance(p, dict) and p.get("id") in before and before[p.get("id")] != p.get("updated_at")
    ]


async def refresh_edited_versions(
    ctx: Any, *, write: Writer | None = None, style=_account_style, direct_ids: Iterable[str] = (),
    moved_ids: Iterable[str] = (), refused: list[str] | None = None, parts_before: Mapping[str, list[str]] | None = None,
    instructions: Mapping[str, str] | None = None,
) -> list[str]:
    """Re-adapt every post this turn's edit staged, each translation it added, and
    each board post in ``direct_ids`` (edited in place); the notes the reply owes.
    ``moved_ids``: posts whose parts this turn's thread edit removed, added or moved — their versions adapt the
    edited thread without the turn's request, which the shared thread already holds: "move part 2 to the end" in each
    version's brief moved it again, back to the old order. ``refused``: takes the line of versions
    the balance did not cover, for a reply that leaves the other notes out. ``parts_before``: the ``direct_ids``'
    texts before the edit (the board holds the edited ones). ``instructions``: each post's own edit, by id, for a
    message that asks more than one thing (``edits.own_instructions``); a post it does not name reads the message."""
    moved = {str(i) for i in moved_ids}
    state = ctx.state
    board = {p.get("id"): p for p in state.get("posts") or [] if isinstance(p, dict)}
    jobs = []
    every = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    staged: set = set()
    for key in [k for k in every if str(k).startswith(_PENDING_UPDATE)]:
        update = state.get(key)
        post = board.get(update.get("post_id")) if isinstance(update, dict) else None
        if post is None:
            continue
        if update.get(VERSIONS_KEPT_KEY) and _shared({"post": update.get("content"), "parts": update.get(
                "parts", post.get("parts"))}) == _shared(post):
            continue  # only own versions changed: every other account keeps its text (network_edit)
        staged.add(post.get("id"))
        edited = {**post, "post": update.get("content") or "", "parts": update.get("parts", post.get("parts")),
                  "per_connection_settings": update.get("per_connection_settings", post.get("per_connection_settings")),
                  OWN_VERSIONS_KEY: update.get(OWN_VERSIONS_KEY, post.get(OWN_VERSIONS_KEY))}
        jobs.append((key, update, edited))
    for post_id in dict.fromkeys(direct_ids):
        post = board.get(post_id)
        if post is not None and post_id not in staged:
            jobs.append((None, None, dict(post)))
    # A translation this turn added is a new post: it gets every account's version as
    # a written post does (``versions.add_network_versions``). Without one an X + Bluesky
    # chat's Ukrainian copy kept Bluesky's 284 characters for X too (11-16 QA).
    for key in [k for k in every if str(k).startswith(_PENDING_POST)]:
        post = state.get(key)
        if isinstance(post, dict) and post.get("translated_from") and "per_connection_settings" not in post:
            jobs.append((key, None, dict(post)))
    titled = [k for k in every if str(k).startswith((_PENDING_POST, _PENDING_UPDATE))]
    if not jobs:
        await apply_staged_titles(state, titled)
        return []

    def formatted(before: dict | None, edited: dict, accounts: list):
        return version_format(state, [_shared(p) for p in (before, edited) if p], accounts[0][1])

    async def planned(key: str, update: dict, edited: dict):
        # The accounts the post goes to (its own, not the chat's: a targeted version the chat lacks too).
        accounts = await asyncio.to_thread(post_accounts, state, board.get(edited.get("id")) or edited)
        accounts = accounts[:1] + [a for a in accounts[1:] if a[1]]  # one no longer connected keeps its text
        if len(accounts) < 2:
            return None
        translation = bool(key and key.startswith(_PENDING_POST) and edited.get("translated_from"))
        before = board.get(edited.get("id"))
        set_ids = {str(i) for i in (update or {}).get(VERSIONS_SET_KEY) or ()}
        shared = (_shared(before) if update is not None else (parts_before or {}).get(str(edited.get("id")))) if before else None
        splits = main_splits(shared, before, accounts) - set_ids if shared and not translation else set()
        keep, kept = ({}, []) if translation or before is None else kept_versions(
            before, edited, accounts, set_ids, splits)
        follow = followers(before, accounts) if before is not None and (update or {}).get(KEEP_EDIT_KEY) else {}
        follow.update(dict.fromkeys(splits, "split"))
        made, stored = piece_versions(
            before, edited, accounts, [*keep, *follow, *set_ids], formatted(before, edited, accounts)[1],
        ) if before is not None and (update or {}).get(KEEP_EDIT_KEY) else ({}, {})
        count = version_count(edited, accounts, {**keep, **made}, follow, stored, rewrite_ids=written_for(before, accounts),
                              account_only=account_instructions(state, shared=False),
                              base_instructions=base_account_instructions(state, shared=False))
        hold = await turn_credits.reserve({}, versions=count) if count else turn_credits.Hold()
        return accounts, translation, before, keep, kept, follow, made, stored, count, hold

    async def one(key: str, update: dict, edited: dict, plan):
        if plan is None:
            return key, update, None, []
        accounts, translation, before, keep, kept, follow, made, stored, count, hold = plan
        writer = write
        if writer is None and count:  # every version by code: no writer
            slug = await asyncio.to_thread(_writer_slug, state, edited)
            if not slug:
                return key, update, None, []
            writer = _model_writer(ctx, slug)
        card, format_limit = formatted(before, edited, accounts)
        # A translation keeps the words: its versions take no skill, as its own post took
        # none (``edit_briefs.edit_skills``) and the reply names none.
        outcome = await build_versions(
            edited, accounts, write=writer, style=style,
            adapt=not isinstance(hold, turn_credits.Shortfall), run_id=f"edit{edited.get('id')}-version",
            instructions=account_instructions(state, skills=not translation),
            # Only what the main account's own instructions put in is taken out, as a new
            # post's versions do (``versions.add_network_versions``).
            base_instructions=base_account_instructions(state, shared=False),
            account_only=account_instructions(state, shared=False),
            shared_instructions=shared_writer_instructions(state, skills=not translation),
            # The edit the user asked for ("start it with #tag") holds in every version.
            # A pick answering "which one?" ("the 12:00 one") is no edit: the asked change is.
            request="" if str(edited.get("id")) in moved else (
                asked_change(state) or (instructions or {}).get(str(edited.get("id")))
                or str(state.get("_turn_message") or "")),
            # A staged edit's board post is the text before it (a direct one is already edited).
            caps=shortened_caps(before, edited, accounts) if update is not None and before else None,
            thread_note_said=state.get(THREAD_NOTE_SAID_KEY) or (),
            keep=keep, follow=follow, made=made, stored=stored, text_before=_shared(before)[0] if stored else "",
            # An edit of the post sets no new setting (a title or tags it lacked); a translation is a new post.
            titles=translation,
            # A post that keeps the chat's post format keeps it in every version.
            card=card, format_limit=format_limit, edited=True, rewrite_ids=written_for(before, accounts),
            join_ids=joined_for(before, _shared(before) if update is not None and before else (
                (parts_before or {}).get(str(edited.get("id"))) or []), accounts),
        )
        return key, update, outcome, kept

    notes: list[str] = []
    charged = 0
    direct: dict[str, dict] = {}
    plans: list = []
    try:  # a later reserve() that raises releases the earlier ones too
        for job in jobs:
            plans.append(await planned(*job))
        holds = [plan[-1] for plan in plans if plan is not None]
        short = next((h for h in holds if isinstance(h, turn_credits.Shortfall)), None)
        if short is not None:
            line = f"{VERSIONS_REFUSED_LINE} {turn_credits.refusal_line(short)}"
            notes.append(line)
            if refused is not None:
                refused.append(line)
        built = await asyncio.gather(*[one(*job, plan) for job, plan in zip(jobs, plans)])
        turn_credits.add_versions(sum(outcome.charged for _k, _u, outcome, _kept in built if outcome is not None))
    finally:
        for plan in plans:
            if plan is not None and isinstance(plan[-1], turn_credits.Hold):
                plan[-1].release()
    for (key, update, outcome, kept), (_k, _u, edited) in zip(built, jobs):
        if line := kept_line(state, kept):
            notes.append(line)
        if outcome is None:
            continue
        # The marks of accounts that held their own version before the re-adapt (each one kept): one
        # whose version went another way ("use the shared text") never comes back on an adapted text.
        marks = {OWN_VERSIONS_KEY: own_version_ids(edited)} if edited.get(OWN_VERSIONS_KEY) else {}
        if key is None:
            direct[edited.get("id")] = {"per_connection_settings": outcome.settings, **marks}
        elif update is None:
            # A translation is a new post: its versions are adapted, none the user's own.
            state[key] = {**{k: v for k, v in edited.items() if k != OWN_VERSIONS_KEY},
                          "per_connection_settings": outcome.settings}
        else:
            state[key] = {**update, "per_connection_settings": outcome.settings, **marks}
        charged += outcome.charged
        notes += outcome.notes
        remember_thread_notes(state, outcome)
        if outcome.held:  # its note says it: the Heads-up does not again
            mark_said(state, edited.get("id"), outcome.held)
    if direct:
        # Re-assigned, so the state delta carries the board (as the thread core writes it).
        state["posts"] = [
            {**p, **direct[p.get("id")]}
            if isinstance(p, dict) and p.get("id") in direct else p
            for p in state.get("posts") or []
        ]
    if charged:
        state[NETWORK_VERSIONS_KEY] = int(state.get(NETWORK_VERSIONS_KEY) or 0) + charged
    await apply_staged_titles(state, titled)  # a translation's or a new language's title, after the versions
    logger.info("[GRAPH:versions] edit re-adapted %d post(s), %d version(s) charged", len(jobs), charged)
    return list(dict.fromkeys(notes))


__all__ = ["KEEP_EDIT_KEY", "board_revisions", "changed_since", "followers", "kept_line", "kept_versions", "main_splits",
           "refresh_edited_versions"]
