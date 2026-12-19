"""Position metadata for restoring one archived Studio post."""


def remember_restore_position(posts: list[dict], post: dict) -> None:
    """Remember the next card as an anchor before removing one active post."""
    index = next(i for i, item in enumerate(posts) if item.get("id") == post.get("id"))
    post["restore_index"] = index
    post["restore_before_id"] = posts[index + 1].get("id") if index + 1 < len(posts) else None


def insert_restored_post(posts: list[dict], post: dict) -> None:
    """Insert before the old neighbor, then fall back to index or legacy append."""
    before_id = post.pop("restore_before_id", None)
    index = post.pop("restore_index", None)
    if before_id is not None:
        for position, active in enumerate(posts):
            if active.get("id") == before_id:
                posts.insert(position, post)
                return
    if isinstance(index, int) and index >= 0:
        posts.insert(min(index, len(posts)), post)
    else:
        posts.append(post)


def insert_restored_posts(posts: list[dict], restored: list[dict]) -> None:
    """Put several archived posts back at once, each before its kept anchor.

    An anchor is the card that followed it, or the replacement that took its slot (a redo of
    named posts: ``regeneration.settle_regeneration``). One anchored on another post restored
    with it goes in once that one is back, so posts archived together keep their own order. A
    post whose anchor is not on the board goes last, in the order given, as every group restore
    did before: appended, "Recreate posts 1 and 3" then "restore" put the old posts 1 and 3 at
    the end.
    """
    waiting = list(restored)
    for post in waiting:
        post.pop("restore_index", None)
    placed = True
    while waiting and placed:
        placed = False
        live = {item.get("id"): n for n, item in enumerate(posts)}
        for post in list(waiting):
            before_id = post.get("restore_before_id")
            if before_id is not None and before_id in live:
                post.pop("restore_before_id", None)
                posts.insert(live[before_id], post)
                waiting.remove(post)
                placed = True
                break
    for post in waiting:
        post.pop("restore_before_id", None)
        posts.append(post)
