"""Archive reads over every account when none is named and there is no default.

``search_posts``, ``search_replies``, ``search_replies_by_parent``,
``list_posts``, ``list_replies``, ``list_received_replies``,
``get_replies_to_answer`` and ``get_performance_summary`` (the
comments and the numbers of every account at once; ``get_archive_summary`` too, its
answer already one entry per account): a model reading for context
while it writes ("three posts on X, Bluesky and LinkedIn", "posts about tea in
the same voice") got ``account_choice_required`` mid-ask. With 2+ accounts on
an archive network, none named and no default, these reads cover every one
(``accounts.merged_read_connections``); the named account and the default still
win, and every write and the other reads still refuse.

One answer shape for all of them, built here (the performance summary has one
``accounts`` entry per account in place of rows, ``performance_ops``):

* each row names its account — ``connection_id``, ``platform``, ``handle``;
* ``accounts`` — the accounts read (``default_account.account_ref``), each
  with its ``freshness`` FACTS when its data is over an hour old; no
  per-account hint (three of them said one thing three times);
* ``accounts_note`` — what was read, the accounts with no archive (named as
  not read) and an account whose read failed (the others still answer);
* ``freshness_note`` — the accounts over an hour old, said once; for the
  user's own replies, which no read refreshes, how far each account's saved
  ones go (their ``newest_saved_reply_at``, fresh or stale).

A merged read never auto-refreshes: one call cannot wait on a walk per account.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from app.mcp.archive_freshness import NEWEST_SAVED_REPLY, saved_replies_words
from app.mcp.common import ARCHIVE_PLATFORMS
from app.edition_text import sold

#: What an ``accounts`` entry drops from its freshness block: the hint (and its
#: REST id), which the one ``freshness_note`` says instead. Every fact stays —
#: an allow-list of facts dropped ``metrics_refreshed_at``.
_HINT_KEYS = ("hint", "hint_id")


def resolve(caller, conn_uuid, platforms=ARCHIVE_PLATFORMS) -> tuple[list, list]:
    """``(connections read, accounts with no archive)`` on ``platforms``, in their
    own session. One connection unless the merged case applies; ``skipped`` only
    then (a one-account read names nothing it did not read)."""
    from app.database import SessionLocal
    from app.mcp.accounts import publish_platforms, connections_for, merged_read_connections

    db = SessionLocal()
    try:
        scoped = merged_read_connections(db, caller, conn_uuid, platforms=platforms)
        skipped = []
        if len(scoped) > 1:
            skipped = [
                c for c in connections_for(db, caller, publish_platforms())
                if c.platform not in platforms
            ]
        return scoped, skipped
    finally:
        db.close()


def account_entry(connection, freshness: Optional[dict] = None) -> dict:
    """One ``accounts`` entry: the account and, when its data is over an hour
    old or its own replies were read, those facts (no hint)."""
    from app.mcp.default_account import account_ref

    ref = account_ref(connection)
    if freshness and (freshness.get("stale") or NEWEST_SAVED_REPLY in freshness):
        ref["freshness"] = {k: v for k, v in freshness.items() if k not in _HINT_KEYS}
    return ref


def cursor_account(scoped) -> str:
    """What a page cursor binds: the account, or the account SET of a merged read
    (a cursor issued for other accounts is refused, never walked from the wrong place)."""
    if len(scoped) == 1:
        return str(scoped[0].id)
    return "merged:" + ",".join(sorted(str(c.id) for c in scoped))


def stamp(items: list[dict], ref: dict) -> list[dict]:
    """Each row names its account."""
    for item in items:
        item.update(connection_id=ref["connection_id"], platform=ref["platform"], handle=ref["handle"])
    return items


def finish(body: dict, accounts: list[dict], skipped: list, failed: list[str], *, ranked: str) -> dict:
    """``accounts``, ``accounts_note`` and, when any account's data is over
    an hour old or own replies were read, ``freshness_note`` — onto ``body``."""
    from app.mcp.default_account import label

    body["accounts"] = accounts
    words = [f"No account named and no default: read every account with an archive ({len(accounts)}), "
             f"{ranked}; each row names its account."]
    if skipped:
        words.append(f"Not read, no archive kept: {', '.join(label(c) for c in skipped)}.")
    if failed:
        words.append(f"Read failed for {', '.join(failed)}: retry with its connection_id.")
    body["accounts_note"] = " ".join(words)
    saved = [
        (a["label"], datetime.fromisoformat(at) if (at := a["freshness"][NEWEST_SAVED_REPLY]) else None)
        for a in accounts if NEWEST_SAVED_REPLY in (a.get("freshness") or {})
    ]
    if saved:
        body["freshness_note"] = saved_replies_words(saved)
        return body
    stale = [a["label"] for a in accounts if (a.get("freshness") or {}).get("stale")]
    if stale:
        body["freshness_note"] = (
            f"Over an hour old and not refreshed by this read: {', '.join(stale)}. "
            f"Name one account by connection_id to read it refreshed{sold(' (1 credit)')}."
        )
    return body
