"""What the chat offers for a text over an account's limit: split into parts there, or shortened (

A post that fits its main network may be over another's limit once that account is added, and its schedule or
publish there is refused (``text_too_long``). The reply names the network, the length and the limit, and offers both
ways out ``fix_issues`` takes: the split by code (``part_split``, every word kept; its number of parts is counted
here by the same code) and the writer's shortening. Read from the issue codes, the board post and the connected
accounts, never from words.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

TEXT_TOO_LONG = "text_too_long"


def _account(state: Any, cid: str) -> Optional[Mapping]:
    from app.agents.shared.connected_accounts import connected_accounts

    return next((a for a in connected_accounts(state) if str(a.get("id")) == cid), None)


def splits(state: Any, cid: Any) -> bool:
    """Whether the account's network takes a post of several parts (``schedule_fix_ops.plan_fixes``' rule)."""
    from app.agents.graph.pipeline.schedule_ops import SCHEDULE_ACCOUNTS_KEY
    from app.agents.shared.networks import can_thread

    account = _account(state, str(cid)) or {}
    return can_thread(account.get("platform") or (state.get(SCHEDULE_ACCOUNTS_KEY) or {}).get(str(cid)))


def _on_board(state: Any, post_id: Any) -> Optional[dict]:
    return next((p for p in state.get("posts") or [] if isinstance(p, dict) and str(p.get("id")) == str(post_id)), None)


def fit(state: Any, post: Optional[Mapping], cid: Any) -> Optional[dict]:
    """``{"length", "limit", "parts"}`` of ``post``'s text on an account it is too long for: the longest part's
    length, and the parts a split makes (0: the network takes none, or they pass a thread's maximum). None when the
    post or the account is not known here, or the text fits what the account is written for."""
    from app.agents.graph.pipeline.versions import account_profile
    from app.services.post_length import post_length
    from app.services.sessions.part_split import split_to_fit
    from app.services.sessions.post_fit import account_texts

    cid = str(cid)
    account = _account(state, cid)
    profile = account_profile(account.get("platform"), account) if account else None
    if post is None or profile is None:
        return None
    texts = [t or "" for t in account_texts(post, cid)[0]]
    length = max((post_length(profile.platform, t) for t in texts), default=0)
    if length <= profile.limit:
        return None
    parts = split_to_fit(texts, profile.limit, profile.platform) if splits(state, cid) else None
    return {"length": length, "limit": profile.limit, "parts": len(parts or [])}


def merge_too_long(results: list[dict]) -> list[dict]:
    """One result for a board post refused as too long on several accounts, so the reply asks once."""
    merged: list[dict] = []
    first_of: dict[tuple, dict] = {}
    for r in results:
        if r.get("code") != "preflight_failed" or not r.get("board_n") or set(r.get("issues") or []) != {TEXT_TOO_LONG}:
            merged.append(r)
            continue
        key = (r.get("op"), r["board_n"])
        first = first_of.get(key)
        if first is None:
            first = first_of[key] = {**r, "connection_ids": list(r.get("connection_ids") or [])}
            merged.append(first)
            continue
        first["connection_ids"] += [c for c in r.get("connection_ids") or [] if c not in first["connection_ids"]]
    return merged


def _uk_parts(n: int) -> str:
    from app.agents.graph.schedule_finalize import _uk_noun

    return f"{n} {_uk_noun(n, 'частину', 'частини', 'частин')}"


def refused_line(state: Any, r: Mapping, uk: bool) -> str:
    """A board post's schedule or publish refused as too long: where, by how much, and the two ways out. "" when the
    account's text is not known here (the caller's generic line)."""
    from app.agents.graph.schedule_finalize import _nets

    post = _on_board(state, r.get("session_post_id"))
    facts = [(name, f) for cid in r.get("connection_ids") or []
             if (name := _nets(state, [cid])) and (f := fit(state, post, cid))]
    if not facts:
        return ""
    n, publish = r.get("board_n"), r.get("op") == "publish_now"
    split = [(name, f["parts"]) for name, f in facts if f["parts"] > 1]
    if uk:
        where = ", ".join(f"{name} (символів: {f['length']}, ліміт {f['limit']})" for name, f in facts)
        line = f"Пост {n} задовгий для {where}, тож там його не {'опубліковано' if publish else 'заплановано'}. "
        if not split:
            return line + "Можу скоротити його, щоб він вліз. Скоротити?"
        into = (f"на {_uk_parts(split[0][1])}" if len(split) == 1
                else "на частини (" + ", ".join(f"{name} — {k}" for name, k in split) + ")")
        there = "там" if len(facts) == 1 else f"для {', '.join(name for name, _k in split)}"
        return line + f"Можу розбити його {there} {into}, зберігши кожне слово, або скоротити. Як краще?"
    where = " and ".join(f"{name} ({f['length']} characters, the limit is {f['limit']})" for name, f in facts)
    line = f"Post {n} is too long for {where}, so it isn't {'published' if publish else 'scheduled'} there. "
    if not split:
        return line + "I can shorten it to fit. Shall I?"
    into = (f"{split[0][1]} parts" if len(split) == 1
            else "parts (" + ", ".join(f"{name}: {k}" for name, k in split) + ")")
    there = "there" if len(facts) == 1 else f"for {' and '.join(name for name, _k in split)}"
    return line + f"I can split it into {into} {there}, every word kept, or shorten it. Which one?"


def heads_up_tail(state: Any, issues: list[list[dict]], posts: list[dict]) -> str:
    """The Heads-up line's end when a too-long text is all that holds the posts (each one's ``issues``), else "".
    ``posts``: the same posts as the turn leaves them (an edit's is not on the board yet), when the caller has them."""
    held = list(dict.fromkeys((n, str(i.get("account_id"))) for n, found in enumerate(issues) for i in found))
    if not held or any(i.get("code") != TEXT_TOO_LONG for found in issues for i in found):
        return ""
    if not any(splits(state, cid) for _n, cid in held):
        return "I can shorten to fit. Shall I?"
    one = fit(state, posts[held[0][0]], held[0][1]) if len(held) == 1 and posts else None
    into = f"{one['parts']} parts" if one and one["parts"] > 1 else "parts"
    return f"I can split the text into {into} there, every word kept, or shorten it. Which one?"


def mark_offered(state: Any, results: list[dict]) -> None:
    """The refusals this reply words by :func:`refused_line`: the Heads-up line leaves them out."""
    from app.agents.graph.pipeline.held_text import mark_said

    for r in results:
        if r.get("code") == "preflight_failed" and r.get("board_n") and TEXT_TOO_LONG in (r.get("issues") or []):
            post = _on_board(state, r.get("session_post_id"))
            mark_said(state, r.get("session_post_id"),
                      [str(c) for c in r.get("connection_ids") or [] if fit(state, post, c)])


__all__ = ["TEXT_TOO_LONG", "fit", "heads_up_tail", "mark_offered", "merge_too_long", "refused_line", "splits"]
