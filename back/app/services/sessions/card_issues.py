"""What holds a chat post card back, per ticked account, from the server's own gates.

The card's "N issues" popover is computed in the browser (``front/.../sessionPostIssues.ts``), so it reacts
while the user types. The agent reads the same card here: each account the card goes to — its picker's
accounts (``post_limits.card_account_ids``, the one resolver) plus any account a delivery of it
is queued on or went out to (the card keeps those ticked) — run through ``publish/preflight.preflight``
over an unsaved in-memory ``Post`` built from the board post (nothing is written), its media read from the
DB post the card's media live on (``sessions.posts.card_post_id``). Each issue is ``{code, field, message,
account_id, kind}``; ``kind`` is the popover's fix (text, settings, media, reconnect, accounts).

Left out, as the popover leaves them out: the money gates (plan cap, credits, in flight), a plan-paused
account (``connection_suspended``, a slot cap); an account already out or publishing (past every gate). The parity contract with the popover
is the same verdict, not the same rows: the same accounts blocked, each for the same kind, the browser's one
row per account among these (the server names every missing setting; the browser its first). Ghost on a
thread is the one the browser shows as a greyed switch and the server refuses: a settings issue here.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

#: Preflight gates the card's popover never lists (module docstring).
LEFT_OUT = frozenset({
    "scheduled_posts_limit", "publishing_limit", "credit_limit", "trial_limit", "too_many_in_progress",
    "connection_suspended", "not_found",
})
#: The issue a card on no account has (the popover's "Pick a channel").
NO_CHANNEL = "no_channel"
#: Codes only reconnecting the account clears.
RECONNECT = frozenset({"reconnect_required", "reauth_required", "x_reauth_required"})
#: Delivery statuses that keep an account ticked on the card, and the lock each is.
_LOCKS = {"pending": "queued", "reminded": "queued", "publishing": "publishing", "published": "published"}
#: Locks past every gate: the account's issues are not listed.
_SENT = ("publishing", "published")


def issue_kind(code: str, field: str) -> str:
    """The popover's fix for an issue, from its code and field (structured, never its message)."""
    if code == NO_CHANNEL:
        return "accounts"
    if code in RECONNECT:
        return "reconnect"
    if code == "network_paused":
        return "accounts"
    if code.startswith("ghost_") or field.startswith("settings.") or code == "setting_required":
        return "settings"
    if field.startswith("media"):
        return "media"
    return "text"


def _uuid(value: Any) -> Optional[uuid.UUID]:
    try:
        return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def card_post(db, user, state: Mapping[str, Any], session_post: Mapping[str, Any]):
    """The board post as an unsaved ``Post`` (never added to the session): its text and parts as the card
    shows them, its main account, settings and versions, its id the DB post its media live on (so the media
    gates read them) and each later part on that post's segment of its place."""
    from app.agents.tools.post_limits import main_account_id
    from app.models.post import Post
    from app.models.post_segment import PostSegment
    from app.services.sessions.post_updates import thread_parts
    from app.services.sessions.posts import card_post_id

    parts = [str(p or "") for p in thread_parts(session_post.get("parts")) or [session_post.get("post")]]
    media_id = _uuid(card_post_id(db, user, dict(session_post)))
    segment_ids = dict(db.query(PostSegment.position, PostSegment.id).filter(
        PostSegment.post_id == media_id).all()) if media_id else {}
    post = Post(
        id=media_id or uuid.uuid4(), user_id=user.id, content=parts[0], status="draft",
        social_connection_id=_uuid(main_account_id(state, session_post)),
        topic_tag=session_post.get("topic_tag"), community_id=session_post.get("community_id"),
        share_with_followers=bool(session_post.get("share_with_followers", True)),
        is_ghost=bool(session_post.get("is_ghost") or False), is_thread=len(parts) > 1,
        per_connection_settings={str(k): dict(v) for k, v in (session_post.get("per_connection_settings") or {}).items()
                                 if isinstance(v, Mapping)},
    )
    post.segments = [PostSegment(id=segment_ids.get(n) or uuid.uuid4(), post_id=post.id, user_id=user.id, position=n,
                                 content=text) for n, text in enumerate(parts[1:], 1)]
    return post


def _delivery_post_ids(session_post: Mapping[str, Any]) -> list[uuid.UUID]:
    """The DB posts a board card's deliveries hang on: its saved draft and its shadow."""
    return [i for i in (_uuid(session_post.get(k)) for k in ("saved_draft_id", "db_post_id")) if i]


def _lock_rows(db, user, post_ids: list[uuid.UUID]) -> list:
    from app.models.scheduled_post import ScheduledPost

    return db.query(ScheduledPost).filter(ScheduledPost.user_id == user.id, ScheduledPost.post_id.in_(post_ids),
                                          ScheduledPost.status.in_((*_LOCKS, "failed"))).all()


def failed_publishes(db, user, post_ids: list[uuid.UUID]) -> list:
    """Each failed Publish now (``PublishTask``) of ``post_ids`` that still waits on the user (the "failed publishes"
    badge's rule), the latest last."""
    from app.models.publish_task import PublishTask
    from app.services.delivery_supersede import live_task_failure_clause, task_attempt_time

    return sorted(db.query(PublishTask).filter(PublishTask.user_id == user.id, PublishTask.post_id.in_(post_ids),
                                               live_task_failure_clause()).all(), key=task_attempt_time)


def _direct_sends(db, user, post_ids: list[uuid.UUID]) -> list:
    """The Publish now deliveries of ``post_ids`` that went out or are going, those that went out last."""
    from app.models.publish_task import PublishTask

    tasks = db.query(PublishTask).filter(
        PublishTask.user_id == user.id, PublishTask.post_id.in_(post_ids), PublishTask.social_connection_id.isnot(None),
        PublishTask.status.in_(("pending", "publishing", "success"))).all()
    return sorted(tasks, key=lambda t: t.status != "success")


def _latest_locks(rows: list, failed_tasks: list) -> dict[str, dict]:
    """Each account's latest delivery among ``rows`` as its lock (:func:`card_locks`); one with none and a failed
    Publish now is failed."""
    out: dict[str, dict] = {}
    for row in sorted(rows, key=lambda r: r.updated_at or r.scheduled_at):
        at = row.scheduled_at
        at = (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).isoformat() if at else None
        out[str(row.social_connection_id)] = ({"lock": _LOCKS[row.status], "at": at} if row.status in _LOCKS
                                             else {"lock": None, "failed": True, "at": at})
    for task in failed_tasks:
        out.setdefault(str(task.social_connection_id), {"lock": None, "failed": True})
    return out


def card_locks(db, user, session_post: Mapping[str, Any]) -> dict[str, dict]:
    """``{account id: {"lock": queued|publishing|published, "at": iso}}`` — the card's deliveries (its saved
    draft's and its shadow's), the latest per account; a failed one is ``{"lock": None, "failed": True}``."""
    ids = _delivery_post_ids(session_post)
    return _latest_locks(_lock_rows(db, user, ids), failed_publishes(db, user, ids)) if ids else {}


def _failure_texts(db, user, session_post: Mapping[str, Any], locks: dict) -> dict[str, str]:
    """``{account id: why its delivery failed}`` of the card's failed accounts, as each row's fixed public text
    (``publish/error_summary``): the failed delivery ``locks`` reads, else the failed Publish now."""
    from app.services.publish.error_summary import public_delivery_error

    if not any(lock.get("failed") for lock in locks.values()):
        return {}
    ids = _delivery_post_ids(session_post)
    rows = sorted((r for r in _lock_rows(db, user, ids) if r.status == "failed"),
                  key=lambda r: r.updated_at or r.scheduled_at)
    latest = {str(r.social_connection_id): r for r in [*failed_publishes(db, user, ids), *rows]}
    return {cid: text for cid, r in latest.items() if (locks.get(cid) or {}).get("failed")
            and (text := public_delivery_error(r.failure_code, r.last_error, r.status, r.media_reason))}


def board_locks(db, user, posts: list) -> dict[str, dict[str, dict]]:
    """:func:`card_locks` of every board post in one read: ``{board post id: {account id: lock}}``, a post with
    no delivery left out (the chat's board shows each account's delivery state), and its Publish now
    sends, which :func:`card_locks` leaves to the claims: unread, the agent took a post that was live for a draft
    and answered "updated" to a comment asked under it."""
    wanted = {str(p.get("id")): _delivery_post_ids(p) for p in posts if isinstance(p, Mapping) and p.get("id")}
    every = list({i for ids in wanted.values() for i in ids})
    rows = _lock_rows(db, user, every) if every else []
    failed = failed_publishes(db, user, every) if every else []
    direct = _direct_sends(db, user, every) if every else []
    out = {}
    for sid, ids in wanted.items():
        locks = _latest_locks([r for r in rows if r.post_id in ids], [f for f in failed if f.post_id in ids])
        for task in direct:
            cid = str(task.social_connection_id)
            if task.post_id in ids and not (locks.get(cid) or {}).get("lock"):  # a queued copy is the news
                locks[cid] = {"lock": "published" if task.status == "success" else "publishing", "at": None}
        if locks:
            out[sid] = locks
    return out


def load_board_locks(user_id: Any, posts: list) -> Optional[dict[str, dict[str, dict]]]:
    """:func:`board_locks` in its own session (worker thread), rolled back: it reads only. Any failure is logged
    and gives None: the board is then listed with no delivery state, the turn goes on."""
    import logging

    from app.database import SessionLocal
    from app.models.user import User

    if not _uuid(user_id) or not posts:
        return {}
    db = None
    try:
        db = SessionLocal()
        user = db.get(User, _uuid(user_id))
        return board_locks(db, user, posts) if user is not None else {}
    except Exception:  # noqa: BLE001 — a delivery state the board lacks never fails the turn
        logging.getLogger(__name__).exception("[CARD] the board's delivery states were not read")
        return None
    finally:
        if db is not None:
            db.rollback()
            db.close()


def card_accounts(db, user, state: Mapping[str, Any], session_post: Mapping[str, Any],
                  locks: Optional[dict] = None) -> list[str]:
    """The accounts the card goes to: its picker's (``post_limits.card_account_ids``), then any
    a delivery keeps ticked (queued, publishing or out)."""
    from app.agents.tools.post_limits import card_account_ids

    locks = card_locks(db, user, session_post) if locks is None else locks
    held = [cid for cid, lock in locks.items() if lock.get("lock")]
    return list(dict.fromkeys([*card_account_ids(state, session_post), *held]))


def _setting_message(conn, field: str) -> str:
    """"choose its Privacy Status in its settings" — the field's own schema title (``setting_required``)."""
    from app.services.networks.registry import PROVIDERS

    name = field.removeprefix("settings.")
    provider = PROVIDERS.get(conn.platform)
    spec = ((provider.settings_schema().get("properties") or {}).get(name) or {}) if provider else {}
    return f"choose its {spec.get('title') or name.replace('_', ' ')} in its settings"


def account_issues(db, user, post, conn, *, scheduled_at: Optional[datetime] = None) -> list[dict]:
    """Every gate ``post`` fails on ``conn`` but the left-out ones (module docstring), each once. A read: its
    preflight runs as no generation's (``generation_scope.bound(None)``), so the credit gate it leaves out notes
    no refusal on the generation whose turn reads the card (a draft-only run ended
    ``partial``/``credit_limit``); a schedule asked is refused by its own preflight, which still notes it."""
    from app.services import generation_scope
    from app.services.post_delivery_validation import collect_part_issues
    from app.services.post_variants import effective_connection_settings, effective_post_parts
    from app.services.publish.preflight import preflight

    with generation_scope.bound(None):
        found = [(i.code, i.field, i.message) for i in preflight(db, user, post, conn, scheduled_at=scheduled_at).issues]
    parts = effective_post_parts(post, conn)
    if len(parts) > 1 and effective_connection_settings(post, conn.id)["is_ghost"]:
        # A ghost delivery sends part 1 alone (``post_plan``), so preflight never sees the thread a ghost
        # post may not be: the network's own text gate over the whole thread says it.
        found += [(i.code, i.field, i.message) for i in collect_part_issues(post, conn, parts,
                                                                            require_publish_permissions=False)
                  if i.code.startswith("ghost_")]
    out, seen = [], set()
    for code, field, message in found:
        if code in LEFT_OUT or (code, field) in seen:
            continue
        seen.add((code, field))
        if code == "setting_required":
            message = _setting_message(conn, field)
        out.append({"code": code, "field": field, "message": str(message or ""), "account_id": str(conn.id),
                    "kind": issue_kind(code, field)})
    return out


def card_issues(db, user, state: Mapping[str, Any], session_post: Mapping[str, Any], *,
                accounts: Optional[list[str]] = None, locks: Optional[dict] = None) -> list[dict]:
    """Every issue of a board post, per ticked account (``accounts`` narrows them; module docstring); a
    card on no account has one, :data:`NO_CHANNEL`."""
    from app.models.social_connection import SocialConnection

    locks = card_locks(db, user, session_post) if locks is None else locks
    ticked = card_accounts(db, user, state, session_post, locks)
    if not ticked:
        return [{"code": NO_CHANNEL, "field": "connection_id", "message": "Pick a channel", "account_id": None,
                 "kind": "accounts"}]
    wanted = [cid for cid in ticked if (accounts is None or cid in accounts)
              and (locks.get(cid) or {}).get("lock") not in _SENT]
    ids = [u for u in (_uuid(c) for c in wanted) if u]
    rows = {str(c.id): c for c in db.query(SocialConnection).filter(
        SocialConnection.user_id == user.id, SocialConnection.id.in_(ids)).all()} if ids else {}
    post = card_post(db, user, state, session_post)
    now = datetime.now(timezone.utc)
    out: list[dict] = []
    for cid in wanted:
        if cid in rows:
            at = (locks.get(cid) or {}).get("at") if (locks.get(cid) or {}).get("lock") == "queued" else None
            out += account_issues(db, user, post, rows[cid], scheduled_at=datetime.fromisoformat(at) if at else now)
    return out


def over_write_limit(db, user, state: Mapping[str, Any], session_post: Mapping[str, Any], issues: list[dict], *,
                     accounts: Optional[list[str]] = None, locks: Optional[dict] = None) -> list[dict]:
    """The card's accounts (``accounts`` narrows them) whose text is over the limit to write for, as the card counts
    it, and not a text_too_long issue — ``{account_id, length, limit, parts}``, the longest part's length: an X account
    whose plan X never told us is refused past 25,000 only, and its 280 was "nothing to fix".
    Only networks that take threads: one that does not sends part 1 alone (never the later parts ``account_texts``
    holds) and its one limit is its publish limit."""
    from app.models.social_connection import SocialConnection
    from app.services.post_length import connection_limit, post_length
    from app.services.sessions.post_fit import account_texts
    from app.services.threads_util import can_thread

    locks = card_locks(db, user, session_post) if locks is None else locks
    known = {str(i.get("account_id")) for i in issues if i.get("code") == "text_too_long"}
    out: list[dict] = []
    for cid in card_accounts(db, user, state, session_post, locks):
        if cid in known or (accounts is not None and cid not in accounts) \
                or (locks.get(cid) or {}).get("lock") in _SENT:
            continue
        conn = db.get(SocialConnection, _uuid(cid)) if _uuid(cid) else None
        if conn is None or conn.user_id != user.id or not can_thread(conn.platform):
            continue
        cap, texts = connection_limit(conn), account_texts(session_post, cid)[0]
        longest = max((post_length(conn.platform, text or "", conn) for text in texts), default=0)
        if longest > cap:
            out.append({"account_id": cid, "length": longest, "limit": cap, "parts": len(texts)})
    return out


def card_facts(db, user, state: Mapping[str, Any]) -> list[dict]:
    """Per board post (in board order) what its card shows, for the schedule planner (``schedule_targets``):
    ``{"accounts": [{"id", "primary", "text": own|shared, "settings": {non-default}, "lock", "at",
    "failed", "error": why it failed}], "issues": [...], "over": :func:`over_write_limit`, when any}``. A post whose facts cannot be read gets ``{}`` (logged), never a failed turn."""
    import logging

    from app.agents.tools.post_limits import main_account_id
    from app.services.post_variants import has_own_version

    out = []
    for session_post in [p for p in state.get("posts") or [] if isinstance(p, dict)]:
        try:
            locks = card_locks(db, user, session_post)
            errors = _failure_texts(db, user, session_post, locks)
            main = main_account_id(state, session_post)
            pcs = session_post.get("per_connection_settings") or {}
            accounts = [{"id": cid, "primary": cid == main,
                         "text": "own" if has_own_version(pcs.get(cid)) else "shared",
                         "settings": non_default_settings(db, user, cid, pcs.get(cid)),
                         **{k: v for k, v in (locks.get(cid) or {}).items() if v},
                         **({"error": errors[cid]} if cid in errors else {})}
                        for cid in card_accounts(db, user, state, session_post, locks)]
            issues = card_issues(db, user, state, session_post, locks=locks)
            over = over_write_limit(db, user, state, session_post, issues, locks=locks)
            out.append({"accounts": accounts, "issues": issues, **({"over": over} if over else {})})
        except Exception:  # noqa: BLE001 — a fact the planner lacks never fails the turn
            logging.getLogger(__name__).exception("[CARD] facts of board post %s not read", session_post.get("id"))
            db.rollback()
            out.append({})
    return out


#: Most board posts whose card the planner reads (each costs a preflight per account).
FACTS_MAX_POSTS = 10


def load_card_facts(user_id: Any, state: Mapping[str, Any]) -> list[dict]:
    """:func:`card_facts` in its own session (worker thread), rolled back whatever ran: it reads only. Any
    failure is logged and gives none: the planner then plans without the card's facts."""
    import logging

    from app.database import SessionLocal
    from app.models.user import User

    db = None
    try:
        db = SessionLocal()
        user = db.get(User, _uuid(user_id)) if _uuid(user_id) else None
        if user is None:
            return []
        posts = [p for p in state.get("posts") or [] if isinstance(p, dict)][:FACTS_MAX_POSTS]
        # The turn's ADK ``State`` is no Mapping: its plain copy (value + this turn's delta), never written back.
        base = state.to_dict() if hasattr(state, "to_dict") else dict(state)
        return card_facts(db, user, {**base, "posts": posts})
    except Exception:  # noqa: BLE001 — facts the planner lacks never fail the turn
        logging.getLogger(__name__).exception("[CARD] the board's card facts were not read")
        return []
    finally:
        if db is not None:
            db.rollback()
            db.close()


def non_default_settings(db, user, connection_id: str, entry: Any) -> dict:
    """The account's settings that differ from its network's defaults (its settings model's)."""
    from app.models.social_connection import SocialConnection
    from app.services.networks.registry import PROVIDERS

    if not isinstance(entry, Mapping) or not (cid := _uuid(connection_id)):
        return {}
    platform = db.query(SocialConnection.platform).filter(SocialConnection.id == cid,
                                                         SocialConnection.user_id == user.id).scalar()
    provider = PROVIDERS.get(platform or "")
    if provider is None:
        return {}
    fields = provider.settings_model.model_fields
    out = {}
    for key, info in fields.items():
        if key in entry and entry[key] not in (None, "", []) and (info.is_required() or entry[key] != info.default):
            out[key] = entry[key]
    return out


__all__ = ["FACTS_MAX_POSTS", "LEFT_OUT", "NO_CHANNEL", "account_issues", "board_locks", "card_accounts", "card_facts",
           "card_issues", "card_locks", "card_post", "failed_publishes", "issue_kind", "load_board_locks",
           "load_card_facts", "non_default_settings", "over_write_limit"]
