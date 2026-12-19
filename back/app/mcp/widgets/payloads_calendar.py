"""The calendar card's payload: ``list_scheduled`` drawn as the app's week
(rework S3).

One list of **slots** — what the app's week puts in a day column: each
delivery of ``items``, and, when the call asked for them (``include``), the
dated ``drafts`` and what went out (``published``; a scheduled delivery
already in ``items`` is not drawn twice). A slot carries what the app's
``CalendarPostCard`` shows: the status as its cap's word and colour
(``state``, the app's ``cardStatus.ts`` kinds), the time, the account's
avatar with its network badge, the networks, the first picture, the labels
with their colours, a thread's part count and a failure's short public reason.

**One chip per post and time** (the app's ``lib/calendarGroups.ts``):
the deliveries of one post at one ``scheduled_at`` merge into
one slot — the first account's face (accounts in the registry's order), every
account in ``accounts``, the worst state of its rows (a failure never hides
behind a sibling that went out), ``deliveries`` its row count. A draft, and
what went out by a publish-now, stay their own slot, as in the app.

The tool answers names and ids; what a card draws beyond them is read here
by those validated ids, scoped to the caller's own user, in three batched
queries for the page (never one per slot): each account's avatar and display
name (``social_connections``), each post's first picture and its media count
(``post_media``), each label's colour (``post_labels``), and the user's
calendar timezone (``calendar_timezone.user_zone``), so the card's week runs
Monday to Sunday on the user's own clock, as the app's does. That read never
fails the tool and never costs the card: on any error the card is drawn from
the tool's own names (``_lookup`` answers nothing).

What the model reads does not change: all of this rides the result's
``_meta`` (``payloads.py`` docstring), and nothing here is a token, an
approval link or the account's email.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID
from zoneinfo import ZoneInfo

from app.mcp import links, networks
from app.mcp.widgets.payload_common import (
    PAYLOAD_VERSION,
    _args,
    _int,
    _media_source_link,
    _post_link,
    _social_handle,
    _str,
    _uuid,
    caller_id,
)

logger = logging.getLogger(__name__)

#: The most slots a card carries (deliveries, drafts and published together).
MAX_SLOTS = 100
#: The longest text a slot keeps (the tools' own summary cap).
TEXT_CAP = 140
#: The app's week starts on Monday (``weekStartsOn: 1``, calendarPeriodNavigation.ts).
WEEK_STARTS_ON = 1

#: A slot's keys, and its account's — the allowlist the tests hold.
SLOT_KEYS = (
    "id", "kind", "post_id", "state", "when", "text", "text_truncated", "parts",
    "account", "accounts", "deliveries", "networks", "labels", "media", "media_count", "error",
    "permalink", "link", "undated",
)
#: Accounts a grouped slot carries at most (the chip stacks three, then "+N").
MAX_GROUP_ACCOUNTS = 12
ACCOUNT_KEYS = ("platform", "handle", "name", "avatar_url")
LABEL_KEYS = ("name", "color")
MEDIA_KEYS = ("url", "type")

#: A label's colour, as the app's palette names it (``models.post_label.LABEL_COLORS``).
LABEL_COLORS = frozenset({
    "idle", "ink", "spot", "spot-2", "run", "wait", "block",
    "surface-lavender", "surface-mint", "surface-sage", "surface-blush",
})

#: A delivery's status → the cap the app draws (``cardStatus.cardStatusKind``;
#: an overdue one is the card's to tell, from the time).
DELIVERY_STATES = {
    "pending": "scheduled",
    "reminded": "reminder",
    "publishing": "publishing",
    "processing": "publishing",
    "published": "published",
    "failed": "failed",
    "cancelled": "cancelled",
    "skipped": "skipped",
}
#: ``list_published``'s status → the cap.
PUBLISHED_STATES = {"published": "published", "in_progress": "publishing", "partial": "failed"}
#: Our own line for a thread that went out in part (``list_published`` ``partial``).
PARTIAL_ERROR = "Only part of the thread went out."


def _platform(value: Any) -> Optional[str]:
    """A network a card draws a tile for (``networks.card_platforms``: the
    registry's, aliases resolved), else None."""
    platform = networks.canonical(_str(value, 20))
    return platform if platform in networks.card_platforms() else None


def _media_url(value: Any) -> Optional[str]:
    """A picture the card's CSP would load and the browser reads the same way
    (``_media_source_link``: https, an allowed origin, no userinfo or port), else None."""
    return _media_source_link(value)


def _account(platform: Any, handle: Any) -> dict:
    """``{platform, handle}`` from the tool's own names, the handle validated
    for its network (a display string, never a link or an argument)."""
    net = _platform(platform)
    row: dict = {"platform": net}
    if networks.provider(net) is not None:
        row["handle"] = _social_handle(handle, net)
    else:
        row["handle"] = _str(handle, 100)
    return {k: v for k, v in row.items() if v is not None}


def _labels(value: Any) -> list[dict]:
    """The tool's label names (``labels``: a list of names)."""
    if not isinstance(value, list):
        return []
    return [{"name": name[:40]} for name in value[:10] if isinstance(name, str) and name]


def _text(item: dict) -> tuple[str, bool]:
    text = item.get("text") if isinstance(item.get("text"), str) else ""
    return text[:TEXT_CAP], item.get("text_truncated") is True or len(text) > TEXT_CAP


def _media_count(item: dict) -> Optional[int]:
    count = _int(item.get("media_count"))
    return count if count and count > 0 else None


def _delivery_slot(item: dict, account: dict) -> dict:
    text, cut = _text(item)
    status = _str(item.get("status"), 20)
    state = DELIVERY_STATES.get(status or "", "skipped")
    if state == "scheduled" and item.get("mode") == "reminder":
        state = "reminder"
    if state == "failed" and item.get("superseded") is True:
        # The account got the post later (``mcp/superseded``): the app's grey
        # "posted later", no error line (``cardStatus.ts`` ``superseded``).
        state = "superseded"
    slot: dict = {
        "id": _str(item.get("id"), 64),
        "kind": "delivery",
        "post_id": _uuid(item.get("post_id")),
        "state": state,
        "when": _str(item.get("scheduled_at"), 40),
        "text": text,
        "parts": _int(item.get("part_count")),
        "labels": _labels(item.get("labels")),
        # Already the public summary (``public_delivery_error``), never raw.
        "error": _str(item.get("last_error"), 300) if state == "failed" else None,
        "permalink": _post_link(item.get("permalink")),
        "account": _account(item.get("platform"), item.get("handle")) or dict(account),
        "connection_id": _uuid(item.get("connection_id")),
    }
    if cut:
        slot["text_truncated"] = True
    return slot


def _draft_slot(item: dict, account: dict, account_id: Optional[str] = None) -> dict:
    text, cut = _text(item)
    targets = [t for t in item.get("targets") if isinstance(t, dict)] if isinstance(item.get("targets"), list) else []
    target = item.get("target") if isinstance(item.get("target"), dict) else None
    # The calendar's own account first: a several-account draft listed for
    # it wears its face, as the app's channel-filtered week does.
    mine = next((t for t in targets if account_id and _uuid(t.get("connection_id")) == account_id), None)
    first = target or mine or next(iter(targets), None)
    slot: dict = {
        "id": _str(item.get("id"), 64),
        "kind": "draft",
        "post_id": _uuid(item.get("id")),
        "state": "draft",
        "when": _str(item.get("event_date"), 40) or _str(item.get("scheduled_at"), 40),
        "text": text,
        "parts": _int(item.get("part_count")),
        "labels": _labels(item.get("labels")),
        "account": (_account(first.get("platform"), first.get("handle")) if first else None)
        or _account(item.get("platform"), item.get("handle")) or dict(account),
        "connection_id": _uuid(first.get("connection_id")) if first else _uuid(item.get("connection_id")),
    }
    nets = [p for p in (_platform(t.get("platform")) for t in ([first] if first else []) + targets) if p]
    if len(nets) > 1:
        slot["networks"] = list(dict.fromkeys(nets))[:6]
    if cut:
        slot["text_truncated"] = True
    return slot


def _published_slot(item: dict, account: dict) -> dict:
    text, cut = _text(item)
    state = PUBLISHED_STATES.get(_str(item.get("status"), 20) or "", "published")
    slot: dict = {
        "id": _str(item.get("id"), 64),
        "kind": "published",
        "post_id": _uuid(item.get("post_id")),
        "state": state,
        "when": _str(item.get("delivered_at"), 40) or _str(item.get("scheduled_at"), 40),
        "text": text,
        "parts": _int(item.get("part_count")),
        "labels": _labels(item.get("labels")),
        "error": PARTIAL_ERROR if _str(item.get("status"), 20) == "partial" else None,
        "permalink": _post_link(item.get("permalink")),
        "account": _account(item.get("platform"), item.get("handle")) or dict(account),
        "connection_id": _uuid(item.get("connection_id")),
    }
    if cut:
        slot["text_truncated"] = True
    return slot


def _when_key(slot: dict) -> tuple:
    try:
        at = datetime.fromisoformat(str(slot.get("when")).replace("Z", "+00:00"))
        return (0, at.timestamp())
    except ValueError:
        return (1, 0.0)


def _slots(body: dict, account: dict, account_id: Optional[str] = None) -> tuple[list[dict], bool]:
    """Every slot of the result, soonest first, at most ``MAX_SLOTS``."""
    def rows(key: str) -> list[dict]:
        value = body.get(key)
        return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []

    slots = [_delivery_slot(r, account) for r in rows("items")]
    seen = {s["id"] for s in slots if s["id"]}
    slots += [_draft_slot(r, account, account_id) for r in rows("drafts")]
    for row in rows("published"):
        slot = _published_slot(row, account)
        # A scheduled delivery that went out is in ``items`` already.
        if slot["id"] and slot["id"] in seen:
            continue
        slots.append(slot)
    slots = [s for s in slots if s["id"]]
    slots.sort(key=_when_key)
    return slots[:MAX_SLOTS], len(slots) > MAX_SLOTS


# --------------------------------------------------------------------------- #
# What the tool does not name: read by validated id, the caller's own rows
# --------------------------------------------------------------------------- #
def _lookup(user_id: UUID, connection_ids: list[UUID], post_ids: list[UUID]) -> dict:
    """``{"tz", "accounts": {id: row}, "media": {post_id: (count, url, type)},
    "labels": {post_id: [(name, color)]}, "planned": {post_id: bool}}`` for the
    current caller, or ``{}``. ``planned``: whether a post's ``event_date`` is
    a day someone chose, not its create default (``post_card_facts.planned_date``,
    the post cards' rule).

    Four batched queries plus the user's row, every one filtered on the
    caller's ``user_id``: an id from the result that is not the caller's own
    finds nothing.
    """
    from app.database import SessionLocal
    from app.mcp.widgets.post_card_facts import planned_date
    from app.models.post import Post
    from app.models.post_label import PostLabel, PostLabelLink
    from app.models.post_media import PostMedia
    from app.models.social_connection import SocialConnection
    from app.models.user import User
    from app.services.calendar_timezone import user_zone

    db = SessionLocal()
    try:
        user = db.get(User, user_id)
        out: dict = {"tz": user_zone(user)[0] if user is not None else None,
                     "accounts": {}, "media": {}, "labels": {}, "planned": {}}
        if connection_ids:
            for row in db.query(
                SocialConnection.id, SocialConnection.platform, SocialConnection.platform_username,
                SocialConnection.platform_display_name, SocialConnection.platform_avatar_url,
            ).filter(SocialConnection.user_id == user_id, SocialConnection.id.in_(connection_ids)):
                out["accounts"][row.id] = row
        if post_ids:
            rows = (
                db.query(PostMedia.post_id, PostMedia.public_url, PostMedia.media_type)
                .filter(PostMedia.user_id == user_id, PostMedia.post_id.in_(post_ids),
                        PostMedia.status == "uploaded", PostMedia.unplaced.is_(False))
                .order_by(PostMedia.post_id, PostMedia.segment_id.isnot(None), PostMedia.position, PostMedia.id)
                .all()
            )
            for post_id, url, kind in rows:
                count, first, first_kind = out["media"].get(post_id, (0, None, None))
                out["media"][post_id] = (count + 1, first or url, first_kind or kind)
            out["planned"] = {
                row.id: planned_date(row.event_date, row.created_at) is not None
                for row in db.query(Post.id, Post.event_date, Post.created_at).filter(
                    Post.user_id == user_id, Post.id.in_(post_ids))
            }
            for post_id, name, color in (
                db.query(PostLabelLink.post_id, PostLabel.name, PostLabel.color)
                .join(PostLabel, PostLabel.id == PostLabelLink.label_id)
                .filter(PostLabel.user_id == user_id, PostLabelLink.post_id.in_(post_ids))
                .order_by(PostLabel.name, PostLabel.id)
            ):
                out["labels"].setdefault(post_id, []).append((name, color))
        return out
    finally:
        db.close()


#: The caller (``payload_common.caller_id``); a module name the tests and the harness replace.
_caller_id = caller_id


def _enrich(slots: list[dict], account: dict, account_id: Optional[str], user_id=None) -> Optional[str]:
    """Fill each slot (and the call's ``account``) from ``_lookup``; return
    the user's timezone. Never raises: a failed read leaves the tool's names."""
    connection_ids = {UUID(c) for c in (s.get("connection_id") for s in slots) if c}
    if account_id:
        connection_ids.add(UUID(account_id))
    post_ids = {UUID(s["post_id"]) for s in slots if s.get("post_id")}
    try:
        caller = _caller_id(user_id)
        if caller is None:
            return None
        found = _lookup(caller, sorted(connection_ids, key=str), sorted(post_ids, key=str))
    except Exception:  # noqa: BLE001 — the card is drawn from the tool's names
        logger.warning("calendar card: the account/media/label read failed", exc_info=True)
        return None
    accounts = found.get("accounts") or {}

    def face(row, base: dict) -> dict:
        if row is None:
            return base
        out = dict(base)
        platform = _platform(row.platform)
        if platform:
            out["platform"] = platform
        if not out.get("handle"):
            handle = _account(platform, row.platform_username).get("handle")
            if handle:
                out["handle"] = handle
        if _str(row.platform_display_name, 80):
            out["name"] = row.platform_display_name[:80]
        avatar = _media_url(row.platform_avatar_url)
        if avatar:
            out["avatar_url"] = avatar
        return out

    if account_id:
        account.update(face(accounts.get(UUID(account_id)), account))
    for slot in slots:
        cid = slot.get("connection_id")
        row = accounts.get(UUID(cid)) if cid else None
        if row is not None:
            slot["account"] = face(row, slot.get("account") or {})
        pid = UUID(slot["post_id"]) if slot.get("post_id") else None
        media = (found.get("media") or {}).get(pid) if pid else None
        if media:
            count, url, kind = media
            slot["media_count"] = count
            url = _media_url(url)
            if url and kind == "image":
                slot["media"] = [{"url": url, "type": "image"}]
            elif kind == "video":
                slot["media"] = [{"type": "video"}]
        # A draft dated only by its creation: its day, no time ((A)).
        if slot.get("kind") == "draft" and pid and (found.get("planned") or {}).get(pid) is False:
            slot["undated"] = True
        labels = (found.get("labels") or {}).get(pid) if pid else None
        if labels:
            slot["labels"] = [
                {"name": name[:40], **({"color": color} if color in LABEL_COLORS else {})}
                for name, color in labels[:10] if isinstance(name, str) and name
            ]
    tz = found.get("tz")
    return tz if isinstance(tz, str) and 0 < len(tz) <= 64 else None


def _period_day(value: Any, zone, end: bool) -> Optional[date]:
    """A range bound as a day on the user's clock: a bare date is that day (a
    bare ``until`` includes it, as the tool reads it); an instant is the day
    it falls on (an ``until`` instant is exclusive)."""
    if not isinstance(value, str) or not value:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value)
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=zone)
    if end:
        at -= timedelta(microseconds=1)
    return at.astimezone(zone).date()


def _open_week(slots: list[dict], period: dict, tz: Optional[str], now: Optional[datetime] = None) -> Optional[str]:
    """The Monday of the week the card opens on, for a range over more than
    one Monday-to-Sunday week ("the next 7 days" too): today's week when it holds a post of the range, else the week of
    the range's first post — never an empty first week while the range has
    posts. None (the card opens on the range's first week) otherwise."""
    try:
        zone = ZoneInfo(tz) if tz else timezone.utc
    except (KeyError, ValueError):
        zone = timezone.utc
    since = _period_day(period.get("since"), zone, False)
    until = _period_day(period.get("until"), zone, True)

    def monday(d: date) -> date:
        return d - timedelta(days=d.weekday())

    if since is None or (until is not None and monday(until) == monday(since)):
        return None
    days = []
    for slot in slots:
        at = _when_key(slot)
        if at[0] == 0:
            day = datetime.fromtimestamp(at[1], zone).date()
            if day >= since and (until is None or day <= until):
                days.append(day)
    if not days:
        return None
    today = monday((now or datetime.now(timezone.utc)).astimezone(zone).date())
    first = today if any(monday(d) == today for d in days) else monday(min(days))
    return first.isoformat()


#: A group's state, worst first (``calendarGroups.worstStatus``); a superseded
#: failure after every live state; cancelled only when every row is, else skipped.
_WORST_FIRST = ("failed", "publishing", "scheduled", "reminder", "published", "superseded")


def _worst(states: list[str]) -> str:
    for state in _WORST_FIRST:
        if state in states:
            return state
    return "cancelled" if all(s == "cancelled" for s in states) else "skipped"


def _group(slots: list[dict]) -> list[dict]:
    """One slot per post and time: a post's deliveries at one instant merge
    (``calendarGroups.groupCalendarItems``); a group sits where its first row
    was. Drafts and published-only rows never merge."""
    order = {p: i for i, p in enumerate(networks.card_platforms())}

    def rank(slot: dict) -> tuple:
        account = slot.get("account") or {}
        return (order.get(account.get("platform"), len(order)), str(account.get("handle") or ""))

    buckets: dict = {}
    out: list = []
    for slot in slots:
        at = _when_key(slot)
        key = (slot.get("post_id"), at[1]) if slot.get("kind") == "delivery" and slot.get("post_id") and at[0] == 0 else None
        if key is None:
            out.append(slot)
        elif key in buckets:
            buckets[key].append(slot)
        else:
            buckets[key] = [slot]
            out.append(key)
    return [_merge(buckets[e], rank) if isinstance(e, tuple) else e for e in out]


def _merge(rows: list[dict], rank) -> dict:
    if len(rows) == 1:
        return rows[0]
    rows = sorted(rows, key=rank)
    state = _worst([r["state"] for r in rows])
    lead = next((r for r in rows if r["state"] == state), rows[0])
    group = dict(rows[0])
    group.update(state=state, error=lead.get("error"), permalink=lead.get("permalink") or rows[0].get("permalink"),
                 deliveries=len(rows))
    faces = []
    # A cancelled or skipped row draws no face beside live ones.
    live = [r for r in rows if r["state"] not in ("cancelled", "skipped")] or rows
    for row in live:
        face = {k: v for k, v in (row.get("account") or {}).items() if k in ACCOUNT_KEYS and v}
        if face and face not in faces:
            faces.append(face)
    group["accounts"] = faces[:MAX_GROUP_ACCOUNTS]
    nets = [f.get("platform") for f in faces if f.get("platform")]
    if len(set(nets)) > 1:
        group["networks"] = list(dict.fromkeys(nets))[:6]
    return group


def _finish(slot: dict) -> dict:
    """The slot as the card gets it: the account's own link, no internal ids."""
    slot.pop("connection_id", None)
    if slot.get("post_id"):
        slot["link"] = links.draft_url(slot["post_id"])
    slot["account"] = {k: v for k, v in (slot.get("account") or {}).items() if k in ACCOUNT_KEYS and v}
    if not slot["account"]:
        slot.pop("account")
    return {k: v for k, v in slot.items() if v is not None and v != [] and k in SLOT_KEYS}


def calendar_payload(tool: str, body: dict, arguments: Optional[dict], user_id=None) -> dict:
    """``list_scheduled`` → the week calendar card. Read-only: the card has
    no cancel or reschedule; a slot opens the post in Postory, a published
    one its post on the network."""
    args = _args(tool, arguments)
    head = body.get("account") if isinstance(body.get("account"), dict) else {}
    account = _account(head.get("platform"), head.get("handle"))
    if not account.get("handle"):
        acting = body.get("acting_as") if isinstance(body.get("acting_as"), dict) else {}
        net = next((n for n in networks.publish_platforms() if acting.get(n)), None)
        if net:
            account = _account(net, acting.get(net))
    avatar = _media_url(head.get("avatar_url"))
    if avatar:
        account["avatar_url"] = avatar
    account_id = _uuid(head.get("id"))
    slots, cut = _slots(body, account, account_id)
    tz = _enrich(slots, account, account_id, user_id)
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "calendar",
        "tool": tool,
        "args": args,
        "status": args.get("status") or "active",
        "week_starts_on": WEEK_STARTS_ON,
        "account": {k: v for k, v in account.items() if k in ACCOUNT_KEYS and v},
        "items": [_finish(s) for s in _group(slots)],
        "has_more": bool(body.get("has_more")) or cut
        or body.get("drafts_has_more") is True or body.get("published_has_more") is True,
        "links": {"calendar": links.calendar_url()},
    }
    if tz:
        payload["tz"] = tz
    period = body.get("period") if isinstance(body.get("period"), dict) else {}
    if period:
        payload["period"] = {
            "since": _str(period.get("since"), 40),
            "until": _str(period.get("until"), 40),
        }
        opens = _open_week(slots, payload["period"], tz)
        if opens:
            payload["open_week"] = opens
        upcoming = _str(body.get("next_post_at"), 40)
        if upcoming and not slots:
            payload["next_post_at"] = upcoming
    cursor = body.get("next_cursor")
    # Whole or not at all: a cut cursor would page from somewhere else.
    if isinstance(cursor, str) and 0 < len(cursor) <= 1000 and not cut:
        payload["next_cursor"] = cursor
    return payload


__all__ = [
    "ACCOUNT_KEYS",
    "MAX_GROUP_ACCOUNTS",
    "LABEL_KEYS",
    "MAX_SLOTS",
    "MEDIA_KEYS",
    "SLOT_KEYS",
    "calendar_payload",
]
