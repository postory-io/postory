"""Deliveries held for credits: none are in the open edition."""

from __future__ import annotations


def still_held(db, rows) -> list:
    return []


def deliveries(db, held: list) -> list[dict]:
    return []


def answer(entries: list, user, *, one_delivery: bool = False) -> dict:
    return {}


def mark(items: list, held: list) -> None:
    return None
