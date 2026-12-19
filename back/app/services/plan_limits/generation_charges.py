"""What a generated image or video costs its owner: nothing here."""

from decimal import Decimal


def charge_image(db, row, credits: Decimal) -> Decimal:
    return Decimal("0")


def charge_video(db, row, credits: Decimal) -> Decimal:
    return Decimal("0")
