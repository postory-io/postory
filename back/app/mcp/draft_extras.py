"""What ``drafts_ops.draft_body`` adds past ``post_to_mcp_dict``'s shape.

Split out of ``drafts_ops.py`` at the 500-line cap (when the first
comment and the part waits joined the draft answer): each function reads the
stored post and writes keys onto the draft dict ``draft_body`` is building, or
refuses before a write. Nothing here opens a session or registers a tool.

* ``enrich_schedules`` — each delivery's platform, account, handle and link;
* ``add_thread_timing`` — the first comment, each part's wait and the media count;
* ``check_first_comment`` — the services' first-comment rule before a batch
  writes; ``first_comment_note`` the answer's line (which networks send it);
* ``add_client_review`` — the latest client review's state;
* ``add_videos`` — its AI videos still being made, or kept in the library because it could not take them.
"""

from __future__ import annotations

from app.mcp import networks
from app.mcp.common import paused_owned, publish_platforms


def enrich_schedules(db, post, draft: dict) -> None:
    """Add ``platform``, ``handle`` and ``permalink`` to ``draft["schedules"]``,
    and ``superseded: true`` on a failure a later delivery replaced.

    ``post_to_mcp_dict`` lists a schedule as ``{id, scheduled_at, status}``, so a
    delivered post's link was unreachable from ``get_draft``. Done here rather
    than in ``services/posts/serialize.py`` because this is the shape's only
    caller; one query for every row, keyed by id.

    ``handle`` and ``permalink`` only for a platform this surface publishes to
    (``common.platform_in_scope``) or a paused one its owner may otherwise use
    (``common.paused_owned``); another platform's row says which platform it is
    and nothing more.
    """
    schedules = draft.get("schedules") or []
    if not schedules:
        return
    from app.models.scheduled_post import ScheduledPost
    from app.models.social_connection import SocialConnection

    rows = (
        db.query(
            ScheduledPost.id,
            ScheduledPost.platform_post_url,
            SocialConnection.platform,
            SocialConnection.platform_username,
            ScheduledPost.social_connection_id,
            ScheduledPost.status,
        )
        .outerjoin(
            SocialConnection,
            SocialConnection.id == ScheduledPost.social_connection_id,
        )
        .filter(ScheduledPost.post_id == post.id)
        .all()
    )
    extra = {str(row[0]): row for row in rows}
    # Deleted from its platform through Postory: no dead link, and the flag
    # says why (``services/posts/published.platform_deleted_ids``).
    from app.services.posts.published import platform_deleted_ids

    gone = {str(i) for i in platform_deleted_ids(db, [row[0] for row in rows if row[1]])}
    # A failure a later delivery to its account replaced (``mcp/superseded``).
    from app.services.delivery_supersede import superseded_ids

    replaced = {str(i) for i in superseded_ids(db, rows)}
    for entry in schedules:
        row = extra.get(entry.get("id"))
        platform = row[2] if row is not None else None
        # A paused network's delivered post is the user's own: its link stays.
        shown = row is not None and (
            platform in publish_platforms() or paused_owned(platform, post.user_id, db)
        )
        entry["platform"] = platform
        entry["connection_id"] = str(row[4]) if row is not None and row[4] else None
        entry["handle"] = row[3] if shown else None
        entry["permalink"] = row[1] if shown and entry.get("id") not in gone else None
        if shown and entry.get("id") in gone:
            entry["deleted_from_platform"] = True
        if entry.get("id") in replaced:
            entry["superseded"] = True


def add_thread_timing(post, draft: dict) -> None:
    """The first comment and each part's wait, as the web stores
    them — absent when unset, like ``labels``: ``delay_seconds`` on a part 2..N
    (after the previous part), ``first_comment`` and its
    ``first_comment_delay_seconds`` (after the last part). Plus ``media_count``,
    every attachment of every part, for a card."""
    delays = {str(seg.id): seg.delay_seconds for seg in post.segments or [] if seg.delay_seconds}
    for part in draft["parts"]:
        if part.get("id") in delays:
            part["delay_seconds"] = delays[part["id"]]
    if post.first_comment:
        draft["first_comment"] = post.first_comment
        if post.first_comment_delay_seconds:
            draft["first_comment_delay_seconds"] = post.first_comment_delay_seconds
    draft["media_count"] = sum(len(p.get("media_ids") or []) for p in draft["parts"])


def own_comments(post) -> dict:
    """The accounts' own first comments a stored draft holds
    (``post_plan.COMMENT_OVERRIDE_KEY``, the web's per-account comment):
    ``{connection_id: text}``, ``""`` meaning none on that account."""
    from app.services.post_plan import COMMENT_OVERRIDE_KEY

    settings = getattr(post, "per_connection_settings", None) or {}
    return {
        str(key): entry[COMMENT_OVERRIDE_KEY]
        for key, entry in settings.items()
        if isinstance(entry, dict) and isinstance(entry.get(COMMENT_OVERRIDE_KEY), str)
    }


def first_comment_reach(targets, comment, own=None) -> tuple[list, list]:
    """Where a first comment goes: ``(sends, skips)``, the targets whose
    network takes one (the registry's ``first_comment``) and those whose
    network takes none, each among the targets that carry a comment —
    ``own[connection_id]`` when the account has its own, else ``comment``."""
    from app.mcp import networks

    own = own or {}

    def text(target) -> str:
        key = str(target.id)
        return ((own[key] if key in own else comment) or "").strip()

    wanted = [t for t in targets if text(t)]
    sends = [t for t in wanted if networks.supports(getattr(t, "platform", None), "first_comment")]
    return sends, [t for t in wanted if t not in sends]


def check_first_comment(targets, comment, own=None) -> tuple[list, list]:
    """The first-comment rule before a write that cannot be half done (a
    ``posts`` batch checks every post before it saves any): the services'
    one rule (``posts.comment.comment_refusal_among``), which
    ``create_post`` / ``update_post`` run again on save and the content gates
    at schedule and publish. A comment goes to the accounts whose network
    takes one; refused (422 ``capability_unsupported``, the copy table's
    words) only when no account of the post takes one, or as an account's own
    comment on a network that takes none. ``first_comment_reach``'s
    ``(sends, skips)``."""
    from types import SimpleNamespace

    from app.services.post_plan import COMMENT_OVERRIDE_KEY
    from app.services.posts.comment import comment_refusal_among

    targets = list(targets)
    post = SimpleNamespace(
        first_comment=comment,
        social_connection_id=targets[0].id if targets else None,
        per_connection_settings={key: {COMMENT_OVERRIDE_KEY: text} for key, text in (own or {}).items()},
    )
    refusal = comment_refusal_among(post, targets)
    if refusal is not None:
        raise refusal
    return first_comment_reach(targets, comment, own)


def first_comment_note(sends, skips) -> str | None:
    """The answer's line when a first comment skips an account: which
    networks send it and which take none (``first_comment_reach``)."""
    if not skips:
        return None
    from app.mcp import networks

    off = list(dict.fromkeys(t.platform for t in skips))
    none = f"{networks.names(off, 'and')} {'takes' if len(off) == 1 else 'take'} no first comment"
    if not sends:
        return f"{none}: it does not go out."
    to = networks.names(dict.fromkeys(t.platform for t in sends), "and")
    return f"First comment goes to {to} only; {none}."


def draft_comment_note(db, post, connection) -> str | None:
    """A draft answer's ``first_comment_note``: where its stored comment goes,
    when an account of the draft takes none."""
    own = own_comments(post)
    if not (post.first_comment or own):
        return None
    from app.mcp import draft_accounts

    if draft_accounts.is_multi(post):
        targets = draft_accounts.current_targets(db, post)
    else:
        targets = [connection] if connection is not None else []
    return first_comment_note(*first_comment_reach(targets, post.first_comment, own))


def thread_note(db, post, connection) -> str | None:
    """A draft answer's ``thread_note``: the networks that take one post, so a thread written
    for the others goes out there as part 1 only, its last parts (often the link) lost. An
    account with its own ``versions`` text has been written for: it is not named."""
    from app.mcp import draft_accounts
    from app.services.post_variants import canonical_post_parts, has_own_version

    if len(canonical_post_parts(post)) < 2:
        return None
    multi = draft_accounts.is_multi(post)
    targets = draft_accounts.current_targets(db, post) if multi else [connection] if connection is not None else []
    settings = post.per_connection_settings or {}
    cut = dict.fromkeys(
        t.platform for t in targets
        if not networks.can_thread(t.platform) and not has_own_version(settings.get(str(t.id)))
    )
    if not cut:
        return None
    names = networks.names(list(cut), "and")
    return (
        f"{names} {'takes' if len(cut) == 1 else 'take'} one post, no thread: only part 1 goes out there. "
        "Write the whole message as one part in that account's `versions`."
    )


def add_client_review(db, post, draft: dict) -> None:
    """``client_review``: ``{status, changed_since, decided_at}`` of the post's
    latest client review (``services/post_review``), without the client's
    comments. Absent when no review was asked, like ``labels``."""
    from app.services.post_review import client_review_for

    review = client_review_for(db, post)
    if review is not None:
        decided = review["decided_at"]
        draft["client_review"] = {**review, "decided_at": decided.isoformat() if decided else None}


def add_videos(db, post, draft: dict) -> None:
    """``draft["videos"]`` (absent: none): the clips asked for this draft that are not on it (``jobs.of_posts``), so
    an app that opens it anew follows them and never pays for the same clip twice."""
    from app.services.videos import jobs

    found = []
    for row in jobs.of_posts(db, post.user_id, post.id):
        if row.status == "succeeded":
            found.append({"generation_id": str(row.id), "status": "in_library", "asset_id": str(row.asset_id),
                          "reason": row.place_reason, "next": "attach_media_from_library"})
        else:
            found.append({"generation_id": str(row.id), "status": "pending", "next": "get_video_generation"})
    if found:
        draft["videos"] = found
