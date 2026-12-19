"""Files attached to a support ticket: the open edition has no support desk."""

from sqlalchemy.orm import Session


def cleanup_pending_support_media(db: Session) -> int:
    return 0
