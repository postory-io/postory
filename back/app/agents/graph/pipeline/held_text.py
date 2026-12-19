"""A single post of the user's own text kept as written past a network's limit.

By hand an over-limit text stays in its card and only its publish is held; the chat keeps the user's exact words
the same way. Here: the one line that says so (:func:`over_line`), and which accounts of a post this turn's reply
already named (:func:`mark_said`), so the Heads-up line (``blocker_line``) does not say "too long" for them again.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

#: ``{"turn": the turn's id, "posts": {post id: [account ids]}}``: this turn's only, whatever an earlier one left.
SAID_KEY = "_too_long_said"


def over_line(platform: str, limit: int, context: Optional[Mapping[str, Any]], length: int,
              extra: bool = False) -> str:
    """The line for a text of ``length`` past an account's ``limit``, kept as written there: held until it is
    shortened (or made a thread, where the network threads), or — an X account whose tier is unread, which delivery
    does not refuse — out only with a paid plan. ``extra``: not the post's main account, so the ask names its network
    (a plain "make it a thread" is the main account's). English; finalize localizes every note."""
    from app.agents.graph.pipeline.versions import account_threads
    from app.agents.shared.networks import network_name
    from app.services.networks.registry import PROVIDERS

    name, provider = network_name(platform), PROVIDERS.get(platform)
    lead = f"Your text is over {name}'s {limit:,} characters, so it stays as written there"
    if provider is None:  # a network Studio only writes for
        return f"{lead}."
    threads = account_threads(platform, context or {})
    ask = ("shorten it or make it a thread" if threads else "shorten it") + (f" for {name}" if extra else "")
    if length <= provider.text.publish_limit(context or {}):
        return f"{lead} and can go out only from a paid {name} account — otherwise ask to {ask}."
    if extra:
        return f"{lead} and can't go out on {name} — ask to {ask}."
    ways = "shortened or made a thread — ask for either" if threads else "shortened — just ask"
    return f"{lead} and can't go out on {name} until it's {ways}."


def kept_over(state: Any, norm: Any, text: str) -> tuple[str, list[str]]:
    """``(line, account ids)`` for a post saved as ``text`` that its main account's limit does not hold: that
    network's line and the post's accounts there. Empty when it fits there, or no account or network caps it (the
    built-in default is no one's limit)."""
    from app.agents.graph.pipeline.destination_account import version_accounts
    from app.agents.graph.pipeline.post_accounts import chat_accounts
    from app.agents.graph.pipeline.versions import account_profile
    from app.agents.tools.post_limits import TURN_DESTINATION_ACCOUNT_KEY, counting_platform
    from app.services.post_length import post_length

    accounts = version_accounts(state, chat_accounts(state))
    pick = state.get(TURN_DESTINATION_ACCOUNT_KEY)
    if not accounts and isinstance(pick, Mapping) and pick.get("id"):  # the user's account the chat does not hold
        accounts = [(str(pick["id"]), pick.get("platform"), pick.get("context") or {})]
    profile = account_profile(accounts[0][1], accounts[0][2]) if accounts else None
    if profile is None:  # on no account yet: the network it is written for
        platform = counting_platform(norm.content_platform)
        limit = norm.char_limit if norm.char_limit is not None else norm.delivery_limit
        if not platform or limit is None or norm.char_limit_is_default:
            return "", []
        own = counting_platform(state.get("social_connection_platform")) == platform and not pick
        context = state.get("_social_connection_data") if own else None
        return over_line(platform, limit, context, post_length(platform, text)), []
    length = post_length(profile.platform, text)
    if length <= profile.limit:
        return "", []
    line = over_line(profile.platform, profile.limit, accounts[0][2], length)
    return line, [a for a, platform, context in accounts if account_profile(platform, context) == profile]


def mark_said(state: Any, post_id: Any, account_ids: Iterable[str]) -> None:
    """This turn's reply says ``post_id`` is too long for ``account_ids``."""
    ids = [str(a) for a in account_ids]
    if not ids:
        return
    posts = _said(state)
    state[SAID_KEY] = {"turn": _turn(state), "posts": {
        **posts, str(post_id): list(dict.fromkeys([*posts.get(str(post_id), []), *ids]))}}


def without_said(state: Any, post_id: Any, issues: list[dict]) -> list[dict]:
    """``issues`` without the "too long" of an account this turn's reply already named for the post."""
    said = _said(state).get(str(post_id)) or []
    return [i for i in issues if not (i.get("code") == "text_too_long" and str(i.get("account_id")) in said)]


def _turn(state: Any) -> Any:
    from app.agents.shared.constants import TURN_RECORD_KEY

    record = state.get(TURN_RECORD_KEY)
    return record.get("task_id") if isinstance(record, Mapping) else None


def _said(state: Any) -> dict[str, list[str]]:
    kept = state.get(SAID_KEY)
    return dict(kept.get("posts") or {}) if isinstance(kept, Mapping) and kept.get("turn") == _turn(state) else {}


__all__ = ["SAID_KEY", "kept_over", "mark_said", "over_line", "without_said"]
