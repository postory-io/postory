"""Character-limit resolution and rejection shared by post creation and editing."""

from collections.abc import Mapping
from typing import Any, Optional

from app.agents.generation_turn import turn_char_limit
from app.services.post_formats import PostFormatCard, chat_format, fitting_limit

# ─── Character limits ────────────────────────────────────────────────────────


# The writing destination is declared by the planners (``destination_platform`` on
# PostPlan / EditPlan / ThreadEditPlan): telling "a post FOR Bluesky" from "a post
# ABOUT Bluesky" is language understanding. Each planner also quotes the words that
# named it (``destination_quote``); code keeps the platform only when that quote is
# in this turn's message or hand-off brief (or the request the last turn answered
# with a question), so a platform carried over from an earlier turn never
# caps this one.
TURN_DESTINATION_KEY = "_turn_destination_platform"
# The account that destination resolved to on a create turn
# (``pipeline/destination_account.py``): ``{"platform", "id", "status", ...}`` —
# ``id`` None when the user has no account, or several, on that network. Cleared
# with the destination: a stale one never re-points a later turn's post.
TURN_DESTINATION_ACCOUNT_KEY = "_turn_destination_account"
# The other networks the same new post was asked for ("for X and Threads"):
# the create planner's ``also_destinations``, kept under the same quote.
TURN_ALSO_KEY = "_turn_also_destinations"


def validated_destination(state: Any, declared: Optional[str], quote: Optional[str]) -> Optional[str]:
    """The declared destination when its quote is this turn's own words — or one wrong
    edge word off them and still naming the network (``turn_quotes.quoted_but_an_edge_word``:
    "a Threads post" for "one short Threads post"). A network carried from an
    earlier turn, or named this turn only as a topic, is still dropped.

    The networks a post may be written for are the registry's, plus the writing-only
    ones (``shared/networks.destination_platforms``).
    """
    from app.agents.shared.networks import canonical_platform, destination_platforms, platform_names
    from app.agents.shared.turn_quotes import quoted_but_an_edge_word, quoted_this_turn

    name = canonical_platform(declared) or ""
    if name not in destination_platforms():
        return None
    if quoted_this_turn(state, quote, brief_ok=True, asked_ok=True):
        return name
    rescued = quoted_but_an_edge_word(state, quote, platform_names(name), brief_ok=True, asked_ok=True)
    return name if rescued else None


def set_turn_destination(
    state: Any, declared: Optional[str], quote: Optional[str] = None, also: Optional[list] = None,
) -> Optional[str]:
    """Record this turn's validated destination (None clears a stale one, and the
    account an earlier destination resolved to with it) and the other networks
    ``also`` named for the same post (none without a destination)."""
    named = state[TURN_DESTINATION_KEY] = validated_destination(state, declared, quote)
    state[TURN_DESTINATION_ACCOUNT_KEY] = None
    others = [validated_destination(state, n, quote) for n in also or []] if named else []
    state[TURN_ALSO_KEY] = [n for n in dict.fromkeys(others) if n and n != named]
    return named


def turn_destination_account(state: Any) -> Optional[dict]:
    """The account this turn's destination resolved to, when it is not the chat's
    main one (``pipeline/destination_account.py``), else None."""
    account = state.get(TURN_DESTINATION_ACCOUNT_KEY)
    return account if isinstance(account, dict) and account.get("status") != "main" else None


def main_account_id(state: Any, post: Optional[Mapping]) -> str:
    """The account ``post``'s main version goes to, as its card, a save and the queue read it
    (``studio_drafts.card_connection_id``): its own, else (a chat never pinned, ``sessions/account_set``)
    the one it was written for (``account_set.legacy_main``), else the chat's main one;
    "" for a card on no account or a chat with none."""
    from app.services.sessions.account_set import legacy_main

    post = post or {}
    if post.get("social_connection_id"):
        return str(post["social_connection_id"])
    if for_no_account(post):
        return ""
    return str(legacy_main(state, post) or state.get("social_connection_id") or "")


def card_account_ids(state: Any, post: Optional[Mapping]) -> list[str]:
    """The accounts a board card goes to, as its picker ticks them: its main
    account (:func:`main_account_id`; none for a card on no account) and each account its
    ``per_connection_settings`` marks ``target``. One answer for placing (``op_accounts.
    resolve_accounts``) and edits (``post_accounts.post_accounts``). Each post owns them
    (``sessions/account_set``)."""
    post = post or {}
    main = main_account_id(state, post)
    ids = [main] if main else []
    marked = [str(cid) for cid, entry in (post.get("per_connection_settings") or {}).items()
              if isinstance(entry, Mapping) and entry.get("target") is True]
    return list(dict.fromkeys(ids + marked))


def post_account(state: Any, post: Optional[dict]) -> Optional[dict]:
    """The account ``post`` goes to when it is not the chat's main one (:func:`main_account_id`)
    a card put on another account (or the user's pick on the card), or one on no
    account of its own written for another network than the chat's main one:
    ``{"id", "platform", "text_limit"}``, else None. ``text_limit``: the chat's block for an
    account it holds; for an X account outside the chat, its own (:func:`_connected_text_limit`:
    280 for a free or unknown tier, it was None, so such a post was capped by nothing);
    None for another network's account outside the chat (its cap is the network's own)."""
    from app.agents.graph.pipeline.versions import chat_accounts
    from app.agents.shared.connected_accounts import connected_accounts

    account_id = main_account_id(state, post)
    if not account_id or account_id == str(state.get("social_connection_id") or ""):
        return None
    for cid, platform, context in chat_accounts(state)[1:]:
        if str(cid) == account_id:
            return {"id": account_id, "platform": platform, "text_limit": context.get("text_limit")}
    for account in connected_accounts(state):
        if str(account.get("id")) == account_id:
            return {"id": account_id, "platform": account.get("platform"),
                    "text_limit": _connected_text_limit(state, account)}
    return None


def _connected_text_limit(state: Any, account: dict) -> Optional[int]:
    """An X account's per-post limit as the chat would hold it (``sessions.accounts.account_context``,
    read by ``destination_account._load_context``, as ``kept_account`` does), kept on this turn's
    connected-account entry (the list is read afresh each turn, so is the tier); None for another
    network or when unreadable."""
    if counting_platform(account.get("platform")) != "x":
        return None
    if "text_limit" not in account:
        from app.agents.graph.pipeline.destination_account import _load_context

        limit = _load_context(state, str(account.get("id"))).get("text_limit")
        if limit is None:
            return None  # unreadable this call: not kept, so a later call reads it again
        account["text_limit"] = limit
    return account["text_limit"]


def for_no_account(post: Optional[dict]) -> bool:
    """A card the user took every account off (``studio_drafts.ACCOUNTS_CLEARED_KEY``): it
    goes to none, so the chat's main account neither names its network nor caps it."""
    from app.services.studio_drafts import ACCOUNTS_CLEARED_KEY

    return bool((post or {}).get(ACCOUNTS_CLEARED_KEY))


def _account_in_force(state: Any, post: Optional[dict] = None) -> Optional[dict]:
    """The account a post goes to when it is not the chat's main one: this turn's
    destination account, else ``post``'s own (:func:`post_account`), else no account
    (``id`` None) for a card on none; None — the main one."""
    account = turn_destination_account(state)
    if account is not None:
        return account
    if for_no_account(post):
        return {"id": None, "platform": None, "text_limit": None}
    return post_account(state, post)


def server_limit(state: Any, account_id: Any, platform: Optional[str]) -> Optional[int]:
    """The limit of ``account_id`` on ``platform`` where each account has its own (a Mastodon server's), from this
    turn's connected accounts, no read; else None, the network's holds. X's is its tier's (:func:`x_account_limit`)."""
    from app.agents.shared.connected_accounts import cached_connected_accounts
    from app.agents.shared.networks import provider_of

    provider = provider_of(platform)
    if provider is None or provider.text.premium_limit is not None:
        return None
    entry = next((a for a in cached_connected_accounts(state) if str(a.get("id")) == str(account_id or "")), {})
    return entry.get("text_limit") if entry.get("platform") == provider.platform else None


def post_server_limit(state: Any, post: Optional[dict], platform: Optional[str]) -> Optional[int]:
    """:func:`server_limit` of the account the board ``post`` goes to; a post not written yet has none (its length
    is the network's usual one)."""
    if not post:
        return None
    account = _account_in_force(state, post)
    return server_limit(state, account.get("id") if account is not None else state.get("social_connection_id"), platform)


def turn_account_platform(state: Any, post: Optional[dict] = None) -> Optional[str]:
    """The platform of the account this turn's posts go to: the destination's
    account when the turn named a network the chat's main account is not on (None
    when the user has no account, or several, there), else ``post``'s own account
    when it is not the main one, else the main account's."""
    account = _account_in_force(state, post)
    if account is not None:
        return account.get("platform") if account.get("id") else None
    return state.get("social_connection_platform")


#: The state keys that name the account a post is written as: its writer
#: instructions, voice examples and posting language are read through them.
_WRITING_KEYS = ("social_connection_id", "social_connection_platform",
                 "social_connection_username", "_social_connection_data")


class _WritingView(Mapping):
    """``state`` read with the account keys of another account (read-only)."""

    def __init__(self, base: Any, over: dict):
        self._base, self._over = base, over

    def __getitem__(self, key):
        return self._over[key] if key in self._over else self._base[key]

    def get(self, key, default=None):
        return self._over[key] if key in self._over else self._base.get(key, default)

    def __contains__(self, key) -> bool:
        return key in self._over or key in self._base

    def __iter__(self):
        # ADK's ``State`` is no mapping: it has ``to_dict`` and no ``keys``.
        base = self._base.to_dict() if hasattr(self._base, "to_dict") else self._base
        return iter(dict.fromkeys([*base, *self._over]))

    def __len__(self) -> int:
        return len(list(iter(self)))

    def __bool__(self) -> bool:
        return True


def writing_state(state: Any) -> Any:
    """``state`` as a writer of this turn's new posts reads the account: the account
    the post is written for wins. A destination on another account
    (``pipeline/destination_account.py``) — that account, its own context; the post
    on no account (none, or several, on the network) — no account, so the global
    instructions alone; else ``state`` itself, the chat's main account."""
    account = turn_destination_account(state)
    if account is None:
        return state
    if not account.get("id"):
        return account_view(state, None, None, None, None)
    return account_view(state, account["id"], account.get("platform"), account.get("username"),
                        account.get("context"))


def account_view(state: Any, account_id: Optional[str], platform: Optional[str],
                 username: Optional[str], context: Optional[Mapping]) -> Mapping:
    """``state`` read as written for this account (None: for no account)."""
    return _WritingView(state, dict(zip(_WRITING_KEYS, (account_id, platform, username, context))))


def turn_destination(state: Any) -> Optional[str]:
    return state.get(TURN_DESTINATION_KEY)


def content_platform_for_turn(state: Any, post: Optional[dict] = None) -> Optional[str]:
    """Current target wins, then the post's own account when it is not the chat's main
    one; an old post hint applies only without a selected account. A card on no
    account keeps the network it was written for: "make it more upbeat" of a LinkedIn
    card with no account never turns it into the chat's X post."""
    if for_no_account(post) and (post or {}).get("content_platform"):
        return turn_destination(state) or post["content_platform"]
    own = post_account(state, post)
    return (turn_destination(state) or (own or {}).get("platform")
            or state.get("social_connection_platform") or (post or {}).get("content_platform"))


def platform_cap_note(state: Any, requested: Optional[int], limit: Optional[int],
                      content_platform: Optional[str], post: Optional[dict] = None) -> Optional[str]:
    """The note when a platform's hard cap, not the user's number, set ``limit``.

    Read from the caps themselves (``platform_caps``), never from the limit's
    description text. English; finalize localizes every note into
    the turn's reply language.
    """
    if requested is None or limit is None or requested <= limit:
        return None
    caps = platform_caps(state, content_platform, post)
    if not caps or caps[0][0] != limit:
        return None
    platform = caps[0][1]
    return f"{platform} allows {limit} characters per post, so it stays under {limit} instead of {requested}."


def platform_caps(state: Any, content_platform: Optional[str],
                  post: Optional[dict] = None) -> list[tuple[int, str]]:
    """The hard platform caps on this post, lowest first: (characters, platform name).
    ``post``: a board post, capped by its own account when that is not the main one.

    Each network's number is its provider's (``services/networks``): a network with
    no paid tier caps at its limit (a board post's Mastodon account at its server's, :func:`server_limit`). X caps only a selected free account (280): a paid
    one, Premium Basic included, is not capped here — delivery still refuses past its
    25,000 (``x_account_limit``).
    """
    from app.agents.shared.networks import provider_of

    caps = []
    for platform in {turn_account_platform(state, post), content_platform}:
        provider = provider_of(platform)
        if provider is not None and provider.text.premium_limit is None:
            caps.append((post_server_limit(state, post, platform) or provider.text.limit, provider.network_name))
    if is_free_x_account(state, post):
        from app.services.networks.registry import get_provider

        caps.append((x_account_limit(state, post), get_provider("x").network_name))
    return sorted(caps)


def unknown_x_tier_note(state: Any, posts: list[Optional[dict]]) -> Optional[str]:
    """A note when a post written FOR X this turn may be too long for a free X account.

    A post is written for X when this turn's validated destination is X, or when
    the turn names none, no account is selected and the post's own saved
    ``content_platform`` is X ("make it longer" of an X post). The tier is
    then unknown and nothing capped the post: say so rather than cap it.
    A selected X account is capped (free) or needs no cap (Premium) by
    ``resolve_char_limit``, and so is a post on another X account than the chat's main one
    (:func:`post_account`: pinned, or written for X; or the one this turn picked)
    when its tier is read; when that read failed, the note. A card the user took every account off (:func:`for_no_account`)
    is not on the chat's account, so its tier is unknown too, whatever account the chat
    has (a 622-char X card on none said nothing). Each part of a thread must
    fit. English; finalize localizes every note into the turn's reply language.
    """
    account = counting_platform(state.get("social_connection_platform"))
    destination = turn_destination(state)
    board = {str(p.get("id")): p for p in state.get("posts") or [] if isinstance(p, dict)}

    def card(post: dict) -> dict:  # a staged update names its board post by ``post_id``
        return board.get(str(post.get("post_id") or post.get("id")), {})

    def written_for_x(post: dict) -> bool:
        if for_no_account(post) or for_no_account(card(post)):
            platform = destination or post.get("content_platform") or card(post).get("content_platform")
            return counting_platform(platform) == "x"
        # On another account than the chat's main one, as :func:`_account_in_force` caps it: its tier;
        # the account this turn picked too. A destination on no one account leaves it unknown.
        picked = turn_destination_account(state)
        own = picked if picked is not None else post_account(state, card(post) or post)
        if own is not None and own.get("id"):
            return counting_platform(own.get("platform")) == "x" and not own.get("text_limit")
        if account == "x":
            return False
        if destination is not None:
            return destination == "x"
        return not account and counting_platform(post.get("content_platform")) == "x"

    if destination is not None and destination != "x":
        return None
    for_x = [post for post in posts if post and written_for_x(post)]
    from app.services.networks.registry import get_provider
    from app.services.post_length import post_length

    limit = get_provider("x").text.limit
    over = sum(
        1 for post in for_x
        if any(post_length("x", text or "") > limit
               for text in (post.get("parts") or [post.get("post") or post.get("content") or ""]))
    )
    if not over:
        return None
    if over == 1 and len([p for p in posts if p]) == 1:
        longer, them = "this post is longer", "it"
    elif over == 1:
        longer, them = "one of these posts is longer", "it"
    else:
        longer, them = f"{over} of these posts are longer", "them"
    return (
        f"Free X accounts publish up to {limit} characters per post, and {longer}. "
        f"Pick your X account to fit its limit; X Premium publishes {them} as is."
    )


def resolve_char_limit(
    state: Any, user_limit: Optional[int] = None, content_platform: Optional[str] = None,
    post: Optional[dict] = None, *, card: Optional[PostFormatCard] = None,
) -> tuple[Optional[int], Optional[str]]:
    """Determine the effective character limit from session state.

    Returns (limit, description) or (None, None) if no limit applies.

    Precedence among preferences: a limit the user typed THIS turn ("make it under
    200 chars") is their most recent and most explicit instruction and wins over the
    chat's Length. ``card``: the post format whose limit holds the text being written,
    the lower of it and the limit (a One-Liner is a stricter promise than a Length of
    500). The caller decides: none beside a number typed this turn, on an edit of a
    longer text or on the user's own words kept — a blanket minimum silently
    overrode the number the user had just asked for.
    """
    if user_limit is not None:
        limit = int(user_limit)
        description = f"user-requested ({limit} chars)"
    else:
        config_limit = turn_char_limit(state)
        limit = int(config_limit) if config_limit is not None else None
        description = f"config limit ({limit} chars)" if limit is not None else None

    if card is not None and card.max_chars is not None and (limit is None or card.max_chars < limit):
        limit = card.max_chars
        description = f"post format '{card.name}' limit ({limit} chars)"

    # Delivery caps are hard platform boundaries, not standing preferences.
    for hard, platform in platform_caps(state, content_platform, post):
        if limit is None or limit > hard:
            limit, description = hard, f"{platform} platform limit ({hard} chars)"
    return limit, description


def fitting_format(state: Any, parts: Any, content_platform: Optional[str] = None) -> Optional[PostFormatCard]:
    """The chat's post format when an EDIT of this text keeps its limit: one post that already fits it, counted
    as its network counts; else None — an edit never cuts a longer text down to the format chosen."""
    from app.services.post_length import post_length

    card = chat_format(state)
    texts = [str(part or "") for part in ([parts] if isinstance(parts, str) else parts or [])]
    return card if fitting_limit(card, [post_length(counting_platform(content_platform), text) for text in texts]) else None


def x_account_limit(state: Any, post: Optional[dict] = None) -> Optional[int]:
    """The selected X account's per-post limit, from the X provider: 25,000 when X
    told us the account is paid (a badge, or a subscription — Premium Basic has no
    badge), else 280. None when the selected account is not an X one.

    Only the selected account's tier is known: X named as the content platform
    while another account (or none) is selected caps nothing.
    """
    from app.services.networks.registry import get_provider

    account = _account_in_force(state, post)
    if account is not None:
        # The post goes to another account: its own limit when the
        # chat holds it (``account_context``), else its tier is unknown.
        limit = account.get("text_limit") if counting_platform(account.get("platform")) == "x" else None
        return int(limit) if limit else None
    if counting_platform(state.get("social_connection_platform")) != "x":
        return None
    data = state.get("_social_connection_data")
    return get_provider("x").text.advise_limit(data if isinstance(data, dict) else None)


def is_free_x_account(state: Any, post: Optional[dict] = None) -> bool:
    """The account the post goes to is X and not known paid: X's 280 binds it."""
    from app.services.networks.registry import get_provider

    return x_account_limit(state, post) == get_provider("x").text.limit


def counting_platform(platform: Optional[str]) -> Optional[str]:
    """The platform whose counting rule measures a post ("twitter" is X, by its aliases)."""
    from app.agents.shared.networks import canonical_platform

    return canonical_platform(platform)


#: In every writer's length rule. Told to count, a thinking model counts every draft: Grok 4.7 spent up to 10,700
#: tokens (120 s, the writer's timeout) on one "make it shorter", Gemini 4 twice what the post needed.
LENGTH_BY_EYE = "Judge the length by eye, never count characters one by one: code measures the result."


def counting_note(platform: Optional[str]) -> str:
    """How the platform counts, for a writer brief; empty where it is plain characters
    (the provider's ``text.counting``)."""
    from app.agents.shared.networks import provider_of
    from app.services.post_length import counting_note as network_counting_note

    name = counting_platform(platform)
    provider = provider_of(name)
    if provider is None or provider.text.counting == "code_points":
        return ""
    return f" Counted as the platform counts: {network_counting_note(name)}"


def target_floor(target: int) -> int:
    """The shortest a post should run against an approximate length: about -25%."""
    return int(target) - int(target) // 4


def target_ceiling(target: int) -> int:
    """The longest a post may run against an approximate length: about +25%."""
    return int(target) + (int(target) + 3) // 4


def effective_char_target(
    target: Optional[int], char_limit: Optional[int], is_default: bool
) -> Optional[int]:
    """The approximate length to aim for: never above a real (user, type or platform) cap."""
    if target is None or target <= 0:
        return None
    return min(int(target), char_limit) if char_limit is not None and not is_default else int(target)


def format_target_rejection(
    length: int, target: int, attempt: int, platform: Optional[str] = None,
) -> str:
    """The retryable rejection of a post far over the approximate length the user asked for."""
    return (
        f"Post is {length} characters, but the user asked for about {target} characters "
        f"per post (at most {target_ceiling(target)}).{counting_note(platform)} "
        f"Cut it to about {target} characters: remove about {length - target}. "
        f"(attempt {attempt}/5)"
    )


def check_char_violation(
    content: str, char_limit: int, platform: Optional[str] = None
) -> Optional[dict[str, int]]:
    """Return {"length", "over_by"} when content exceeds the limit, else None.

    Measured the way ``platform`` counts (``services/post_length``: X weighs a
    link 23 and an emoji or CJK character 2, Bluesky counts graphemes) so a
    Studio post agrees with draft validation and publish; plain characters
    (code points) where no platform is known.
    """
    from app.services.post_length import post_length

    content_length = post_length(counting_platform(platform), content)
    if content_length <= char_limit:
        return None
    return {"length": content_length, "over_by": content_length - char_limit}


def format_char_rejection(
    length: int, over_by: int, char_limit: int, platform_name: Optional[str], attempt: int,
    platform: Optional[str] = None, room: bool = True,
) -> str:
    """The retryable char-limit rejection message (same wording for both engines). ``room``: the writer is told to
    aim 20 under the limit (``lean_length.keeps_room``)."""
    return (
        f"Post is {length} characters ({over_by} over the limit). "
        f"The restriction for {platform_name} is {char_limit} characters."
        f"{counting_note(platform)} "
        f"You MUST remove at least {over_by} characters. "
        + (f"Aim for under {max(char_limit - 20, 1)} to be safe. " if room else "") +
        f"(attempt {attempt}/5)"
    )


def format_char_final_rejection(
    length: int, char_limit: int, platform_name: Optional[str]
) -> str:
    """The give-up char-limit message after the last allowed attempt."""
    return (
        f"Post is {length} characters but the restriction for "
        f"{platform_name} is {char_limit} characters. "
        f"Maximum 5 attempts reached. Stop trying."
    )
