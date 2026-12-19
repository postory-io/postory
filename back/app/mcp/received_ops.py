"""``list_received_replies``' operations: the Data listing, for an agent.

READS Postory's store and never calls X, Threads or Bluesky. The replies
themselves arrive with the account's refresh — most often the one the tool runs
before calling this when the data is over an hour old (``auto_refresh``, 1
credit stated in ``freshness``); this module spends nothing.

``tools_received.py`` is the schema and the words; this module is sessions,
filters and payload shape. The answering half — voice examples, the per-post
block — is ``reply_prep_ops.py``, which reuses this module's cursor codec and
item shape so the two tools page and render identically.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.mcp.archive_freshness import freshness_block
from app.mcp import content_selection, merged_archive, post_refs
from app.mcp.common import bad_cursor, cap_text, decode_cursor, encode_cursor, page_envelope
from app.mcp.scopes import SCOPE_IMPORT
# THE keyset codec and the parent-text contract every listing tool shares —
# `tools_search` imports from here too, so there is no cycle.
from app.mcp.tools_content import PARENT_TEXT_CAP, _decode_position
from app.mcp.tools_post_media import add_media_note, media_followup

STREAM = "received_replies"
LIST_CAP = 50
LIST_DEFAULT = 20


# --------------------------------------------------------------------------- #
# Cursor — bound to the filters it was issued for
# --------------------------------------------------------------------------- #
def _filters_key(params: dict) -> str:
    return "".join(
        "1" if params.get(k) else "0"
        for k in ("unanswered_only", "include_low_quality", "under_my_posts_only")
    ) + (params.get("post_id") or "") + (str(params.get("run_id") or ""))


def decode_position(cursor: Optional[str], params: dict) -> tuple[Optional[datetime], Optional[str]]:
    """``(before_posted_at, before_id)``, refused when the filters moved.

    The position itself is ``tools_content._decode_position`` — one codec for
    every keyset listing. ``f`` is this tool's own addition: its filters change
    the row set, so a cursor cut under other filters is not ours to honour.
    """
    payload = decode_cursor(cursor)
    if not payload:
        return None, None
    if payload.get("v") == 2:
        if payload.get("h") != params.get("_cursor_hash"):
            raise bad_cursor()
        return _decode_position(payload)
    if params.get("selection", "list") != "list" or any(params.get(k) for k in ("q", "author", "reply_id")):
        raise bad_cursor()
    if payload.get("f") != _filters_key(params):
        raise bad_cursor()
    return _decode_position(payload)


def _next_cursor(items: list[dict], params: dict) -> Optional[str]:
    """``tools_content._next_cursor``'s ``recent`` payload plus the filters key.

    Not that function itself: it reads ``timestamp``, which an agent item drops
    (``posted_at`` carries the same value), and its scope key is a parent id.
    """
    if not items:
        return None
    last = items[-1]
    position = {"p": last["posted_at"], "i": last["id"]}
    if params.get("_cursor_hash"):
        return content_selection.next_cursor(params, position)
    return encode_cursor({**position, "f": _filters_key(params)})


# --------------------------------------------------------------------------- #
# list_received_replies
# --------------------------------------------------------------------------- #
def _cap(text: Optional[str], full: bool) -> tuple[Optional[str], bool]:
    """The tweet being answered within ``PARENT_TEXT_CAP``, flagged when cut.

    Returns ``(text, truncated)``. The cut is ``common.cap_text``'s — on a
    sentence or word, marked ``…``; ``full_context`` keeps it whole.
    """
    if full or not isinstance(text, str) or len(text) <= PARENT_TEXT_CAP:
        return text, False
    return cap_text(text, PARENT_TEXT_CAP), True


def _agent_item(row, answer: Optional[dict], *, full_context: bool) -> dict:
    """The Data page item, trimmed for an agent and given its thread.

    What goes, and why (measured 2026-09-17 — 16-26 % of an item):
    ``conversation_id`` is always ``root.id`` below; ``lang`` and the author's
    numeric id are read by nothing an agent does; ``in_reply_to.permalink`` is
    ``x.com/i/web/status/<in_reply_to.id>``. ``media_type`` and ``unavailable``
    are dropped only at their default (``"TEXT"`` / false) — ``unavailable`` CAN
    be true on the ``reply_ids`` path, and then it stays. The same rule now
    covers ``answered`` / ``low_quality`` (false) and ``my_answer`` (null):
    absent is the default, and the tool docstrings say so. A true one always
    stays, so "this was answered" is never inferred from silence.
    """
    from app.services.x_data.content import decoded_text
    from app.services.x_data.received_read import platform_of, serialize_received

    item = serialize_received(row, answer)
    _platform_gaps(item, platform_of(row))
    item.pop("timestamp", None)
    item.pop("lang", None)
    item["author"].pop("avatar_url", None)
    item["author"].pop("id", None)
    if not item.get("media_urls"):
        item.pop("media_urls", None)
    media_followup(item, row.social_connection_id)
    item["in_reply_to"].pop("permalink", None)
    if item.get("media_type") == "TEXT":
        item.pop("media_type", None)
    if not item.get("unavailable"):
        item.pop("unavailable", None)
    if not item.get("answered"):
        # No answer means no `my_answer` either — never a null beside it.
        item.pop("answered", None)
        item.pop("my_answer", None)
    if item.get("my_answer") is None:
        item.pop("my_answer", None)
    if not item.get("low_quality"):
        item.pop("low_quality", None)
    # `root.id` below is the same value; one of the two is enough.
    item.pop("conversation_id", None)
    item["in_reply_to"]["text"], truncated = _cap(item["in_reply_to"]["text"], full_context)
    if truncated:
        item["in_reply_to"]["text_truncated"] = True
    root = {"id": row.conversation_id, "is_mine": bool(row.root_is_mine)}
    # The common case: the reply sits directly under the user's OWN post, so
    # the root is the user's AND it IS `in_reply_to` — repeating it says
    # nothing. Both halves are required, so the rule an agent reads is "absent
    # `root` = the reply is directly under the user's own post", not "absent
    # `root` = `in_reply_to` is the root" (which the tool docstrings said until
    # 2026-09-20, leaving `is_mine` out and making whose-thread-is-this a
    # guess). Someone else's thread, or a deeper reply of the user's own,
    # keeps the block.
    if not (root["is_mine"] and root["id"] == item["in_reply_to"]["id"]):
        item["root"] = root
    if full_context:
        # `context` is stored as the provider sent it; decode like every other text.
        item["thread"] = [
            {**entry, "text": decoded_text(entry["text"])}
            if isinstance(entry, dict) and "text" in entry else entry
            for entry in (row.context or [])
        ]
    return item


def _platform_gaps(item: dict, platform: str) -> None:
    """Drop what a Threads or Bluesky reply cannot carry, rather than a zero.

    Threads gives no counts for other people's replies (Meta's insights are the
    user's own media only) and no follower count or verified tier; Bluesky has
    no views and neither. The tool docstrings say absent means not available.

    ``my_answer`` is the user's own reply, shaped as ``list_posts`` shapes an
    archive row (``platform_metrics.shape_item``): on Bluesky no ``views``; on
    Threads no counts before Meta's insights start.
    """
    if platform == "x":
        return
    from app.services.x_data.platform_metrics import metrics_known

    item["author"].pop("followers", None)
    item["author"].pop("verified", None)
    if platform == "threads":
        item.pop("metrics", None)
    else:
        item["metrics"].pop("views", None)
    answer = item.get("my_answer")
    if isinstance(answer, dict) and isinstance(answer.get("metrics"), dict):
        posted = answer.get("posted_at")
        if platform == "bluesky":
            answer["metrics"].pop("views", None)
        elif not metrics_known(platform, datetime.fromisoformat(posted) if posted else None):
            answer.pop("metrics", None)


#: ``received_read.count_received``'s filters — the listing's, minus the page.
_COUNT_KEYS = (
    "unanswered_only", "since", "until", "post_id", "run_id", "include_low_quality",
    "under_my_posts_only", "q", "author", "reply_id",
)


def count_for(db, connection_id, params: dict) -> int:
    """``total`` for a listing page: every row its filters match, on every page.

    Always sent, unlike ``page_envelope``'s opt-in ``total``: this COUNT is one
    account's received replies (indexed by connection), not a whole archive,
    and "43 unanswered, showing 5" is what the agent has to be able to say.
    """
    from app.services.x_data import received_read

    return received_read.count_received(
        db, connection_id, **{k: params.get(k) for k in _COUNT_KEYS if k in params}
    )


def resolve(caller, conn_uuid, post_id: Optional[str]) -> tuple[list, list]:
    """``(account ids read, accounts not read)`` for a read of received replies.

    Every account when none is named and there is no default (
    the comments of all accounts at once; ``merged_archive``). A ``post_id``
    belongs to ONE account: the one that holds it, so that read refreshes and
    answers as a one-account read; held by none, the choice is asked."""
    from app.database import SessionLocal
    from app.mcp.accounts import RECEIVED_PLATFORMS, account_choice

    scoped, skipped = merged_archive.resolve(caller, conn_uuid, RECEIVED_PLATFORMS)
    if len(scoped) > 1 and post_id:
        db = SessionLocal()
        try:
            holders = [c for c in scoped if post_refs.holds_post(db, c, post_id)]
        finally:
            db.close()
        if not holders:
            raise account_choice(scoped, has_default=False)
        scoped, skipped = holders[:1], []
    return [c.id for c in scoped], skipped


def scoped_connections(db, ids: list) -> list:
    """The accounts ``resolve`` authorised, in this session."""
    from app.mcp.errors import McpFailure
    from app.models.social_connection import SocialConnection

    found = [c for c in (db.get(SocialConnection, i) for i in ids) if c is not None]
    if not found:  # disconnected between the two sessions
        raise McpFailure("That account is no longer connected.", code="not_found")
    return found


def page_hits(db, scoped: list, filters: dict) -> tuple[list[tuple], bool]:
    """``([(connection, row, answer)], has_more)``: one page over the accounts,
    newest first. Each account is read from the same keyset position with the
    same limit, so the newest ``limit`` of them all are the merged page and the
    last one's position walks every account on."""
    from app.services.x_data import received_read

    hits, more = [], False
    for connection in scoped:
        rows, answers, has_more = received_read.list_received(db, connection.id, **filters)
        more = more or has_more
        hits.extend((connection, row, answers.get(row.platform_post_id)) for row in rows)
    if len(scoped) > 1:
        hits.sort(key=lambda hit: (hit[1].posted_at, hit[1].platform_post_id), reverse=True)
    limit = filters["limit"]
    return hits[:limit], more or len(hits) > limit


def page_items(hits: list[tuple], *, merged: bool, full_context: bool) -> list[dict]:
    """The hits as an agent reads them; merged, each names its account."""
    from app.mcp.default_account import account_ref

    items = []
    for connection, row, answer in hits:
        item = _agent_item(row, answer, full_context=full_context)
        if merged:
            merged_archive.stamp([item], account_ref(connection))
        items.append(item)
    return items


def account_entries(db, caller, scoped: list, params: Optional[dict]) -> list[dict]:
    """``accounts`` of a merged read: each with its freshness when stale and
    ``total``, its replies the filters match (``params`` None: rows picked by id,
    no total)."""
    has_import = SCOPE_IMPORT in caller.scopes
    return [
        {**merged_archive.account_entry(c, freshness_block(db, c, (STREAM,), has_import_scope=has_import)),
         **({"total": count_for(db, c.id, params)} if params is not None else {})}
        for c in scoped
    ]


MERGED_ORDER = "newest first, one page and cursor"


def run_list(caller, ids: list, skipped: list, params: dict, cursor: Optional[str], full_context: bool) -> dict:
    """One page over the accounts ``resolve`` gave."""
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        scoped = scoped_connections(db, ids)
        merged = len(scoped) > 1
        if not merged:
            post_refs.require_known_post(db, scoped[0], params.get("post_id"))
        params, _ = content_selection.bind(
            params, cursor, merged_archive.cursor_account(scoped), STREAM,
            strict=any(params.get(k) for k in ("q", "author", "reply_id")),
        )
        before_posted_at, before_id = decode_position(cursor, params)
        hits, has_more = page_hits(db, scoped, {
            **content_selection.query_params(params), "before_posted_at": before_posted_at, "before_id": before_id,
        })
        items = page_items(hits, merged=merged, full_context=full_context)

        def count(over: dict) -> int:
            return sum(count_for(db, c.id, {**params, **over}) for c in scoped)

        body = page_envelope(
            items, has_more=has_more, next_cursor=_next_cursor(items, params), total=count({}),
        )
        if not params["unanswered_only"]:
            body["unanswered_total"] = count({"unanswered_only": True})
        if merged:
            merged_archive.finish(
                body, account_entries(db, caller, scoped, params), skipped, [], ranked=MERGED_ORDER,
            )
        else:
            body["freshness"] = freshness_block(
                db, scoped[0], (STREAM,), has_import_scope=SCOPE_IMPORT in caller.scopes
            )
        return add_media_note(content_selection.apply(body, params, cursor))
    finally:
        db.close()
