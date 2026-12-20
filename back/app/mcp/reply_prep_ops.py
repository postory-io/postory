"""``get_replies_to_answer``'s operations: the replies to answer AND the voice.

One call has to return both halves, because the agent's whole job is "draft an
answer to each reply" and a second round trip per reply is what made the two-tool
shape (``list_received_replies`` + the removed ``get_reply_voice_examples``)
expensive to drive. So: pick the rows by one of three selectors and attach the
voice examples — the account's latest own replies (no vectors;
was a per-reply similarity search over the parent posts' embeddings).

Its own module rather than more of ``received_ops.py``: that file is the Data
listing (filters, keyset, item shape) and this one is the answering half (the
examples, the per-post block). Both read Postory's store only — nothing here
calls a platform; the replies arrive with the account's refresh
(``auto_refresh``, which the tool runs first).

The body also carries ``writing_profile`` (phase-2 rule 5): the
account's writing profile a draft follows (``voice_profile.usable_voice_text``),
"" when the user's switch is off or the account is under the threshold — the
same text for Postory's chat and the AI apps — and ``writer_instructions``, the
creator's own rules for the account's writing (the global ones and its own; ""
with none), which win over the profile.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from app.mcp.archive_freshness import freshness_block
from app.mcp import content_selection, merged_archive, post_refs
from app.mcp.common import iso, page_envelope
from app.mcp.received_ops import (
    MERGED_ORDER, STREAM, _next_cursor, account_entries, count_for, decode_position, page_hits,
    page_items, scoped_connections,
)
from app.mcp.scopes import SCOPE_IMPORT
from app.mcp.tools_post_media import add_media_note
from app.edition_text import sold

#: Ids one call may name, replies one page may carry, examples per reply.
REPLY_IDS_CAP = 10
LIST_CAP = 10
LIST_DEFAULT = 5
EXAMPLES_CAP = 5
#: Drafts the agent writes per received reply by default.
#: ONE, and more only when the user asks for more — reversing the 2026-09-14
#: "3 per reply", which put three options in front of the user for every reply.
DRAFTS_PER_REPLY = 1
#: Keys dropped from every voice example (≈700 tokens per call, measured
#: 2026-09-17). An example is read for its WORDS: nothing drafts from when it
#: was posted, and its link is ``x.com/i/web/status/<reply_id>`` — derivable
#: from the key beside it, and the tool's docstring says so.
_EXAMPLE_DROP = ("posted_at", "permalink")

_DRAFTING = (
    # Written for DRAFTS_PER_REPLY == 1; the grammar is
    # singular, so a change of the number rewrites this sentence too.
    "Draft one answer per reply in chat, using that reply's examples (the user's "
    "past replies) and writing_profile, when not empty, as the guide to wording; "
    "follow writer_instructions, when not empty, over both — their style (tone, case, "
    "emoji, words to avoid), never a post-only line (a sign-off, closing, CTA, hashtags) "
    "unless it says it is for replies; "
    "more options only if the user asks. "
)
# `create_draft(reply_to=...)` / `preflight_publish` / `publish_draft` was this
# note's route until 2026-09-20; `reply_to` left the draft tools that day and
# `answer_replies` became the only one that sends a reply. The note rides in the
# response body, so an agent reads it on every call — it named a parameter that
# no longer exists (found by P8b, beside the same defect in `tools_reply`'s
# docstring).
_PREVIEW = (
    "call answer_replies with items of {reply_to, text}, reply_to set to that "
    "item's id (do not start it with @author), and no token: it sends nothing "
    "and returns the price. "
)
_FALLBACK = (
    "If a reply is refused, give them "
    "the item's reply_url to post it themselves. An item with NO reply_url "
    "is one Postory cannot link to: the user answers that one in their "
    "notifications."
)
# The old "then answer_replies again after the user approves" read as
# if the user's yes to the drafts were the yes to send; a real batch went out
# with the 24-credit price seen only by the model.
NOTE = (
    _DRAFTING
    + "The user picks or edits the answers; that is not yet consent to send. Then: "
    + _PREVIEW
    + "Show the user the exact answers, cost.credits_total "
    "and the pacing; only a yes given after that preview "
    "lets you call answer_replies again with the confirmation_token. "
    + _FALLBACK
)
#: A ``pst_`` key's note: the key is the consent, so a
#: pipeline is never told to wait for a yes nobody will give.
KEY_NOTE = (
    _DRAFTING
    + "To send them, "
    + _PREVIEW
    + "Then call answer_replies again with its confirmation_token: this API key "
    "needs no approval and no yes. Asked to send, do not stop to show drafts first; "
    "asked only for drafts, show them and send nothing. "
    + _FALLBACK
)
#: A page over several accounts: whose rules an answer follows, and that a batch
#: is one account's (``answer_replies`` / ``POST /replies`` take one ``connection_id``).
MERGED_ANSWERS = (
    "Each account's writing_profile and writer_instructions are in its accounts entry: "
    "draft an answer by its item's account. Answers are sent one account per call: "
    "one batch per connection_id, naming that connection_id."
)
#: How the agent lays the drafts out in chat: a wall of
#: drafts left the user unable to tell which answers which reply. It rides in
#: the response body, not the docstring — the tool description is at its 2,048
#: budget (``test_tool_manifest``) and the server instructions at their 900.
#: Plain text, no backticks, for the reason ``_REPLY_URL`` gives. Numbers are
#: generic on purpose: the keyset cursor gives no offset to render them from.
#:
#: The whose-thread line is rendered from ``root``, not from
#: ``in_reply_to.kind``: ``kind`` says the user's tweet being answered is a post
#: or a reply, which is NOT whether the thread is the user's own — and reading
#: whose it is off ``kind`` is what made a Claude session quietly drop four of
#: nine replies as "other people's threads". Someone
#: else's thread is named without a handle because the item has none: ``root``
#: is ``{id, is_mine}``, and the thread's author reaches an item only inside
#: ``thread``, which this tool never requests (``full_context=False``).
_LAYOUT = (
    'Layout. First line: total and which are shown, e.g. "43 unanswered, newest 5 '
    'below". Then one block per item, in item order, numbered 1..N, continuing '
    "across pages. Block: N. @username (display name), short date; their reply "
    "quoted verbatim as a > blockquote, never paraphrased; then one line read "
    "from root, never from in_reply_to.kind (kind says post or reply, not whose "
    "thread): no root, or root.is_mine true, means your own thread - write "
    '\'under your post: "<short quote of in_reply_to.text>"\'; root.is_mine false '
    "means somebody else's - write 'in someone else's thread, under your reply: "
    '"<short quote of in_reply_to.text>"\'. Then the item\'s permalink. Then '
    "one draft, not starting with an @handle; only when the user asks for more "
    "options, give them as N.1, N.2, N.3. "
    'A bare reaction (emoji, "nice") still gets a draft, a one-liner. '
)
_ASK_TO_PICK = (
    'Close by asking which answers to keep or edit (e.g. "Pick or edit the answers; '
    "I'll then show the exact price before anything is sent.\"), never as a "
    'yes to send. '
)
_PAGING = (
    'When has_more: say how many remain and "say next for the '
    'next N" (N = page size), then call again with next_cursor as cursor.\n'
    "Example block:\n"
    "1. @alex (Alex), Sep 18\n"
    "> how do you find time to post daily?\n"
    'under your post: "Posting daily for 90 days..."\n'
    "https://x.com/alex/status/123\n"
    "Draft: ..."
)
REPLY_FORMAT = _LAYOUT + _ASK_TO_PICK + _PAGING
#: A key's layout ends in no question: nothing is waited for (``KEY_NOTE``).
KEY_FORMAT = _LAYOUT + _PAGING
#: The fallback when Postory cannot send the reply itself — a target that is
#: gone, already answered or past the daily cap. X's intent composer, addressed
#: to the reply being answered, because the alternative is the user finding the
#: reply in their own notifications.
#:
#: Plain text, not a backticked name: this travels in a response body an agent
#: quotes, and a backtick there reads as a tool reference.
_REPLY_URL = "https://x.com/intent/post?in_reply_to={reply_id}"


def reply_url_for(reply_id, platform: str = "x", permalink: Optional[str] = None) -> Optional[str]:
    """The intent link for one received reply, or None when we cannot build one.

    Threads and Bluesky have no intent composer addressed to a reply: their
    ``reply_url`` is the reply's own page, where the user answers it.

    An X status id is a snowflake — digits and nothing else. Every other id we
    hold is ours, not X's (``upe:<uuid>`` from the legacy copy, a fixture's
    name), and a link built on one sends the user to a composer X will not
    address. So the key is omitted rather than wrong: absence is the default
    every other key in these envelopes follows.
    """
    if platform != "x":
        return permalink or None
    text = str(reply_id or "")
    return _REPLY_URL.format(reply_id=text) if text.isdigit() else None


#: A post the refresh may not reach: it fetches the comments under the last
#: week's posts only (``received_anchors.DEFAULT_WINDOW_DAYS``).
FETCH_HINT = (
    "A refresh (start_import" + sold(", 1 credit") + ") fetches the replies under the posts of "
    "the last {days} days; replies under an older post are not fetched."
)
#: A grant without ``postory:import``: nothing fetches this post's replies.
FETCH_HINT_NO_SCOPE = "This read cannot fetch the replies under this post."


# --------------------------------------------------------------------------- #
# The examples — one reply's voice, from the user's own past replies
# --------------------------------------------------------------------------- #
def voice_examples_for(
    db, connection_id, targets: list[dict], *, per_reply: int
) -> dict[str, list[dict]]:
    """``{reply id: examples}`` — the account's latest own replies, per target.

    One definition of "this user's voice for this reply" for every selector:
    the user's newest replies to other people (``received_read
    .newest_own_replies``, read once per call), less each target's
    ``exclude`` — the user's OWN answer to that reply and the user's tweet it
    replies to (already in the item as ``in_reply_to``).

    ``per_reply`` of 0 is a caller that asked for no examples (``tools_received
    ._examples_per_reply``): every target gets an empty list and nothing is read.
    """
    if per_reply <= 0:
        return {target["id"]: [] for target in targets}

    from app.services.x_data import received_read

    newest = received_read.newest_own_replies(db, connection_id, limit=EXAMPLES_CAP * 2)
    out: dict[str, list[dict]] = {}
    for target in targets:
        exclude = {e for e in (target.get("exclude") or ()) if e}
        examples = [e for e in newest if e["reply_id"] not in exclude][:per_reply]
        # A new dict per example: the list is shared across targets, so
        # popping in place would strip it once and for everyone.
        out[target["id"]] = [
            {k: v for k, v in e.items() if k not in _EXAMPLE_DROP} for e in examples
        ]
    return out


# --------------------------------------------------------------------------- #
# Step 1 — the rows
# --------------------------------------------------------------------------- #
def _target(row, item: dict) -> dict:
    """One row as the answer step needs it."""
    from app.services.x_data import received_read

    answer = item.get("my_answer") or {}
    platform = received_read.platform_of(row)
    parent = item.get("in_reply_to") or {}
    return {
        "pk": row.id,
        "id": row.platform_post_id,
        # A reply's own answer is not an example of how to answer it, and the
        # user's reply it answers (a nested reply) is already `in_reply_to`:
        # an example slot spent repeating it teaches the voice nothing new.
        "exclude": tuple(i for i in (answer.get("id"), parent.get("id")) if i),
        "item": item,
        "platform": platform,
        "permalink": item.get("permalink"),
    }


def load_targets(caller, ids: list, skipped: list, params: dict, cursor: Optional[str]) -> dict:
    """The rows this call will answer for, by whichever selector was given,
    over the accounts ``received_ops.resolve`` gave (several: the merged read).

    ``reply_ids`` names them (every one found is returned — the caller asked for
    exactly these, so the page limit does not cut them); ``post_id`` and the
    bare newest case are the same keyset listing ``list_received_replies`` walks,
    with the same cursor codec.
    """
    from app.database import SessionLocal
    from app.services.x_data import received_read

    reply_ids = params.get("reply_ids") or []
    has_import = SCOPE_IMPORT in caller.scopes
    db = SessionLocal()
    try:
        scoped = scoped_connections(db, ids)
        merged = len(scoped) > 1
        if not merged:
            post_refs.require_known_post(db, scoped[0], params.get("post_id"))
        params, _ = content_selection.bind(params, cursor, merged_archive.cursor_account(scoped), STREAM)
        if cursor and reply_ids:
            decode_position(cursor, params)
        body: dict = {}
        next_cursor, has_more = None, False
        if reply_ids:
            by_id: dict = {}
            for connection in scoped:
                rows = received_read.rows_by_ids(db, connection.id, reply_ids)
                answers = received_read.answers_for(db, connection.id, rows)
                for row in rows:
                    by_id.setdefault(row.platform_post_id, (connection, row, answers.get(row.platform_post_id)))
            hits = [by_id[i] for i in reply_ids if i in by_id]
            missing = [i for i in reply_ids if i not in by_id]
            if missing:
                body["not_found"] = missing
        else:
            hits, has_more = page_hits(db, scoped, _list_filters(params, cursor))
            # Same filters, same number on every page; the reply_ids path names
            # its rows, so it has no total to give.
            body["total"] = sum(count_for(db, c.id, params) for c in scoped)
        items = page_items(hits, merged=merged, full_context=False)
        targets = [{**_target(row, item), "connection_id": c.id} for (c, row, _a), item in zip(hits, items)]
        if not reply_ids:
            next_cursor = _next_cursor(items, params)
        body.update({
            "connection_ids": [c.id for c in scoped],
            "targets": targets,
            "has_more": has_more,
            "next_cursor": next_cursor,
        })
        if merged:
            body["accounts"] = account_entries(db, caller, scoped, None if reply_ids else params)
            body["skipped"] = skipped
            return body
        body["freshness"] = freshness_block(db, scoped[0], (STREAM,), has_import_scope=has_import)
        if params.get("post_id"):
            body["post"] = post_block(
                db, scoped[0].id, params["post_id"], scoped[0].platform, has_import_scope=has_import,
            )
        return body
    finally:
        db.close()


def _list_filters(params: dict, cursor: Optional[str]) -> dict:
    """``received_read.list_received``'s kwargs, cursor position included."""
    filters = {
        "unanswered_only": params["unanswered_only"],
        "since": params["since"],
        "until": params["until"],
        "post_id": params["post_id"],
        "include_low_quality": params["include_low_quality"],
        "under_my_posts_only": params["under_my_posts_only"],
        "limit": params["limit"],
    }
    before_posted_at, before_id = decode_position(cursor, params)
    return {**filters, "before_posted_at": before_posted_at, "before_id": before_id}


# --------------------------------------------------------------------------- #
# The `post` block — is this post's thread fully fetched?
# --------------------------------------------------------------------------- #
def post_block(
    db, connection_id, post_id: str, platform: str = "x", *, has_import_scope: bool = True,
) -> dict:
    """What Postory knows about one post's replies, and whether X has more.

    Read off the ``XReplyAnchor`` row the walk maintains: ``observed_replies``
    is X's own direct-reply count (the user's self-thread parts subtracted) and
    ``stored_replies`` is what the archive holds. With no anchor row at all
    nothing has ever walked this post, so ``last_fetched_at`` is null and
    ``may_have_more`` is true — the agent should offer the fetch. A last walk
    that FAILED fetched nothing: ``may_have_more`` is true whatever the counts
    say, and ``last_fetched_at`` is the last walk that landed (null if none,
    ``received_anchors.mark_walked``). ``fetch_hint`` states what a refresh
    reaches (the last week's posts); without the import permission no refresh
    can run, so it says that instead.
    """
    from app.models.x_received_reply import XReplyAnchor
    from app.services.x_data import received_anchors

    anchor = (
        db.query(XReplyAnchor)
        .filter(
            XReplyAnchor.social_connection_id == connection_id,
            XReplyAnchor.tweet_id == post_id,
        )
        .one_or_none()
    )
    stored = received_anchors.stored_children(db, connection_id, [post_id]).get(post_id, 0)
    observed = anchor.observed_reply_count if anchor is not None else None
    walked = anchor.walked_reply_count if anchor is not None else 0
    # NULL observed = forced: a search hit showed a reply the store lacks.
    may_have_more = (
        anchor is None or observed is None or walked < observed
        or anchor.last_walk_status == received_anchors.FAILED
    )
    block = {
        "id": post_id,
        "observed_replies": observed,
        "stored_replies": stored,
        "last_fetched_at": iso(anchor.last_walked_at) if anchor is not None else None,
        "may_have_more": may_have_more,
    }
    # Only when there is more to fetch: a hint beside may_have_more=false told
    # the model to refresh a thread already walked to its end.
    if may_have_more:
        block["fetch_hint"] = _fetch_hint(has_import_scope)
        if has_import_scope:
            # `/api/v1` names the refresh route instead (`v1_rest_text`).
            block["hint_id"] = "reply_fetch_hint"
    return block


def _fetch_hint(has_import_scope: bool = True) -> str:
    from app.mcp.archive_freshness import WITHOUT_SCOPE
    from app.services.x_data.received_anchors import DEFAULT_WINDOW_DAYS

    if not has_import_scope:
        return f"{FETCH_HINT_NO_SCOPE} {WITHOUT_SCOPE}"
    return FETCH_HINT.format(days=DEFAULT_WINDOW_DAYS)


# --------------------------------------------------------------------------- #
# Step 2 — the examples, and the answer
# --------------------------------------------------------------------------- #
def writing_profile_for(db, connection_id) -> str:
    """The account's writing profile a reply draft follows, or "" (module docstring)."""
    from app.models.social_connection import SocialConnection
    from app.services.voice_profile import usable_voice_text

    conn = db.get(SocialConnection, connection_id)
    return usable_voice_text(db, conn) if conn is not None else ""


def writer_instructions_for(db, connection_id) -> str:
    """The creator's writer instructions a reply draft follows, or "" (module docstring)."""
    from app.mcp.voice_ops import _writer_instructions
    from app.models.social_connection import SocialConnection
    from app.models.user import User

    conn = db.get(SocialConnection, connection_id)
    return (_writer_instructions(conn, db.get(User, conn.user_id)) or "") if conn is not None else ""


def build_reply_prep(loaded: dict, per_reply: int, *, api_key: bool = False) -> dict:
    """The page with each reply's voice examples, links, the writing profile and
    the drafting note."""
    from app.database import SessionLocal

    ids = loaded["connection_ids"]
    merged = len(ids) > 1
    targets = loaded["targets"]
    db = SessionLocal()
    try:
        examples: dict = {}
        for connection_id in ids:
            examples.update(voice_examples_for(
                db, connection_id, [t for t in targets if t["connection_id"] == connection_id], per_reply=per_reply,
            ))
        items = []
        for target in targets:
            item = {**target["item"], "examples": examples.get(target["id"], [])}
            link = reply_url_for(target["id"], target["platform"], target["permalink"])
            if link:
                item["reply_url"] = link
            items.append(item)
        body = page_envelope(
            items, has_more=loaded["has_more"], next_cursor=loaded["next_cursor"],
            total=loaded.get("total"),
        )
        body["drafts_per_reply"] = DRAFTS_PER_REPLY
        if merged:
            # Each account writes by its own rules: they sit on its `accounts`
            # entry, for the accounts this page has a reply on.
            here = {str(t["connection_id"]) for t in targets}
            for entry in loaded["accounts"]:
                if entry["connection_id"] in here:
                    connection_id = UUID(entry["connection_id"])
                    entry["writing_profile"] = writing_profile_for(db, connection_id)
                    entry["writer_instructions"] = writer_instructions_for(db, connection_id)
            merged_archive.finish(body, loaded["accounts"], loaded["skipped"], [], ranked=MERGED_ORDER)
            body["accounts_note"] += " " + MERGED_ANSWERS
        else:
            body["writing_profile"] = writing_profile_for(db, ids[0])
            body["writer_instructions"] = writer_instructions_for(db, ids[0])
        body["note"] = KEY_NOTE if api_key else NOTE
        body["hint_id"] = "replies_to_answer"
        body["format"] = KEY_FORMAT if api_key else REPLY_FORMAT
        for key in ("freshness", "post", "not_found"):
            if key in loaded:
                body[key] = loaded[key]
        return add_media_note(body)
    finally:
        db.close()
