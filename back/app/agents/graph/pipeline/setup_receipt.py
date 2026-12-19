"""What a turn's setup changes look like on the chat: a receipt with Undo, and where the card opens.

Derived once, at the turn's end (``agent_runner``), from the turn's setup undo record
(``setup_undo.TURN_SETUP_UNDO_KEY``: each changed post's before-state and the deliveries it
cancelled) against the board as the turn left it — never per op, so every setup op (accounts,
shared text, network settings, the undo's own restore) gets it with no wiring of its own.

One ``setup_change`` card (``schemas.session.ActionCard``) per changed post:

* ``setup_changes`` — one row per account and kind: ``added`` · ``removed`` (``cancelled_at``: the
  queued delivery it cancelled) · ``own_text`` (the account now has its own text, or another one) ·
  ``shared_text`` (back on the shared text) · ``settings`` (``keys``: the network settings it set or
  cleared);
* ``card_focus`` — ``{post_id, account_id, panel}``: the work panel brings that card into view, flashes
  it and opens that account's tab, with its settings strip open for ``panel="settings"``. The first
  settings change wins, then a text change, then the accounts (the first account added, if any).

Its Undo takes back exactly that card's change (``offer_id``, ``sessions/setup_card_undo``), never the
chat's last change: a hand edit of another post since is not it.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Iterable, Mapping, Optional
from uuid import uuid4

SETUP_CARD_KIND = "setup_change"
#: A card's own undo record in the log (never served: ``ActionCard`` has no such field):
#: ``{"post_id", "before", "cancelled", "after"}``.
UNDO_RECORD_KEY = "undo"


def _before_post(post: Mapping[str, Any], before: Mapping[str, Any]) -> dict:
    from app.agents.graph.pipeline.setup_undo import OPTIONAL_SETUP_FIELDS

    return {**{k: v for k, v in post.items() if k not in OPTIONAL_SETUP_FIELDS}, **before}


def _own(entry: Optional[Mapping[str, Any]]) -> Optional[tuple]:
    from app.services.post_variants import has_own_version
    from app.services.sessions.post_updates import own_text

    return own_text(entry) if has_own_version(entry) else None


def _platforms(state: Any) -> dict[str, Optional[str]]:
    """``{account id: platform}`` for every account the user has connected and the chat's own."""
    from app.agents.graph.pipeline.versions import chat_accounts
    from app.agents.shared.connected_accounts import connected_accounts

    platforms = {str(a.get("id")): a.get("platform") for a in connected_accounts(state)}
    platforms.update({str(cid): platform for cid, platform, _ in chat_accounts(state) if platform})
    return platforms


def _settings(entry: Optional[Mapping[str, Any]], platform: Optional[str]) -> dict:
    """The account's network settings as its network reads them: only the keys its schema has, an absent key
    at its schema default — so a key the card's save drops at its default (an X draft's stray ``is_ghost:
    false``) or another network's key is no change. A platform with no provider: every known key as stored."""
    from app.services.networks.registry import PROVIDERS
    from app.services.post_variants import PLATFORM_SETTING_KEYS

    entry = entry or {}
    provider = PROVIDERS.get(platform or "")
    if provider is None:
        return {k: v for k, v in entry.items() if k in PLATFORM_SETTING_KEYS}
    fields = provider.settings_model.model_fields
    return {k: entry[k] if k in entry else (None if f.is_required() else f.default) for k, f in fields.items()}


def post_changes(state: Any, post: Mapping[str, Any], entry: Mapping[str, Any]) -> list[dict]:
    """The rows of one post's setup change (module docstring): its before-state against ``post``."""
    from app.agents.tools.post_limits import card_account_ids

    before = _before_post(post, entry.get("before") or {})
    was, now = card_account_ids(state, before), card_account_ids(state, post)
    cancelled = {str(c.get("connection_id")): c.get("scheduled_at") for c in entry.get("cancelled") or []}
    rows: list[dict] = [{"connection_id": a, "change": "added"} for a in now if a not in was]
    for a in was:
        if a not in now:
            rows.append({"connection_id": a, "change": "removed",
                         **({"cancelled_at": cancelled[a]} if cancelled.get(a) else {})})
    old_pcs, new_pcs = before.get("per_connection_settings") or {}, post.get("per_connection_settings") or {}
    platforms = _platforms(state)
    for a in now:
        old, new = _own(old_pcs.get(a)), _own(new_pcs.get(a))
        if new is not None and new != old:
            rows.append({"connection_id": a, "change": "own_text"})
        elif old is not None and new is None:
            rows.append({"connection_id": a, "change": "shared_text"})
        old_set, new_set = _settings(old_pcs.get(a), platforms.get(a)), _settings(new_pcs.get(a), platforms.get(a))
        keys = sorted(k for k in set(old_set) | set(new_set) if old_set.get(k) != new_set.get(k))
        if keys:
            rows.append({"connection_id": a, "change": "settings", "keys": keys})
    return rows


def card_focus(post_id: str, rows: list[dict]) -> dict:
    """Where the card opens for ``rows`` (module docstring)."""
    for kinds, panel in ((("settings",), "settings"), (("own_text", "shared_text"), "text")):
        row = next((r for r in rows if r["change"] in kinds), None)
        if row is not None:
            return {"post_id": post_id, "account_id": row["connection_id"], "panel": panel}
    added = next((r["connection_id"] for r in rows if r["change"] == "added"), None)
    return {"post_id": post_id, "account_id": added, "panel": "accounts"}


def setup_cards(state: Any, posts: Iterable[Mapping[str, Any]], setup: Iterable[Mapping[str, Any]]) -> list[dict]:
    """The turn's ``setup_change`` cards: one per board post its setup record changed (none unchanged).
    Each keys its Undo by ``offer_id`` and keeps, unserved (:data:`UNDO_RECORD_KEY`), the change it shows:
    the setup entry the undo restores and the post's setup fields as the turn left them — and the turn's media
    change of that post, when its setup change made one (a YouTube cover taken off the post's media).
    """
    from app.agents.graph.pipeline.media_undo import TURN_MEDIA_UNDO_KEY
    from app.agents.graph.pipeline.setup_undo import setup_before
    board = {str(p.get("id")): p for p in posts if isinstance(p, Mapping) and p.get("id")}
    media = {str(m.get("post_id")): m for m in state.get(TURN_MEDIA_UNDO_KEY) or [] if isinstance(m, Mapping)}
    cards: list[dict] = []
    for entry in setup or []:
        if not isinstance(entry, Mapping) or entry.get("chat"):
            continue  # a post a change of the chat's accounts moved: that change's one undo, no card per post
        post_id = str(entry.get("post_id"))
        post = board.get(post_id)
        if post is None:
            continue
        rows = post_changes(state, post, entry)
        if not rows:
            continue
        cards.append({
            "kind": SETUP_CARD_KIND, "session_post_id": post_id, "post_id": post.get("saved_draft_id"),
            "connection_ids": list(dict.fromkeys(r["connection_id"] for r in rows)),
            "setup_changes": rows, "card_focus": card_focus(post_id, rows),
            # Its own Undo (``sessions/setup_card_undo``): this change and no other, the post as it left it.
            "offer_id": uuid4().hex,
            UNDO_RECORD_KEY: {"post_id": post_id, "before": deepcopy(dict(entry.get("before") or {})),
                              "cancelled": [dict(c) for c in entry.get("cancelled") or [] if isinstance(c, Mapping)],
                              "after": setup_before(post),
                              **({"media": deepcopy(dict(media[post_id]))} if post_id in media else {})},
        })
    return cards


def turn_setup_delta(state: Mapping[str, Any], posts: list, reply_ts: Optional[float],
                     setup: Optional[list] = None) -> dict:
    """The runner's state delta for the turn's setup record (``state``: the turn's final state,
    ``posts``: its board after the merge): its receipt cards logged on the turn's reply (stamped just
    before it, ``sessions/action_cards`` binds them there), and the record cleared, so a later turn
    never folds it again. ``{}`` when the turn changed no setup. ``setup``: the entries the receipt
    compares — the undo record's ``setup`` half (``post_undo.change_delta``), whose before-state of a
    post the turn also edited is the board the turn started with, so an edit's own version made in the
    same turn ("make it shorter and only for X") is listed and focused too; None: the raw record."""
    from app.agents.graph.pipeline.setup_undo import TURN_SETUP_UNDO_KEY
    from app.agents.graph.schedule_cards import ACTION_CARDS_LOG_MAX
    from app.agents.shared.constants import ACTION_CARDS_LOG_KEY

    entries = setup
    setup = state.get(TURN_SETUP_UNDO_KEY)
    if not setup:
        return {}
    delta: dict[str, Any] = {TURN_SETUP_UNDO_KEY: None}
    cards = setup_cards(state, posts, setup if entries is None else entries)
    if cards and reply_ts is not None:
        log = list(state.get(ACTION_CARDS_LOG_KEY) or [])
        log.append({"ts": reply_ts - 0.001, "cards": cards})
        delta[ACTION_CARDS_LOG_KEY] = log[-ACTION_CARDS_LOG_MAX:]
    return delta


__all__ = ["SETUP_CARD_KIND", "UNDO_RECORD_KEY", "card_focus", "post_changes", "setup_cards", "turn_setup_delta"]
