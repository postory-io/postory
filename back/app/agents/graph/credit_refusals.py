"""A publish, queue or schedule refused for credits, said by its numbers.

The gate's numbers travel as structured facts, never words: the preflight issue and the MCP
refusal body carry ``credits_needed`` / ``credits_available``, ``studio_actions`` keeps them on the result as
``params["credits"]``, and this module makes the turn's one line of them with the Buy credits link.
"""

from __future__ import annotations

from typing import Optional

from app.services.turn_credits import CREDIT_LIMIT, buy_link


def credit_refused(r: dict) -> bool:
    """A result the credit gate refused (its own code, or the preflight's issue)."""
    return not r.get("ok") and (r.get("code") == CREDIT_LIMIT or (
        r.get("code") == "preflight_failed" and CREDIT_LIMIT in {str(i) for i in r.get("issues") or []}))


def _numbers(r: dict) -> Optional[dict]:
    kept = (r.get("params") or {}).get("credits")
    return kept if isinstance(kept, dict) else None


def merge_credit_refusals(results: list[dict]) -> list[dict]:
    """One refusal for what the turn asked to publish now and one for what it asked to schedule: the prices
    summed over their posts and accounts (the gate refuses account by account)."""
    merged: list[dict] = []
    first_of: dict[bool, dict] = {}
    for r in results:
        numbers = _numbers(r)
        if not credit_refused(r) or numbers is None:
            merged.append(r)
            continue
        now = r.get("op") == "publish_now"
        first = first_of.get(now)
        if first is None:
            first = first_of[now] = {
                **r, "connection_ids": list(r.get("connection_ids") or []),
                "params": {**(r.get("params") or {}), "credits": dict(numbers)}}
            merged.append(first)
            continue
        kept = first["params"]["credits"]
        kept["needed"] += numbers["needed"]
        kept["available"] = min(kept["available"], numbers["available"])
        first["connection_ids"] += [c for c in r.get("connection_ids") or [] if c not in first["connection_ids"]]
        if r.get("post_id") != first.get("post_id"):
            boards = first["params"].setdefault("board_ns", [n for n in [first.get("board_n")] if n])
            boards += [n for n in [r.get("board_n")] if n and n not in boards]
            first["params"]["several"] = True
    return merged


def refused_rows(r: dict) -> Optional[dict]:
    """A restored post's deliveries the credits did not cover (``studio_archive``), as one refused schedule of it."""
    rows = [row for row in (r.get("params") or {}).get("refused") or [] if row.get("credits")]
    if not rows:
        return None
    return {**r, "op": "schedule", "ok": False, "code": CREDIT_LIMIT,
            "connection_ids": [row["connection_id"] for row in rows],
            "params": {"credits": {"needed": sum(row["credits"]["needed"] for row in rows),
                                   "available": min(row["credits"]["available"] for row in rows)}}}


def credit_line(r: dict, uk: bool) -> str:
    """The refusal's line: what it needs, what is left, that a schedule charges nothing yet, and the link."""
    params, numbers = r.get("params") or {}, _numbers(r)
    now = r.get("op") == "publish_now"
    label = "Купити кредити" if uk else "Buy credits"
    if numbers is None:  # a refusal logged without its numbers
        what = (("опублікувати це" if now else "запланувати це") if uk else f"{'publish' if now else 'schedule'} this")
        return (f"Кредитів не вистачає, щоб {what}." if uk else f"You don't have enough credits to {what}."
                ) + f"\n\n{buy_link(label=label)}"
    needed, left = float(numbers["needed"]), max(0.0, float(numbers["available"]))
    n, several, accounts = r.get("board_n"), bool(params.get("several")), len(r.get("connection_ids") or [])
    link = buy_link(needed, left, label=label)
    if uk:
        post = "ці пости" if several else f"пост {n}" if n else "цей пост"
        line = (f"Щоб {'опублікувати' if now else 'запланувати'} {post}, потрібно кредитів: {needed:g}, "
                f"а у вас {round(left, 2):g}.")
        kept = "" if now else (" Зараз нічого не списано: кредити знадобляться на час виходу. "
                               f"{'Пости лишаються' if several else 'Пост лишається'} як є.")
        return f"{line}{kept}\n\n{link}"
    post = "these posts" if several else f"post {n}" if n else "this post"
    where = f" to {accounts} accounts" if accounts > 1 and not several else ""
    line = (f"{'Publishing' if now else 'Scheduling'} {post}{where} needs {needed:g} "
            f"credit{'' if needed == 1 else 's'} and you have {round(left, 2):g}.")
    kept = "" if now else (" Nothing is charged until it goes out, but your balance has to cover it. "
                           f"The {'posts stay' if several else 'post stays'} as {'they are' if several else 'it is'}.")
    return f"{line}{kept}\n\n{link}"


__all__ = ["credit_line", "credit_refused", "merge_credit_refusals", "refused_rows"]
