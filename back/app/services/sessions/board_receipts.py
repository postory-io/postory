"""Current outcomes and standing times of a chat's scheduled-delivery receipts."""

from datetime import datetime, timezone

from app.schemas.session import DeliveryOutcome, DeliveryTime

_LIVE = ("pending", "reminded")
_FOLLOWED = ("queued", "scheduled", "moved")
_MOVED_SECONDS = 60


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _current(card, deliveries: dict) -> dict:
    """Where a followed receipt's deliveries stand now: ``current`` / ``current_at``
    when that is no longer what it said, ``standing_ids`` (still queued at its own
    time — a delivery moved since by another action is that action's to cancel) and
    ``current_times`` (each still-queued account's time). ``{}`` when not followed."""
    ids = [i for i in card.scheduled_post_ids if i in deliveries]
    if card.kind != "receipt" or card.action not in _FOLLOWED or not ids:
        return {}
    live = [(i, deliveries[i]) for i in ids if deliveries[i]["status"] in _LIVE]
    times = [
        DeliveryTime(connection_id=row["connection_id"], at=row["at"])
        for _i, row in sorted(live, key=lambda pair: pair[1]["at"]) if row.get("connection_id")
    ]
    # Each account's own time when the receipt gave them apart (its stored
    # ``current_times``: each account's next free slot), else the receipt's time.
    given = {t.connection_id: _utc(t.at) for t in card.current_times}
    standing = [
        i for i, row in live
        if card.at is None or abs(
            (row["at"] - given.get(row.get("connection_id"), _utc(card.at))).total_seconds()
        ) <= _MOVED_SECONDS
    ]
    if standing:
        return {"standing_ids": standing, "current_times": times, **_part_settled(card, ids, deliveries, live)}
    # Nothing of it stands at its time. Deliveries moved away by another action are
    # that action's; the rest (cancelled, sent) is what this receipt reports.
    moved = {i for i, _row in live}
    own = [i for i in ids if i not in moved]
    if not own:
        return {
            "current": "moved", "current_at": min(row["at"] for _i, row in live),
            "standing_ids": [], "current_times": times,
        }
    gone = {deliveries[i].get("connection_id") for i in moved}
    out: dict = {"standing_ids": []}
    if moved:
        out["current_connection_ids"] = [c for c in card.connection_ids if c not in gone]
    statuses = {deliveries[i]["status"] for i in own}
    out_at = [deliveries[i]["at"] for i in own if deliveries[i]["status"] == "published" and deliveries[i]["at"]]
    for state in ("publishing", "published", "failed"):
        if state in statuses:
            # Published: when it went out, never the time it was queued for.
            return {**out, "current": state, **({"current_at": max(out_at)} if state == "published" and out_at else {})}
    return {**out, "current": "cancelled"}


def _part_settled(card, ids: list[str], deliveries: dict, live: list) -> dict:
    """While some of a receipt's accounts still stand, the others that settled
    (cancelled or sent): ``current_connection_ids`` the accounts still queued and
    ``settled_accounts`` each other one's outcome — "Scheduled · Bluesky · Cancelled
    on X", never X listed as still scheduled with a Cancel. A cancel deletes its row,
    so a cancelled account is one of the receipt's with no row left. ``{}`` when
    nothing settled, or an account cannot be told (a row with no account)."""
    rows = [deliveries[i] for i in ids]
    if any(row["status"] != "cancelled" and not row.get("connection_id") for row in rows):
        return {}
    live_accounts = {row.get("connection_id") for _i, row in live}
    sent = {
        row["connection_id"]: row["status"] for row in rows
        if row["status"] not in _LIVE and row["status"] != "cancelled" and row["connection_id"] not in live_accounts
    }
    with_rows = {row.get("connection_id") for row in rows if row["status"] != "cancelled"}
    outcomes = []
    for connection_id in card.connection_ids:
        if connection_id in live_accounts:
            continue
        status = sent.get(connection_id) or ("cancelled" if connection_id not in with_rows else None)
        if status in ("publishing", "published", "failed", "cancelled"):
            outcomes.append(DeliveryOutcome(connection_id=connection_id, status=status))
    if not outcomes:
        return {}
    return {
        "current_connection_ids": [c for c in card.connection_ids if c in live_accounts],
        "settled_accounts": outcomes,
    }
