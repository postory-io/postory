"""What the archive keeps, the column values it keeps it as, and the package's
own constants. No DB access, no network.

The old import lib dropped nested replies, self-thread continuations, stub
parents and empty text because the stored vector WAS the parent's text — a row
it could not embed was a row it could not use. The archive is the voice corpus
now, so it keeps all four and records why: a row without a vector is listed and
counted and is simply invisible to similarity search.

Only two things are still dropped: a repost (someone else's words) and an item
with no id (nothing to dedupe on).

This is also where the values MORE THAN ONE module needs live — the stream ->
model map and the platform sets.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.models.x_import import XImportedPost, XImportedReply
from app.plans import X_DATA_PAGE_SIZE
from app.services.networks.registry import platforms_with

#: X page size — how many items one provider REQUEST asks for. A fetch
#: detail only: nothing user-facing or billable is denominated in pages.
#: Declared in `plans` because `plans` may not import a
#: service; re-exported here so the package has one import for its constants.
PAGE_SIZE = X_DATA_PAGE_SIZE
#: The CEILING on one update walk, per stream, in items — the drawer's "new only"
#: click and the hourly sweep alike. It is not a flat hold: `pricing.quote_update`
#: holds the smaller of this and the owner's balance, and the walk's per-stream
#: new-row ceiling is derived back from that hold, so a user with 3 credits gets a
#: shallower walk instead of a refusal. An update walk normally stops
#: far earlier, on the first page that brings nothing new (`known_overlap`).
#:
#: 200 rather than one page's worth: an update saves everything posted since the
#: newest saved item, with no 20-item cap. What bounds it
#: in practice is the balance, not this number.
UPDATE_MAX_ITEMS = 200
#: The Import tab's per-stream ceiling, in items LOOKED AT from the top of the
#: timeline. The number the user types is the whole contract: we walk that far
#: down and save what is not stored yet. Restated as a
#: literal bound in `schemas/x_data.py`, which may not import a service.
IMPORT_MAX_ITEMS = 1000

KEEP = "keep"
SKIP_NO_ID = "no_id"
SKIP_REPOST = "repost"
SKIP_IS_REPLY = "is_reply"

#: The two streams that live in the ARCHIVE (`x_imported_*`) and are embeddable.
CONTENT_STREAMS = ("posts", "replies")
#: The second category: replies OTHER people left on the user's posts,
#: in `x_received_replies`. Not content (not the user's writing, never in
#: `MODELS`, never the voice corpus). Billed per new row like
#: content. LAST in `STREAMS` on purpose: its walk reuses the timeline pages the
#: posts/replies streams already fetched in the same run (`execute._execute`).
RECEIVED_STREAM = "received_replies"
RECEIVED_STREAMS = (RECEIVED_STREAM,)
#: All three, in walk order. The drawer orders its own picker. (The follow
#: graph streams `following`/`followers` left with account health)
STREAMS = CONTENT_STREAMS + RECEIVED_STREAMS
#: Stream -> archive model. THE map: `ingest`, `read` and `voice` all use it, and
#: it stays two entries: `voice.py` reads only these, so a received reply is not something they decline to embed —
#: it is something they cannot see.
MODELS = {"posts": XImportedPost, "replies": XImportedReply}
#: The platforms whose own posts and replies an import archives:
#: the registry's ``archive`` capability.
#: What else each walks is :func:`platform_streams`.
ARCHIVE_PLATFORMS = platforms_with("archive")
#: The platforms whose received-replies walk exists: X (its conversations), Threads
#: (``/conversation``) and Bluesky (``getPostThread``), —
#: ``received_platform``; the registry's ``replies`` capability. Today every
#: archive platform: ``platform_streams`` is then every stream on each.
RECEIVED_PLATFORMS = platforms_with("replies")
#: COMPAT for the MCP layer until INTEGRATIONS T5 rewrites it: the networks
#: whose imports USED to cost 0. It decides no price any more — one refresh is
#: 1 credit on every network since 2026-11-21 (``pricing.hold_for``).
FREE_PLATFORMS = frozenset(ARCHIVE_PLATFORMS) - {"x"}


def archive_network_names(user) -> str:
    """The archive networks open to ``user`` in a sentence ("X, Threads and
    Bluesky"; a preview network only for whom it is open), for a refusal of a
    channel whose data Postory does not read — from the registry, never a list."""
    from app.services.networks.registry import PROVIDERS, network_available

    words = [PROVIDERS[p].network_name for p in ARCHIVE_PLATFORMS if network_available(user, p)]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def is_free_platform(platform: Optional[str]) -> bool:
    return platform in FREE_PLATFORMS


def platform_streams(platform: Optional[str]) -> tuple[str, ...]:
    """The streams an import may walk on ``platform``, in ``STREAMS`` order."""
    out = CONTENT_STREAMS
    if platform in RECEIVED_PLATFORMS:
        out += RECEIVED_STREAMS
    return out


def refresh_streams(platform: Optional[str], connection=None) -> tuple[str, ...]:
    """What a refresh on ``platform`` walks: its posts, and the received replies
    where the network has them — never the user's own replies timeline."""
    if platform == "tiktok" and connection is not None:
        from app.services.networks.tiktok import PROVIDER

        if PROVIDER.capability_state(connection, "archive") == "needs_reconnect":
            return ()
    if platform in RECEIVED_PLATFORMS:
        return ("posts", RECEIVED_STREAM)
    return ("posts",)


def is_received(stream: str) -> bool:
    return stream in RECEIVED_STREAMS


def import_max_items(stream: str) -> int:
    """The Import tab's ceiling for one stream, in items looked at."""
    return IMPORT_MAX_ITEMS


def update_max_items(stream: str) -> int:
    """The `update` walk's flat ceiling for one stream, before the balance."""
    return UPDATE_MAX_ITEMS


def selected_streams(result_json) -> Optional[tuple[str, ...]]:
    """The streams a run was CREATED for, off its ``result_json["streams"]``.

    ``create_run`` stamps the selection there because a "new data" run names no
    item counts, so ``requested_posts``/``requested_replies`` cannot say whether
    the user ticked one box or two. ``finalize_run`` merges rather than replaces
    (``run_state.py``), so the array survives the per-stream outcomes a walk
    writes over the same column.

    Returns None when the row does not say — a row created before this, or one
    whose ``result_json`` is NULL. The reader's job then is to infer, never to
    assume both: this lives here, in the leaf, so ``read`` (the serialiser) and
    ``execute`` (the walker) answer the question the same way.

    Canonicalised through ``STREAMS``, so a stream name no longer walked (the
    follow-graph pair) drops out of an old row; every default that means
    "the free content pair" points at ``CONTENT_STREAMS``.
    """
    if not isinstance(result_json, dict):
        return None
    stored = result_json.get("streams")
    if not isinstance(stored, (list, tuple)):
        return None
    chosen = tuple(s for s in STREAMS if s in stored)
    return chosen or None


def classify_post(post: dict) -> str:
    """Verdict for one original post. Quote posts are kept (own commentary)."""
    if not post.get("id"):
        return SKIP_NO_ID
    if post.get("is_repost"):
        return SKIP_REPOST
    # Defensive: the posts parser already excludes replies and thread
    # parts, so this only fires for a caller passing a mixed list.
    if post.get("is_reply") or post.get("is_thread_reply"):
        return SKIP_IS_REPLY
    return KEEP


def classify_reply(reply: dict) -> str:
    """Verdict for one reply. Everything with an id is kept — see the flags."""
    if not reply.get("id"):
        return SKIP_NO_ID
    return KEEP


def reply_flags(reply: dict, connection_username: Optional[str]) -> tuple[bool, bool]:
    """``(is_nested, is_self_thread)`` for a kept reply.

    *nested* — the parent is itself a reply, so this is a reply-to-a-reply.
    *self_thread* — the parent is the connection's own post, so this is thread
    part 2 rather than "how I answer other people".
    """
    parent = reply.get("parent") or {}
    conversation_id = reply.get("conversation_id")
    is_nested = bool(
        parent.get("in_reply_to_id") is not None
        or (conversation_id and parent.get("id") and conversation_id != parent.get("id"))
    )
    parent_author = str(parent.get("author_username") or "")
    is_self_thread = bool(
        connection_username and parent_author.lower() == str(connection_username).lower()
    )
    return is_nested, is_self_thread


def parse_ts(raw) -> Optional[datetime]:
    """ISO timestamp (as produced by ``_parse_x_timestamp``) -> aware datetime."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _clean(value) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def content_fields(item: dict) -> dict:
    """Column values shared by an archived post and an archived reply.

    One source of truth for the insert AND the rewrite branch, so a field added
    here stays fresh on both. ``text`` is None rather than "" when the item
    carries no words: NULL is what makes "media-only post" queryable.

    ``media_urls`` keeps the thumbnails and ``video_urls`` the playable mp4s —
    the old lib merged them, which is why every FE consumer had to guess.
    """
    return {
        "text": _clean(item.get("text")),
        "posted_at": parse_ts(item.get("timestamp")),
        "likes": int(item.get("likes") or 0),
        "reposts": int(item.get("reposts") or 0),
        "replies": int(item.get("replies") or 0),
        "quotes": int(item.get("quotes") or 0),
        "views": int(item.get("views") or 0),
        "media_type": item.get("media_type") or "TEXT",
        "media_urls": list(item.get("media_urls") or []) or None,
        "video_urls": list(item.get("video_urls") or []) or None,
        "is_quote_post": bool(item.get("is_quote_post")),
        "permalink": item.get("permalink"),
    }


def reply_fields(item: dict, connection_username: Optional[str]) -> dict:
    """``content_fields`` plus everything an archived reply adds."""
    parent = item.get("parent") or {}
    is_nested, is_self_thread = reply_flags(item, connection_username)
    return {
        **content_fields(item),
        "parent_post_id": str(parent.get("id") or ""),
        "parent_text": _clean(parent.get("text")),
        "parent_author_username": parent.get("author_username"),
        "parent_author_display_name": parent.get("author_display_name"),
        "parent_author_avatar_url": parent.get("author_avatar_url"),
        "parent_posted_at": parse_ts(parent.get("timestamp")),
        "is_nested": is_nested,
        "is_self_thread": is_self_thread,
    }
