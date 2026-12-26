"""The board and receipts as the calendar has them now.

A Studio board post saved as a draft is that draft (``saved_draft_id``), and a
reply's receipt names its deliveries (``scheduled_post_ids``). Both can change
after the turn that wrote them — a delivery publishes at its time or is cancelled
on the calendar, a draft is deleted there, a Publish now settles in the worker —
so the session's GET reads where they stand now (:func:`read_board`, one query
each, off the event loop) and :func:`apply_board` puts it on the response:

* a board post whose draft was deleted, or archived without going out, leaves
  the board; one that went out shows ``published`` (no Queue, no Publish); a
  queued one its next time (``queued`` only while still in the Queue's slot: a time
  picked since in Edit & Schedule reads ``scheduled``), a failed one ``failed``
  (``partial`` when a thread went out only in part: no Queue, only its Retry);
  one whose shadow its card's own "Post to …" sent reads that publish the same way;
  ``sent`` names each account already out, going or partly out (``board_sent``),
  ``published_post_id`` the post that went out;
* a receipt whose deliveries are no longer queued shows ``current``
  (``cancelled`` / ``published`` / ``publishing`` / ``failed``, no Cancel); each
  still-queued account's time now (``current_times``), and its Cancel takes back
  only the deliveries still at the time it gave them (``standing_ids``) — one an
  account moved since by another action is that action's; all moved reads
  ``moved`` with ``current_at``;
* a publish offer, or a pace refusal's "Schedule at", whose post has been queued,
  scheduled, sent or is sending since shows that as ``current`` (with
  ``current_at`` and ``current_connection_ids``): the chat draws it as that settled
  line, never a live Publish now or Schedule at again — after a reload the newest
  reply's offer used to come back live on a post already scheduled or published.
  Only the card's own accounts count: an offer for Bluesky on a post out on X stays live.

A saved draft that was edited outside Studio (the Calendar composer) shows on its
card as the draft now is (``drafts``, applied by ``sessions/detail`` through
``draft_pull.pull_drafts``; a turn's start writes it, :func:`turn_board`).

Every other session response carries the placement the SCHEDULE branch wrote
into state (``graph/pipeline/schedule_board.py``); only reads, never a write.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from pydantic import ValidationError

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.session import ChatMessage, SessionPost, SessionPostPlacement
from app.services.sessions.board_receipts import _current, _FOLLOWED, _LIVE, _MOVED_SECONDS, _utc
from app.services.sessions.board_sent import sent_accounts
from app.services.sessions.draft_pull import draft_card

logger = logging.getLogger(__name__)

#: The marker :func:`read_board` gives a board post whose draft is gone.
GONE = "gone"
#: Refusals whose card offers "Schedule at" (``schedule_finalize._PACE``).
_PACE_CODES = ("posting_too_often", "daily_post_limit", "duplicate_content")
#: Placements that settle a publish offer or a "Schedule at": the post is placed.
_PLACED = ("queued", "scheduled", "publishing", "published")


def _offers_a_placing(card) -> bool:
    """A card whose button places its post: a publish offer, a pace refusal's "Schedule at"."""
    if isinstance(card, dict):
        kind, code, post_id = card.get("kind"), card.get("code"), card.get("post_id")
    else:
        kind, code, post_id = card.kind, card.code, card.post_id
    return bool(post_id) and (kind == "publish_offer" or (kind == "failure" and code in _PACE_CODES))


def _card_post_ids(state: dict) -> list[UUID]:
    """The posts a publish offer or a "Schedule at" names (``_offers_a_placing``)."""
    ids: list[UUID] = []
    for entry in state.get(ACTION_CARDS_LOG_KEY) or []:
        for card in (entry or {}).get("cards") or [] if isinstance(entry, dict) else []:
            if isinstance(card, dict) and (_offers_a_placing(card) or card.get("kind") == "publish_status") and (pid := _uuid(card.get("post_id"))):
                ids.append(pid)
    return list(dict.fromkeys(ids))


def _uuid(value) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _receipt_delivery_ids(state: dict) -> list[UUID]:
    ids: list[UUID] = []
    for entry in state.get(ACTION_CARDS_LOG_KEY) or []:
        for card in (entry or {}).get("cards") or [] if isinstance(entry, dict) else []:
            if isinstance(card, dict) and card.get("kind") == "receipt" and card.get("action") in _FOLLOWED:
                ids += [i for i in (_uuid(raw) for raw in card.get("scheduled_post_ids") or []) if i]
    return list(dict.fromkeys(ids))


def _ids(rows) -> list[str]:
    return list(dict.fromkeys(str(r.social_connection_id) for r in rows if r.social_connection_id))


def _placement(post, rows: list, tasks: list, delivered: bool) -> Any:
    """A saved draft's standing (module docstring), or :data:`GONE`. ``rows`` are
    its scheduled deliveries, ``tasks`` its Publish now deliveries (``PublishTask``)."""
    if post is None:
        return GONE
    if post.status == "published" or (post.status == "archived" and delivered):
        out = [r for r in rows if r.status == "published"]
        return {
            "state": "published",
            # When it went out (a Publish now sends it before its queued time).
            "at": max(_utc(r.published_at or r.scheduled_at) for r in out).isoformat() if out else None,
            "connection_ids": _ids(out + [t for t in tasks if t.status == "success"]),
            "post_id": str(post.id),
        }
    if post.status == "archived":
        return GONE
    if any(t.status in ("pending", "publishing") for t in tasks):
        return {
            "state": "publishing", "at": None, "post_id": str(post.id),
            "connection_ids": _ids([t for t in tasks if t.status in ("pending", "publishing")]),
        }
    live = [r for r in rows if r.status in _LIVE or r.status == "publishing"]
    sent = [t for t in tasks if t.status == "success"]
    if sent and not live and all(t.status in ("success", "failed") for t in tasks):
        # Every Publish now delivery settled and one went out: the post is out, though
        # the batch has not archived it yet (a moment after the last result).
        return {"state": "published", "at": None, "connection_ids": _ids(sent), "post_id": str(post.id)}
    if live:
        return {
            "state": "publishing" if all(r.status == "publishing" for r in live) else "scheduled",
            "at": _utc(min(r.scheduled_at for r in live)).isoformat(),
            "connection_ids": list(dict.fromkeys(str(r.social_connection_id) for r in live)),
            "post_id": str(post.id),
            "times": [
                {"connection_id": str(r.social_connection_id), "at": _utc(r.scheduled_at).isoformat()}
                for r in sorted(live, key=lambda r: r.scheduled_at) if r.social_connection_id
            ],
        }
    failed = [r for r in rows + tasks if r.status == "failed"]
    if failed:
        # A thread that failed after some parts went live: only its Retry resumes it.
        partial = any(int(getattr(r, "published_part_count", 0) or 0) > 0 for r in failed)
        return {"state": "failed", "at": None, "post_id": str(post.id), "connection_ids": _ids(failed),
                "partial": partial}
    return {"state": "draft_saved", "at": None, "connection_ids": [], "post_id": str(post.id)}


def _settled_task(task) -> Any:
    """A Publish now delivery as the receipts see it: one still ``pending`` /
    ``publishing`` in the table whose worker already wrote its result (the Redis
    result ``GET /api/publish-tasks/status`` polls) reads that result's status —
    the row settles a moment later, and the card said Publishing meanwhile."""
    from types import SimpleNamespace

    if task.status not in ("pending", "publishing") or not task.celery_task_id:
        return task
    try:
        from app.services.task_redis import get_publish_result

        result = get_publish_result(str(task.celery_task_id))
    except Exception:  # noqa: BLE001 — a cache read; the row's own status stands
        return task
    status = (result or {}).get("status")
    if status not in ("success", "failed"):
        return task
    return SimpleNamespace(id=task.id, status=status, social_connection_id=task.social_connection_id,
                           published_part_count=task.published_part_count)


def _shadow_placements(db, user_id, shadows: dict, placements: dict, tasks: dict) -> None:
    """A board post whose shadow its card's own "Post to …" sent reads that Publish
    now as a saved draft's would (:func:`_placement` on the shadow's tasks):
    ``publishing`` while it is out (a thread waiting on its next part too),
    ``published`` once it went out, ``failed`` when it did not — ``partial`` when a
    thread went out only in part, whose card offers only the Retry that resumes it.
    A Queue, Post to or Edit & Schedule there would send a second copy. A saved
    draft's own placement that is gone, publishing, published or queued for another
    account stands (the shadow's accounts read on their tabs, ``sent``); a shadow's
    ``failed`` replaces it only when that thread is partly out. ``tasks``: every
    card post's Publish now deliveries, by post id."""
    from app.models.post import Post
    from app.services.post_status import was_ever_delivered

    shadow_ids = {sid for sid in shadows.values() if tasks.get(sid)}
    if not shadow_ids:
        return
    posts = {row.id: row for row in db.query(Post).filter(Post.user_id == user_id, Post.id.in_(shadow_ids)).all()}
    for session_post_id, shadow_id in shadows.items():
        post, current = posts.get(shadow_id), placements.get(session_post_id)
        if post is None or current == GONE or (
            isinstance(current, dict) and current.get("state") in ("publishing", "published", "queued", "scheduled")
        ):
            continue
        delivered = post.status == "archived" and was_ever_delivered(db, post.id, user_id)
        read = _placement(post, [], tasks.get(shadow_id, []), delivered)
        if not isinstance(read, dict) or read["state"] not in ("publishing", "published", "failed"):
            continue
        if isinstance(current, dict) and read["state"] == "failed" and not read.get("partial"):
            continue
        if isinstance(current, dict) and read["state"] != "failed":
            read["post_id"] = current["post_id"]  # a saved card keeps its draft's id; the Retry resumes the shadow
        placements[session_post_id] = read


def _mark_platform_deleted(db, placements: dict, saved: dict, shadows: dict, by_post: dict, tasks_by_post: dict) -> None:
    """A published card whose every copy that went out Postory has since deleted from its
    platform reads ``deleted``: its card said "Published" after "Delete from X"."""
    from app.services.posts.published import platform_deleted_ids

    out: dict[str, list] = {}
    for session_post_id, value in placements.items():
        if not isinstance(value, dict) or value.get("state") != "published":
            continue
        ids = [i for i in (saved.get(session_post_id), shadows.get(session_post_id)) if i]
        out[session_post_id] = [r.id for i in ids for r in by_post.get(i, []) if r.status == "published"] + [
            t.id for i in ids for t in tasks_by_post.get(i, []) if t.status == "success"
        ]
    gone = platform_deleted_ids(db, [d for ids in out.values() for d in ids])
    for session_post_id, ids in out.items():
        if ids and all(d in gone for d in ids):
            placements[session_post_id]["deleted"] = True


def read_board(state: dict) -> dict:
    """``{"placements": {session_post_id: placement | GONE}, "deliveries": {id: {status, at}}}``
    for the session's own user. Blocking: call it through ``run_off_loop``."""
    from app.database import SessionLocal
    from app.models.post import Post
    from app.models.publish_task import PublishTask
    from app.models.scheduled_post import ScheduledPost
    from app.services.post_status import was_ever_delivered
    from app.services.posts.guards import edit_version
    from app.services.publish_failure_codes import CANCELLED
    from app.services.publish.stop_waiting import COMMENT, what_waits
    from app.services.publish.waiting import next_part

    user_id = _uuid((state or {}).get("_user_id"))
    saved = {
        str(p.get("id")): sid
        for p in (state or {}).get("posts") or []
        if isinstance(p, dict) and (sid := _uuid(p.get("saved_draft_id")))
    }
    # The shadow a card's own "Post to …" publishes (``db_post_id``): once that
    # Publish now is out or went out, the card reads it (:func:`_shadow_placements`).
    shadows = {
        str(p.get("id")): sid
        for p in (state or {}).get("posts") or []
        if isinstance(p, dict) and (sid := _uuid(p.get("db_post_id")))
    }
    receipt_ids = _receipt_delivery_ids(state or {})
    # A card's post off the board (a calendar post) is read too, under its own key.
    for pid in _card_post_ids(state or {}):
        if pid not in saved.values():
            saved[f"post:{pid}"] = pid
    if user_id is None or not (saved or receipt_ids or shadows):
        return {"placements": {}, "deliveries": {}, "drafts": {}}
    db = SessionLocal()
    try:
        drafts = {
            row.id: row
            for row in db.query(Post).filter(Post.user_id == user_id, Post.id.in_(set(saved.values()))).all()
        } if saved else {}
        rows = db.query(ScheduledPost).filter(
            ScheduledPost.user_id == user_id,
            (ScheduledPost.post_id.in_(set(saved.values()))) | (ScheduledPost.id.in_(receipt_ids)),
        ).all()
        by_post: dict = {}
        for row in rows:
            by_post.setdefault(row.post_id, []).append(row)
        tasks_by_post: dict = {}
        publish_tasks: dict = {}
        publishes: dict = {}
        waiting: dict = {}
        stoppable: dict = {}
        for row in rows:
            if row.social_connection_id and what_waits(row) not in (None, COMMENT):
                stoppable.setdefault(row.post_id, {})[str(row.social_connection_id)] = str(row.post_id)
            if row.social_connection_id and (wait := next_part(row)):
                waiting.setdefault(row.post_id, {})[str(row.social_connection_id)] = wait.model_dump(mode="json")
        if saved or shadows:
            for task in db.query(PublishTask).filter(
                PublishTask.user_id == user_id, PublishTask.post_id.in_(set(saved.values()) | set(shadows.values())),
            ).order_by(PublishTask.attempt_started_at.desc().nulls_last(), PublishTask.created_at.desc(), PublishTask.id.desc()).all():
                if task.social_connection_id and task.celery_task_id:
                    publish_tasks.setdefault(str(task.post_id), {}).setdefault(str(task.social_connection_id), task.celery_task_id)
                    publishes.setdefault(task.post_id, {}).setdefault(str(task.social_connection_id), {
                        "task_id": task.celery_task_id, "connection_id": str(task.social_connection_id),
                        "at": _utc(task.created_at).isoformat(),
                    })
                if task.status == "failed" and task.failure_code == CANCELLED:
                    continue  # its user cancelled it before anything was posted: no failure, the card is a draft again
                settled = _settled_task(task)
                if task.social_connection_id and settled is task and (wait := next_part(task)):
                    waiting.setdefault(task.post_id, {})[str(task.social_connection_id)] = wait.model_dump(mode="json")
                if task.social_connection_id and settled is task and what_waits(task) not in (None, COMMENT):
                    stoppable.setdefault(task.post_id, {})[str(task.social_connection_id)] = str(task.post_id)
                tasks_by_post.setdefault(task.post_id, []).append(settled)
        placements = {}
        # Each board post's live draft as board fields: a draft the composer edited
        # since is pulled onto its card (``draft_pull``).
        cards: dict = {}
        # And each one's edit version as read now: a turn's write onto it is guarded by it
        # (``edit_drafts``).
        versions: dict = {}
        for session_post_id, draft_id in saved.items():
            post = drafts.get(draft_id)
            delivered = post is not None and post.status == "archived" and was_ever_delivered(db, post.id, user_id)
            placements[session_post_id] = _placement(
                post, by_post.get(draft_id, []), tasks_by_post.get(draft_id, []), delivered,
            )
            if post is not None and post.status in ("draft", "scheduled") and not session_post_id.startswith("post:"):
                cards[session_post_id] = draft_card(post)
                versions[str(post.id)] = edit_version(post)
        shadow_delays = {pid: [None, *[s.delay_seconds for s in sorted(row.segments, key=lambda s: s.position)]]
                         for row in db.query(Post).filter(Post.user_id == user_id, Post.id.in_(set(shadows.values()))).all()
                         for pid, sid in shadows.items() if sid == row.id and pid not in cards}
        _shadow_placements(db, user_id, shadows, placements, tasks_by_post)
        _mark_platform_deleted(db, placements, saved, shadows, by_post, tasks_by_post)
        for session_post_id, value in placements.items():
            ids = [saved.get(session_post_id), shadows.get(session_post_id)]
            sent = sent_accounts([t for i in ids if i for t in tasks_by_post.get(i, [])], by_post.get(ids[0], []))
            if isinstance(value, dict) and sent:
                value["sent"] = sent
                # The post that really went out, the saved draft or the shadow: Open on the
                # card and "Add a comment…" act on it (``post_id`` may name the other one).
                live = next((str(i) for i in ids if i and "published" in sent_accounts(
                    tasks_by_post.get(i, []), by_post.get(i, [])).values()), None)
                if live:
                    value["published_post_id"] = live
            if isinstance(value, dict):
                # The saved draft's and the shadow's, the newest of each account.
                own = [p for i in ids if i for p in publishes.get(i, {}).values()]
                newest = {p["connection_id"]: p for p in sorted(own, key=lambda p: p["at"])}
                if newest:
                    value["publishes"] = sorted(newest.values(), key=lambda p: p["at"])
                if waits := {c: w for i in ids if i for c, w in waiting.get(i, {}).items()}:
                    value["waiting"] = waits
                if stops := {c: p for i in ids if i for c, p in stoppable.get(i, {}).items()}:
                    value["stoppable"] = stops
        # A cancel deletes its row: a receipt's delivery no longer there was cancelled.
        deliveries = {str(i): {"status": "cancelled", "at": None} for i in receipt_ids}
        deliveries.update({
            str(row.id): {
                "status": row.status,
                "at": _utc(row.published_at if row.status == "published" and row.published_at else row.scheduled_at),
                "connection_id": str(row.social_connection_id) if row.social_connection_id else None,
            }
            for row in rows if row.id in set(receipt_ids)
        })
        return {"placements": placements, "deliveries": deliveries, "drafts": cards, "versions": versions, "publish_tasks": publish_tasks, "shadow_delays": shadow_delays}
    except Exception:  # noqa: BLE001 — a failed read keeps the state's view, never the page
        logger.exception("[STUDIO] board read failed")
        db.rollback()
        return {"placements": {}, "deliveries": {}, "drafts": {}}
    finally:
        db.close()


def turn_board(state: dict) -> dict:
    """What a turn's start needs of the calendar, in one read: ``gone`` — the board
    posts whose saved draft is gone (:data:`GONE`, which the GET hides) —, ``drafts`` —
    each live saved draft as board fields (``draft_pull.apply_pull``) — and ``versions``
    — each one's ``posts.guards.edit_version``, ``{draft id: version}`` (``edit_drafts``).
    Blocking: call it off the event loop."""
    if not any(isinstance(p, dict) and (p.get("saved_draft_id") or p.get("db_post_id")) for p in (state or {}).get("posts") or []):
        return {"gone": [], "drafts": {}, "versions": {}}
    try:
        board = read_board(state)
    except Exception:  # noqa: BLE001 — a failed read keeps the board as it is, never the turn
        logger.exception("[STUDIO] board read before the turn failed")
        return {"gone": [], "drafts": {}, "versions": {}}
    placements = board.get("placements") or {}
    gone = [pid for pid, value in placements.items() if value == GONE and not pid.startswith("post:")]
    return {"gone": gone, "drafts": board.get("drafts") or {}, "versions": board.get("versions") or {}, "shadow_delays": board.get("shadow_delays") or {}}


def gone_post_ids(state: dict) -> list[str]:
    """The board posts whose saved draft is gone (:func:`turn_board`). Blocking."""
    return turn_board(state)["gone"]


def drop_board_posts(state: Any, ids: list[str]) -> None:
    """Take ``ids`` off the turn's board, and their selection with them: the planners
    and target resolvers number the board the user sees, never a post deleted outside
    Studio. Run at the turn's start, inside the run (its write lease)."""
    if not ids:
        return
    gone = {str(i) for i in ids}
    state["posts"] = [p for p in state.get("posts") or [] if not (isinstance(p, dict) and str(p.get("id")) in gone)]
    from app.agents.shared.selection import drop_from_selection

    drop_from_selection(state, gone, replace=False)
    logger.info("[STUDIO] board: %d post(s) whose draft is gone left the board", len(gone))


def state_placements(posts: list[SessionPost], state: dict) -> list[SessionPost]:
    """Each board (or archived) post with the placement written into state — the SCHEDULE branch's, or
    the time a Remove post unscheduled (``post_archive``: its restore says when that time passed)."""
    cards = list((state or {}).get("archived_posts") or []) + list((state or {}).get("posts") or [])  # a live one wins
    raw = {str(p.get("id")): p.get("placement") for p in cards if isinstance(p, dict) and p.get("placement")}
    if not raw:
        return posts
    out = []
    for post in posts:
        value = raw.get(post.id)
        if value:
            try:
                post = post.model_copy(update={"placement": SessionPostPlacement.model_validate(value)})
            except ValidationError:
                pass
        out.append(post)
    return out


def _still_in_queue_slot(stored: Optional[SessionPostPlacement], read: dict) -> bool:
    """Whether the deliveries still sit in the slot a Queue gave them. The stored
    placement is the last chat action's; a time picked since in Edit & Schedule
    re-times the deliveries without writing it, so a stale ``queued`` stands only
    while every live delivery is still at its time — else the deliveries say
    ``scheduled``."""
    if stored is None or stored.state != "queued" or stored.at is None:
        return False
    slot = _utc(stored.at)
    times = [
        _utc(datetime.fromisoformat(str(t["at"]))) for t in read.get("times") or [] if t.get("at")
    ] or ([_utc(datetime.fromisoformat(str(read["at"])))] if read.get("at") else [])
    return bool(times) and all(abs((t - slot).total_seconds()) <= _MOVED_SECONDS for t in times)


def _placed_since(card, placements: dict) -> dict:
    """``current`` for a publish offer or "Schedule at" whose post is placed now
    (module docstring); ``{}`` otherwise."""
    if not _offers_a_placing(card):
        return {}
    value = placements.get(card.session_post_id) if card.session_post_id else None
    if not isinstance(value, dict) or value.get("post_id") != card.post_id:
        value = placements.get(f"post:{card.post_id}")
    if not isinstance(value, dict):
        return {}
    named = list(value.get("connection_ids") or [])
    sent = {c: s for c, s in (value.get("sent") or {}).items() if s in _PLACED}
    if card.connection_ids and (named or sent):
        # A post goes out one account at a time: the card settles only on its own
        # accounts. An offer for Bluesky on a post published on X stays live.
        placed = value.get("state") in _PLACED
        own = [c for c in card.connection_ids if c in sent or (placed and c in named)]
        if not own:
            return {}
        if not (placed and any(c in named and c not in sent for c in own)):
            states = {sent[c] for c in own}
            return {
                "current": "publishing" if "publishing" in states else "published",
                "current_at": None, "current_connection_ids": own,
            }
        named = [c for c in own if c in named and c not in sent]
    if value.get("state") not in _PLACED:
        return {}
    state = "scheduled" if value["state"] == "queued" else value["state"]
    if state == "scheduled" and card.kind == "publish_offer" and card.scheduled_post_ids:
        # An offer to publish a queued post now: still queued is how it was offered.
        return {}
    return {
        "current": state,
        "current_at": _utc(datetime.fromisoformat(str(value["at"]))) if value.get("at") else None,
        "current_connection_ids": named or None,
    }


def apply_board(
    posts: list[SessionPost], messages: list[ChatMessage], board: Optional[dict],
) -> tuple[list[SessionPost], list[ChatMessage]]:
    """The GET's read (:func:`read_board`) on the response's posts and receipts."""
    if not board:
        return posts, messages
    placements = board.get("placements") or {}
    kept: list[SessionPost] = []
    for post in posts:
        if post.id in (board.get("shadow_delays") or {}) and post.part_delays is None:
            post = post.model_copy(update={"part_delays": board["shadow_delays"][post.id]})
        value = placements.get(post.id)
        if value == GONE:
            continue
        if isinstance(value, dict):
            if value.get("state") == "scheduled" and _still_in_queue_slot(post.placement, value):
                # Still in the slot the Queue gave it: the card says "Queued", as its receipt.
                value = {**value, "state": "queued"}
            post = post.model_copy(update={"placement": SessionPostPlacement.model_validate(value)})
        kept.append(post)
    deliveries = board.get("deliveries") or {}
    publish_tasks = board.get("publish_tasks") or {}
    if not deliveries and not placements and not publish_tasks:
        return kept, messages
    out = []
    for message in messages:
        if message.cards:
            cards = []
            for card in message.cards:
                now = _current(card, deliveries) or _placed_since(card, placements)
                if card.kind == "publish_status" and not card.scheduled_post_ids:
                    targets = publish_tasks.get(card.post_id) or {}
                    if card.connection_ids and all(cid in targets for cid in card.connection_ids):
                        now = {**now, "task_ids": list(dict.fromkeys(targets[cid] for cid in card.connection_ids))}
                cards.append(card.model_copy(update=now) if now else card)
            message = message.model_copy(update={"cards": cards})
        out.append(message)
    return kept, out


__all__ = ["GONE", "apply_board", "drop_board_posts", "gone_post_ids", "read_board", "state_placements", "turn_board"]
