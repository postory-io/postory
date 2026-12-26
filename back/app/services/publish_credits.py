"""Publishing costs no credits in the open edition.

A delivery still keeps a price on its row (0) and, right before its first part goes out,
the exact parts it was sent with: a retry of a stopped thread sends those, never a newer
text (:func:`freeze_delivery_price`).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.models.user import User

PRICING_VERSION = 1
#: What a price writes on a delivery row; a new price replaces all of it.
PRICE_KEYS = (
    "credits_per_delivery", "base_credits", "x_root_link_surcharge", "publish_price_frozen",
    "x_parts", "x_overage", "max_credits_per_delivery",
)


def publish_cost(user: User) -> float:
    return 0.0


def publication_price(user: User, *, platform=None, parts=(), reply_to=None, quota=None) -> dict:
    return {"pricing_version": PRICING_VERSION, "base_credits": 0.0, "x_root_link_surcharge": 0,
            "credits_per_delivery": 0.0, "pricing_reply_to": reply_to}


def post_price(db: Session, user: User, post, connection, *, parts=None) -> dict:
    return publication_price(user, platform=connection.platform,
                             reply_to=getattr(post, "reply_to_platform_post_id", None))


def priced_settings(db: Session, user: User, post, connection, *, parts=None, settings=None) -> dict:
    """Attach the price without discarding audience or provider checkpoints."""
    kept = {key: value for key, value in (settings or {}).items() if key not in PRICE_KEYS}
    return {**kept, **post_price(db, user, post, connection, parts=parts)}


def queued_prices(db: Session, user: User, post) -> list[dict]:
    return []


def request_total(db: Session, user: User, prices) -> float:
    return 0.0


def plan_x_posts(db: Session, user: User, price: dict) -> dict:
    return {}


def preflight_cost(db: Session, user: User, *, scheduled: bool) -> dict:
    return {"credits_per_delivery": 0.0}


def publish_credits_available(db: Session, user: User) -> float:
    return float("inf")


def require_publish_credits(*_args, **_kwargs) -> None:
    return None


def delivery_accepted(row) -> bool:
    """Structured evidence that the network already accepted this delivery."""
    return row is not None and bool(
        (getattr(row, "published_part_count", 0) or 0) > 0
        or getattr(row, "platform_post_id", None)
        or getattr(row, "platform_post_ids", None)
        or getattr(row, "status", None) in ("success", "published")
    )


def legacy_accepted_delivery(row) -> bool:
    return (row is not None and "pricing_version" not in (getattr(row, "confirmed_settings", None) or {})
            and delivery_accepted(row))


def approved_maximum(row) -> Optional[Decimal]:
    return Decimal(0)


def delivery_row_cost(user: User, row) -> Decimal:
    return Decimal(0)


def freeze_delivery_price(db: Session, user: User, row, *, platform, parts, reply_to=None) -> Decimal:
    """Keep on the row the parts it goes out with, right before part 1; a thread already
    part-way out keeps the ones it started with."""
    from app.services.post_plan import plan_to_snapshot

    if row is None or legacy_accepted_delivery(row) or (getattr(row, "published_part_count", 0) or 0) > 0:
        return Decimal(0)
    stored = getattr(row, "confirmed_settings", None) or {}
    kept = {key: value for key, value in stored.items() if key not in PRICE_KEYS}
    row.confirmed_settings = {**kept, **publication_price(user, platform=platform, reply_to=reply_to),
                              "publish_price_frozen": True}
    row.resolved_parts = plan_to_snapshot(parts)
    db.commit()
    return Decimal(0)


def reserve_direct(db: Session, user: User, *, platform, parts, delivery_id) -> dict:
    return publication_price(user, platform=platform, parts=parts)


def is_reserved(db: Session, row) -> bool:
    return False


def charge_publish(db: Session, user: User, *, commit: bool = True, **_source) -> bool:
    """Nothing to charge; the caller's work is still committed where it asked for it."""
    if commit:
        db.commit()
    return False


def hold_added_comment(db: Session, user: User, row, *, platform, index: int) -> float:
    """What a comment added to a live post costs, held before it goes: nothing here."""
    return 0.0


def settle_added_comments(db: Session, row) -> None:
    return None


def warn_after_publish_charge(db: Session, user: User) -> None:
    return None
