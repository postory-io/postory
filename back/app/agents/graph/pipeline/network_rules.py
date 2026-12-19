"""What the network a Studio turn writes for allows, read from the registry.

Split out of ``planner.py`` and ``thread_edits.py`` (the 500-line cap) on one seam:
the rules a network's registry entry sets for a turn — whether it takes a thread
(this turn's destination, else the selected account's; refused with a note, or
written as another chat account's version), a first comment the chat cannot add,
a THREAD_EDIT that would add parts on a network with none, and the per-part caps
the thread planner is shown. Only structured facts decide: the
planner's fields, the plan's operations, the registry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Optional

from app.agents.graph.pipeline.link_reply import post_links
from app.agents.graph.pipeline.versions import account_threads, chat_accounts
from app.agents.shared.networks import can_thread, network_name, provider_of, providers
from app.agents.shared.turn_quotes import quoted_this_turn
from app.agents.tools.post_core import current_parts, get_post_by_id
from app.agents.tools.post_limits import turn_destination
from app.agents.tools.thread_limits import premium_x_account
from app.services.networks.capability_copy import capability_reason
from app.services.post_length import post_length
from app.services.post_variants import PARTS_OVERRIDE_KEY

if TYPE_CHECKING:
    from app.agents.graph.pipeline.schemas import NormalizedPlan, PostPlan
    from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan


@dataclass(frozen=True)
class ThreadRefusal:
    """A thread the network written for cannot take: the note, and whether another
    account of the chat writes it as its version (``versions.build_versions``)."""

    note: str
    version_thread: bool = False
    version_thread_parts: Optional[int] = None


def thread_refusal(platform: str) -> str:
    """The note a thread request gets on a network that cannot post threads.

    It names only the network in hand, from the registry (a list of the platforms
    that CAN thread drifted: it left out Bluesky).
    """
    return f"{network_name(platform)} takes no threads, so each post stands alone."


def _post_main_platform(state: Any, post: Optional[Mapping]) -> Optional[str]:
    """The network of ``post``'s own main account (``post_limits.main_account_id``), None when unknown. Its other
    accounts are not judged: a network that takes no threads gets part 1 of a thread."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.tools.post_limits import main_account_id

    main = main_account_id(state, post) if post else None
    nets = {str(a.get("id")): str(a.get("platform") or "") for a in connected_accounts(state) if a.get("id")}
    return (nets.get(str(main)) or None) if main else None


def no_thread_platform(state: Any, post: Optional[Mapping] = None) -> Optional[str]:
    """The network this turn writes for that takes no threads, or None.

    This turn's validated destination ("a thread for LinkedIn", ``post_limits.turn_destination``) when there is
    one, and only it: "a thread for X" in a chat whose main account is Pinterest is X's thread (qa D1). Else, for
    a change of ``post``, the network of its own main account (an X post in a Pinterest chat takes parts; an X
    post also going to Pinterest too, Pinterest's version stays one post). Else the selected account's platform.
    With none known the thread request is honoured (no account picked: the user asked for it).
    """
    destination = turn_destination(state)
    if destination:
        return None if can_thread(destination) else destination
    platform = _post_main_platform(state, post) or state.get("social_connection_platform")
    return platform if platform and not can_thread(platform) else None


def first_comment_asked(state: Any, plan: "PostPlan") -> bool:
    """The user asked this turn for a first comment (the planner's
    ``first_comment``, its quote this turn's words)."""
    return bool(plan.first_comment and quoted_this_turn(
        state, plan.first_comment_quote, brief_ok=True, asked_ok=True))


def first_comment_why(state: Any) -> str:
    """Why the network written for (this turn's destination, else the selected
    account's) takes no first comment, in the registry's words (``capability_copy``);
    "" when it takes one or is unknown."""
    provider = provider_of(turn_destination(state) or state.get("social_connection_platform"))
    if provider is None:
        return ""
    return capability_reason("first_comment", provider.capability_state(None, "first_comment"),
                             provider.network_name) or ""


def _link_place(post: Mapping[str, Any]) -> tuple[str, int]:
    """Where a saved post's link sits: ("reply", part) in a part after the first (each
    one a reply under the post), ("end", 1) ending part 1, ("in", 1) inside it, or
    ("none", 0). Read from the post's link spans (``post_links``), never its words."""
    parts = [p for p in (post.get("parts") or []) if p and p.strip()] or [post.get("post") or ""]
    for number in range(len(parts), 0, -1):
        links = post_links(parts[number - 1])
        if not links:
            continue
        if number > 1:
            return "reply", number
        return ("end" if parts[0].rstrip().endswith(links[-1]) else "in"), 1
    return "none", 0


def first_comment_note(norm: "NormalizedPlan", posts: list[Mapping[str, Any]]) -> str:
    """What the turn says of the first comment the user asked for: the chat adds none.

    It says where the link went, from the saved posts (a link at the end of a
    LinkedIn post, or in part 2 on X, was left unsaid and the user sent to the post
    editor's first comment, a duplicate). Only with no link placed does it point to a
    part card's "Add comment / post" — or, on a network that takes
    none, say so. English; finalize localizes it.
    """
    if not norm.first_comment or not posts:
        return ""
    places = {_link_place(post) for post in posts if post}
    place, part = places.pop() if len(places) == 1 else ("in", 1)
    post = "each post" if len(posts) > 1 else "the post"
    where = {
        "reply": f"the link is in part {part}, a reply under {post}",
        "end": f"the link is at the end of {post}",
        "in": f"the link is in {post} itself",
    }.get(place)
    why = norm.first_comment_why
    if why:
        return f"{why}, so {where}." if where else f"{why}, so {post} has none."
    if where:
        return f"The chat adds no first comment; {where}."
    return "The chat writes the post itself and adds no first comment: in the post editor, a part card's \"Add comment / post\" (or \"Add comment\") adds one."


def other_account_threads(state: Any) -> bool:
    """Another account of the chat takes threads (its version may be one)."""
    return any(account_threads(platform, context) for _, platform, context in chat_accounts(state)[1:])


def refuse_thread(state: Any, thread_parts: Optional[int]) -> Optional[ThreadRefusal]:
    """The refusal of this turn's thread, or None when the network written for takes one.

    Only a network KNOWN not to thread refuses (``no_thread_platform``); with none
    known the thread request is honoured. The main account taking none while another
    account of the chat does: the shared post stays one post and that account's
    version is the thread, of ``thread_parts`` parts when named.
    """
    platform = no_thread_platform(state)
    if not platform:
        return None
    if platform != turn_destination(state) and other_account_threads(state):
        parts = max(2, min(int(thread_parts), 25)) if thread_parts is not None else None
        return ThreadRefusal(f"{network_name(platform)} takes no threads, so its post stands alone.", True, parts)
    return ThreadRefusal(thread_refusal(platform))


def _version_threads(state: Any, post: Optional[Mapping]) -> str:
    """The networks of ``post``'s accounts whose own stored version has several parts, named; "" for none."""
    from app.agents.graph.pipeline.post_accounts import post_accounts

    settings = (post or {}).get("per_connection_settings") or {}
    if not settings:
        return ""
    names = [network_name(platform) for account_id, platform, _ctx in post_accounts(state, dict(post), contexts=False)
             if account_threads(platform)
             and len((settings.get(str(account_id)) or {}).get(PARTS_OVERRIDE_KEY) or []) > 1]
    return " and ".join(dict.fromkeys(names))


def no_thread_refusal(state: Any, plan: "ThreadEditPlan") -> str:
    """The refusal of a plan that adds parts to a post the network written for takes
    as one post only (``no_thread_platform``: this turn's destination, else the
    post's own accounts, else the main account's); "" otherwise. Read from the plan's operations, never the
    message's words: nothing is applied, nothing charged. Where
    another account of the post already has it as a thread (its stored version, e.g. kept
    text split by code earlier in the batch) the line says that too. No first
    person past tense: translated, it is gendered (turn_notes)."""
    posts = list(state.get("posts") or [])
    for post_id in dict.fromkeys(op.post_id for op in plan.operations):
        ops = [op.action for op in plan.operations if op.post_id == post_id]
        post = get_post_by_id(posts, post_id)
        parts = len(current_parts(post)) if post else 0
        platform = no_thread_platform(state, post)  # the post's own accounts when it has them
        if platform and "add" in ops and parts + ops.count("add") - ops.count("remove") > 1:
            if threads := _version_threads(state, post):
                return (f"The post is a thread on {threads}; {network_name(platform)} takes no threads, so there it "
                        "stays one post.")
            return f"{network_name(platform)} takes no threads, so the post stays one post."
    return ""


def named_platform_over_lines(state: Any) -> str:
    """Parts over each capped platform's limit, should the planner target that platform.

    Every capped platform is listed: which one the user names is the planner's
    read (destination_platform), never a word list's.
    """
    lines = []
    for provider in providers():
        platform, cap = provider.platform, provider.text.limit
        if not can_thread(platform):
            continue  # a part limit only binds a network that takes threads
        if provider.text.premium_limit and premium_x_account(state):
            continue  # a Premium X account publishes long parts
        over = [
            f"post {post['id']} part {j}: {length} characters"
            for post in state.get("posts") or [] if post.get("id")
            for j, length in enumerate(
                (post_length(platform, part.rstrip()) for part in current_parts(post)), 1)
            if length > cap
        ]
        if over:
            lines.append(f"\nIf you set destination_platform={platform}, these parts are over its "
                         f"{cap}-character limit and need an edit op: " + "; ".join(over))
    return "".join(lines)


def delay_refusal(state: Any, plan: "ThreadEditPlan") -> str:
    """A positive wait needs the network's part_delay capability; clearing an old wait is always allowed."""
    from app.agents.shared.connected_accounts import connected_accounts
    from app.agents.tools.post_limits import card_account_ids

    posts = {str(p.get("id")): p for p in state.get("posts") or []}
    accounts = {str(a.get("id")): a for a in connected_accounts(state)}
    for op in plan.operations:
        if op.action not in ("add", "delay") or not op.delay_seconds:
            continue
        post = posts.get(str(op.post_id))
        if post is None:
            continue
        for cid in card_account_ids(state, post):
            provider = provider_of((accounts.get(str(cid)) or {}).get("platform"))
            if provider is not None and can_thread(provider.platform):
                reason = capability_reason("part_delay", provider.capability_state(None, "part_delay"), provider.network_name)
                if reason:
                    return reason
    return ""
