"""A saved card follows its draft when the draft moved on its own.

Once saved, a board card IS its draft (``sessions/posts.card_draft``). The Calendar
composer edits that draft through ``PUT /api/posts/{id}``, which writes only the
posts row: the board post kept the old text, marked saved (``saved_revision ==
updated_at``), and the next chat edit edited that stale text and wrote it back onto
the draft (``edit_drafts.write_saved_drafts``) — the composer's edit lost.

So every reader of the board pulls such a draft into its board post first: the
turn's start (``graph/posts_workflow.posts_entry_node``, the same read that drops
gone drafts), a card edit (``sessions/posts.update_session_post``) and the session
GET (``sessions/detail.build_session_detail``, display only). :func:`draft_card`
reads the draft row as board fields; :func:`pull_drafts` is the pure decision:

* the board post is not behind its draft and differs from it (text, parts, main
  account, per-account settings — versions, targets, title, tags) → the draft's
  fields go onto the board post, ``updated_at`` bumped and ``saved_revision`` set to
  it, so nothing is written back; an account whose own text the composer changed is
  marked the user's own (``post_updates.OWN_VERSIONS_KEY``), the post's marks kept.
  No History entry: the composer wrote it, not the chat; the next edit's own snapshot keeps the draft's state as its "before".
* the board post is behind (chat work a refused write left only in the chat, a
  restore or a replacement still to write) → the board stands and its write goes on,
  unless the draft also moved since the turn last saw it (``draft_seen``, a digest of
  the draft every turn start records): then both moved, the draft — the user's newer
  manual edit — wins on the card, and the board's unsaved version goes to the
  card's History (:data:`PULLED_KEY`, which undo skips), never dropped.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Mapping, Optional
from uuid import UUID, uuid4

#: The digest of the draft as the last turn start saw it: ``{"id": draft id, "digest": hex}``.
DRAFT_SEEN_KEY = "draft_seen"
#: Marks the History entry a pull archived (the board's unsaved version): not a chat change.
PULLED_KEY = "pulled_from_draft"


def draft_card(row: Any) -> dict:
    """A draft row (``models.post.Post``, segments loaded) as the board fields a card holds."""
    from app.services.post_variants import draft_main

    main, settings = draft_main(row)
    segments = sorted(getattr(row, "segments", None) or [], key=lambda s: s.position)
    parts = [row.content or ""] + [s.content or "" for s in segments]
    return {
        "id": str(row.id),
        "parts": parts,
        "part_delays": [None, *[getattr(s, "delay_seconds", None) for s in segments]],
        "is_thread": bool(getattr(row, "is_thread", False)) or len(parts) > 1,
        "social_connection_id": main,
        "per_connection_settings": deepcopy(settings),
    }


def _parts(parts: Any, text: Any, *, keep_empty: bool = False) -> list[str]:
    """Parts as a save writes them (``posts.strings_to_parts``): right-stripped, blanks dropped; one part is the
    post's own text where it has one."""
    cleaned = [str(p).rstrip() for p in parts or [] if isinstance(p, str) and (p.strip() or keep_empty)]
    own = str(text or "").rstrip()
    return cleaned if len(cleaned) > 1 or (cleaned and not own.strip()) else [own]


def _default(key: str, value: Any) -> bool:
    return value is None or (key == "share_with_followers" and value is True) or (
        key == "is_ghost" and value is False) or (key == "target" and value is not True)


def _settings(settings: Any) -> dict:
    """Per-account settings as compared: account keys only, no null or default values."""
    out: dict = {}
    for raw_id, entry in (settings or {}).items():
        try:
            key = str(UUID(str(raw_id)))
        except (TypeError, ValueError):
            continue
        if not isinstance(entry, Mapping):
            continue
        kept = {k: v for k, v in entry.items() if not _default(k, v)}
        if kept:
            out[key] = kept
    return out


def parked(post: Mapping, *mains: Any) -> dict:
    """The board post's own versions of accounts it is not on now — unticked (no ``target`` mark) and not its
    main one (``mains``): kept on the card alone, never on its draft (a draft reads an account's own version as
    one it goes to, ``post_variants.draft_target_ids``), so ticking the account again brings its text back
    (round 4: a "Write for" off and on wiped a saved draft's X version)."""
    from app.services.post_variants import has_own_version

    skip = {str(m) for m in mains if m}
    return {str(k): deepcopy(e) for k, e in (post.get("per_connection_settings") or {}).items()
            if str(k) not in skip and isinstance(e, Mapping) and e.get("target") is not True and has_own_version(e)}


def _main(state: Mapping, post: Mapping) -> Optional[str]:
    from app.services.studio_drafts import card_connection_id

    main = card_connection_id(state, post)
    return str(main) if main else None


def _board_shape(state: Mapping, post: Mapping) -> dict:
    main = _main(state, post)
    kept = parked(post, main)
    settings = {k: v for k, v in (post.get("per_connection_settings") or {}).items() if str(k) not in kept}
    return {"parts": _parts(post.get("parts"), post.get("post"), keep_empty=post.get("part_delays") is not None), "main": main, "settings": _settings(settings),
            "delays": list(post.get("part_delays") or [None] * len(_parts(post.get("parts"), post.get("post"), keep_empty=post.get("part_delays") is not None)))}


def _draft_shape(fields: Mapping) -> dict:
    return {"parts": _parts(fields.get("parts"), None, keep_empty=fields.get("part_delays") is not None), "main": fields.get("social_connection_id"),
            "settings": _settings(fields.get("per_connection_settings")),
            "delays": list(fields.get("part_delays") or [None] * len(_parts(fields.get("parts"), None, keep_empty=fields.get("part_delays") is not None)))}


def digest(fields: Mapping) -> str:
    """The draft's content as one hash (:data:`DRAFT_SEEN_KEY`)."""
    raw = json.dumps(_draft_shape(fields), sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def differs(state: Mapping, post: Mapping, fields: Mapping) -> bool:
    """Whether the board post holds other content than its draft."""
    return _board_shape(state, post) != _draft_shape(fields)


def _behind(post: Mapping) -> bool:
    return post.get("saved_revision") != post.get("updated_at")


def _pulled(post: dict, fields: Mapping, now: str) -> dict:
    parts = _parts(fields.get("parts"), None, keep_empty=fields.get("part_delays") is not None)
    out = {
        **post,
        "post": parts[0],
        "parts": parts if len(parts) > 1 else None,
        "part_delays": fields.get("part_delays"),
        "is_thread": bool(fields.get("is_thread")) or len(parts) > 1,
        "social_connection_id": fields.get("social_connection_id"),
        # The draft's accounts, and the card's own versions of accounts on neither (:func:`parked`).
        "per_connection_settings": {
            **{k: v for k, v in parked(post, post.get("social_connection_id"), fields.get("social_connection_id")).items()
               if k not in {str(x) for x in (fields.get("per_connection_settings") or {})}},
            **deepcopy(fields.get("per_connection_settings") or {})},
        "updated_at": now,
        "saved_revision": now,
    }
    if fields.get("social_connection_id"):
        out.pop("accounts_cleared", None)
    else:
        out["accounts_cleared"] = True  # a draft for no account: the card is for none, not the chat's
    return out


def _hand_versions(before: Mapping, post: dict) -> dict:
    """``post`` pulled over ``before``, each account whose own text the pull changed marked the user's own:
    a later edit of the shared text never re-adapts a version typed in the Calendar composer.
    A board that was behind too: a text there the chat wrote and the draft never got may be marked with it,
    and a version marked by mistake is only left as it is."""
    from app.services.post_variants import has_own_version
    from app.services.sessions.post_updates import OWN_VERSIONS_KEY, marked_own, own_text

    old, new = before.get("per_connection_settings") or {}, post.get("per_connection_settings") or {}
    typed = [str(k) for k, e in new.items() if has_own_version(e) and own_text(e) != own_text(old.get(k))]
    marks = marked_own(post, add=typed)
    if marks == list(post.get(OWN_VERSIONS_KEY) or []):
        return post
    return {**post, OWN_VERSIONS_KEY: marks} if marks else {k: v for k, v in post.items() if k != OWN_VERSIONS_KEY}


def _history_entry(post: Mapping, now: str) -> dict:
    """The board's unsaved version as a History entry (the shape a hand edit archives)."""
    return {
        "id": str(uuid4()),
        "post": post.get("post", ""),
        "parts": post.get("parts"),
        "part_delays": post.get("part_delays"),
        "is_thread": bool(post.get("is_thread")),
        "created_at": post.get("created_at", now),
        "updated_at": post.get("updated_at", now),
        "archived_at": now,
        "original_post_id": post.get("id"),
        "model": post.get("model"),
        "parent_id": post.get("parent_id"),
        "topic_tag": post.get("topic_tag"),
        "community_id": post.get("community_id"),
        "share_with_followers": bool(post.get("share_with_followers", True)),
        "is_ghost": bool(post.get("is_ghost", False)),
        "social_connection_id": post.get("social_connection_id"),
        "accounts_cleared": bool(post.get("accounts_cleared")),
        "event_date": post.get("event_date"),
        "per_connection_settings": dict(post.get("per_connection_settings") or {}),
        PULLED_KEY: True,
    }


def pull_drafts(state: Mapping, drafts: Mapping[str, Mapping],
                now: Optional[str] = None) -> tuple[list, list[dict], list[str]]:
    """``(board posts, History entries to add, ids pulled)`` for ``state``'s board and
    ``drafts`` (``{board post id: draft_card(...)}``, its live saved drafts). Pure.
    Records ``draft_seen`` on each board post not behind; an unchanged board comes
    back equal to the input (the caller writes nothing)."""
    now = now or datetime.now(timezone.utc).isoformat()
    posts: list = []
    archived: list[dict] = []
    pulled: list[str] = []
    for post in state.get("posts") or []:
        fields = drafts.get(str(post.get("id"))) if isinstance(post, dict) else None
        if not fields or str(post.get("saved_draft_id") or "") != str(fields.get("id")):
            posts.append(post)
            continue
        seen = {"id": str(fields["id"]), "digest": digest(fields)}
        if not _behind(post):
            if differs(state, post, fields):
                post = _hand_versions(post, _pulled(post, fields, now))
                pulled.append(str(post.get("id")))
            if post.get(DRAFT_SEEN_KEY) != seen:
                post = {**post, DRAFT_SEEN_KEY: seen}
        else:
            last = post.get(DRAFT_SEEN_KEY)
            moved = isinstance(last, Mapping) and last.get("id") == seen["id"] and last.get("digest") != seen["digest"]
            if moved and differs(state, post, fields):
                archived.append(_history_entry(post, now))
                post = {**_hand_versions(post, _pulled(post, fields, now)), DRAFT_SEEN_KEY: seen}
                pulled.append(str(post.get("id")))
        posts.append(post)
    return posts, archived, pulled


def apply_pull(state: Any, drafts: Mapping[str, Mapping]) -> list[str]:
    """:func:`pull_drafts` written into the turn's state (its write lease): the board,
    and History when a both-moved card left its unsaved version there. Writes only
    what changed; the ids pulled."""
    if not drafts:
        return []
    snapshot = state.to_dict() if hasattr(state, "to_dict") else dict(state)  # ADK State, or a dict
    posts, archived, pulled = pull_drafts(snapshot, drafts)
    if posts != list(snapshot.get("posts") or []):
        state["posts"] = posts
    if archived:
        state["archived_posts"] = list(snapshot.get("archived_posts") or []) + archived
    if pulled:
        import logging

        logging.getLogger(__name__).info("[STUDIO] board: %d card(s) took their draft's edit", len(pulled))
    return pulled


__all__ = ["DRAFT_SEEN_KEY", "PULLED_KEY", "apply_pull", "differs", "digest", "draft_card", "pull_drafts"]
