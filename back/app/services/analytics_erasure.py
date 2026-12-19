"""Erasing a person from product analytics: this edition sends nothing to any."""


def _is_configured() -> bool:
    return False


def erase_person(distinct_id: str, timeout: float = 0) -> bool:
    return False


def delete_person(distinct_id: str) -> bool:
    return False
