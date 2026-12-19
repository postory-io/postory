"""Harness states for the v2 cards — the reply cards.

Split from ``harness.py`` (500-line cap): one function per card returning
``(states, calls)`` like ``harness._posts``. ``res`` / ``err`` are harness's
``call_result`` / ``error_result``, passed in so this module never imports the
harness (it runs as ``__main__``).

The canned ``tools/call`` answers (``calls``) are page-keyed and shared by
every state (sort chips, the filter chips, "Load more"); ``host.html`` keys
them ``tool|sort|p1|limit`` or, for the unanswered filter, ``tool|u1|p1``.

Every card has a "raw" state: a result with no ``_meta``, drawn by the card's
own ``fromRaw`` from the tool's JSON text (text and X links only).

Fixtures only: ``--live`` is refused for these cards (a live reply list needs
an import).
"""

from __future__ import annotations

from typing import Callable

from app.mcp.widgets.dev import fixtures_replies as fr

SORTS = ("recent", "views", "likes", "replies", "reposts", "engagement")

Res = Callable[..., dict]


def _state(tool: str, args: dict, result) -> dict:
    return {"tool": tool, "args": args, "result": result}


def _common(states: dict, tool: str, args: dict, err: Callable[[], dict]) -> None:
    states["loading"] = _state(tool, args, None)
    states["error"] = _state(tool, args, err())


# --------------------------------------------------------------------------- #
# Reply cards
# --------------------------------------------------------------------------- #
def received_replies(res: Res, err: Callable[[], dict]) -> tuple[dict, dict]:
    tool = "list_received_replies"
    args = {"days": 7, "limit": 4}
    calls: dict = {}
    for unanswered in (True, False):
        flag = "u1" if unanswered else "u0"
        a = {**args, "unanswered_only": unanswered}
        for page in (1, 2):
            calls[f"{tool}|{flag}|p{page}"] = res(tool, fr.received_body(unanswered_only=unanswered, page=page), a)
            if unanswered:  # the tool's default — a call that omits the flag
                calls[f"{tool}||p{page}|"] = calls[f"{tool}|{flag}|p{page}"]
    states = {
        "full": _state(tool, args, res(tool, fr.received_body(), args)),
        "to answer (get_replies_to_answer)": _state(
            "get_replies_to_answer", {"limit": 3}, res("get_replies_to_answer", fr.to_answer_body(), {"limit": 3})),
        "empty": _state(tool, args, res(tool, fr.empty_received_body(), args)),
        "Bluesky author": _state(tool, args, res(tool, fr.received_bluesky_body(), args)),
        **{label: _state(tool, args, res(tool, fr.received_after_refresh(kind), args)) for label, kind in (
            ("refreshed · 1 credit", "refreshed"), ("no credit to refresh", "no_credit"),
            ("stale (no refresh)", "stale"))},
        "raw fallback (no _meta)": _state(tool, args, res(tool, fr.received_body(), args, with_meta=False)),
        "raw Bluesky author": _state(tool, args, res(tool, fr.received_bluesky_body(), args, with_meta=False)),
        "every account": _state(tool, {"limit": 4}, res(tool, fr.merged_received_body(), {"limit": 4})),
        "raw — every account": _state(tool, {"limit": 4}, res(
            tool, fr.merged_received_body(), {"limit": 4}, with_meta=False)),
        "raw — to answer": _state("get_replies_to_answer", {"limit": 3}, res(
            "get_replies_to_answer", fr.to_answer_body(), {"limit": 3}, with_meta=False)),
    }
    _common(states, tool, args, err)
    return states, calls


def my_replies(res: Res, err: Callable[[], dict]) -> tuple[dict, dict]:
    tool = "list_replies"
    args = {"limit": 4, "sort": "recent"}
    calls: dict = {}
    for sort in SORTS:
        a = {**args, "sort": sort}
        for page in (1, 2):
            calls[f"{tool}|{sort}|p{page}|"] = res(tool, fr.list_replies_body(page=page), a)
    search = {"query": "posting consistency", "limit": 2}
    parent = {"query": "hooks data", "limit": 2}
    states = {
        "full": _state(tool, args, res(tool, fr.list_replies_body(), args)),
        "search": _state("search_replies", search, res("search_replies", fr.search_replies_body(), search)),
        "by parent": _state("search_replies_by_parent", parent,
                            res("search_replies_by_parent", fr.by_parent_body(), parent)),
        "no import": _state(tool, args, res(tool, fr.no_import_replies_body(), args)),
        "no match (q)": _state(tool, {**args, "q": "pricing"}, res(tool, fr.no_match_replies_body(), {**args, "q": "pricing"})),
        "by parent, every account": _state("search_replies_by_parent", parent,
                                           res("search_replies_by_parent", fr.merged_by_parent_body(), parent)),
        "raw fallback (no _meta)": _state(tool, args, res(tool, fr.list_replies_body(), args, with_meta=False)),
        "raw — by parent": _state("search_replies_by_parent", parent,
                                  res("search_replies_by_parent", fr.by_parent_body(), parent, with_meta=False)),
    }
    _common(states, tool, args, err)
    return states, calls


def reply_answers(res: Res, err: Callable[[], dict]) -> tuple[dict, dict]:
    tool = "answer_replies"
    plan = {"items": [{"reply_id": "1900881200440000"}]}
    sent = {**plan, "confirm": True}
    states = {
        "full": _state(tool, plan, res(tool, fr.answer_plan_body(approval=False), plan)),
        "approval": _state(tool, plan, res(tool, fr.answer_plan_body(approval=True), plan)),
        "outcome": _state(tool, sent, res(tool, fr.answer_outcome_body(), sent)),
        "raw fallback (chat plan)": _state(tool, plan, res(tool, fr.answer_plan_body(approval=False), plan,
                                                           with_meta=False)),
        "raw fallback (approval plan)": _state(tool, plan, res(tool, fr.answer_plan_body(approval=True), plan,
                                                               with_meta=False)),
        "raw — outcome": _state(tool, sent, res(tool, fr.answer_outcome_body(), sent, with_meta=False)),
        "outcome — none queued": _state(tool, sent, res(tool, fr.answer_outcome_body(queued=False), sent)),
        "outcome — retried": _state(tool, sent, res(tool, fr.answer_outcome_body(replayed=True), sent)),
        "refused — reconnect": _state(tool, plan, res(tool, fr.answer_reconnect_body(), plan)),
        "raw — refused reconnect": _state(tool, plan, res(tool, fr.answer_reconnect_body(), plan,
                                                          with_meta=False)),
    }
    _common(states, tool, plan, err)
    return states, {}


CARDS = {
    "received_replies": received_replies,
    "my_replies": my_replies,
    "reply_answers": reply_answers,
}


def builders(res: Res, err: Callable[[], dict]) -> dict:
    """card → ``src -> (states, calls)``, the harness's builder shape."""
    return {name: (lambda _src, fn=fn: fn(res, err)) for name, fn in CARDS.items()}


__all__ = ["CARDS", "builders"]
