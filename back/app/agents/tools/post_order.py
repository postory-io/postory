"""Keep parallel batch creations in the planner's order across state views."""

from typing import Any, Callable, Optional

# A replacement's place on the board: the card that followed the replaced post,
# and the index it had. Transient — the merge consumes them.
SLOT_BEFORE_KEY = "slot_before_id"
SLOT_INDEX_KEY = "slot_index"
#: The replaced card's own board index: orders replacements that share one slot (two cards
#: side by side replaced each by its own).
SLOT_RANK_KEY = "slot_rank"
SLOT_KEYS = (SLOT_BEFORE_KEY, SLOT_INDEX_KEY, SLOT_RANK_KEY)


def order_pending_posts(posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort ordinal-bearing posts within their slots; leave other posts in place.

    Edits and translation copies carry no planned ordinal. Their order remains
    the caller's existing order, including when they share a pending batch.
    """
    ordered = iter(sorted(
        (post for post in posts if isinstance(post.get("planned_ordinal"), int)),
        key=lambda post: post["planned_ordinal"],
    ))
    return [
        next(ordered) if isinstance(post.get("planned_ordinal"), int) else post
        for post in posts
    ]


def replace_slot(archived: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The board place of an archived post (``remember_restore_position``'s anchor)."""
    if not archived or not isinstance(archived.get("restore_index"), int):
        return None
    return {SLOT_BEFORE_KEY: archived.get("restore_before_id"), SLOT_INDEX_KEY: archived["restore_index"]}


def place_pending_posts(
    existing: list[Any],
    pending: list[dict[str, Any]],
    id_of: Callable[[Any], Any] = lambda post: post.get("id"),
) -> list[Any]:
    """``existing`` with ``pending`` added: each replacement in its own slot, the rest after.

    A post written to replace one card (a Recreate of the selected post) goes
    where that card was — before the card that followed it, else at its index —
    instead of to the end of the board. Several replacements each go to their own
    slot: "recreate posts 1 and 3" put both where post 1 was, and old post 2 read as
    post 3; those sharing one slot keep their rank, else their order.
    ``pending`` dicts are copied without the slot keys; ``existing`` items are
    returned as they are, except one a pending post shares its id with: the pending
    one takes its place, so no id is on the board twice.
    """
    on_board = {id_of(item): i for i, item in enumerate(existing) if id_of(item) is not None}
    result = list(existing)
    fresh: list[dict[str, Any]] = []
    for post in pending:
        place = on_board.get(post.get("id"))
        if place is None:
            fresh.append(post)
        else:
            result[place] = {k: v for k, v in post.items() if k not in SLOT_KEYS}

    def point(post: dict[str, Any]) -> int:
        """The card on ``result`` this replacement goes before (``len(result)``: the end)."""
        before_id = post.get(SLOT_BEFORE_KEY)
        if before_id is not None and before_id in on_board:
            return on_board[before_id]
        index = post.get(SLOT_INDEX_KEY)
        return min(max(index, 0), len(result)) if isinstance(index, int) else len(result)

    slotted: dict[int, list[tuple[int, dict[str, Any]]]] = {}
    rest: list[dict[str, Any]] = []
    for post in order_pending_posts(fresh):
        if SLOT_INDEX_KEY in post:
            rank = post.get(SLOT_RANK_KEY)
            slotted.setdefault(point(post), []).append(
                (rank if isinstance(rank, int) else 0, {k: v for k, v in post.items() if k not in SLOT_KEYS}))
        else:
            rest.append(post)
    placed: list[Any] = []
    for n in range(len(result) + 1):
        placed.extend(post for _rank, post in sorted(slotted.get(n, []), key=lambda pair: pair[0]))
        if n < len(result):
            placed.append(result[n])
    return placed + rest
