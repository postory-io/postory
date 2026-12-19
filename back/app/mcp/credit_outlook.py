"""Whether a queue outruns a credit balance: there is none in the open edition."""

from __future__ import annotations


def queued(body: dict) -> bool:
    return False


def queued_any(lines) -> bool:
    return False


def add(db, user, body: dict, *, check: bool) -> dict:
    return body
