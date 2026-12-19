"""The ``freshness`` block every archive READ tool attaches, fresh or stale.

One place, because every reading tool needs the identical sentence:
``list_posts`` / ``list_replies`` (``tools_content``), ``search_posts`` /
``search_replies`` / ``search_replies_by_parent`` (``tools_search``),
``list_received_replies`` (``received_ops``), ``get_replies_to_answer``
(``reply_prep_ops``), ``get_voice_profile`` (``voice_ops``) and the insights
(``performance_ops``).

**Always present**: an agent answering from old data
says how old it is, so a fresh answer carries a compact block
(``last_refreshed_at``, ``age_minutes`` and a hint to say it).

**One stamp, one hour**. An account is
refreshed as a whole (``x_data.refresh``) and its one stamp is when its last
successful refresh started (``refresh.refreshed_at``); data under an hour old
(``refresh.CACHE_TTL``) is fresh and free.

**The read refreshes, not the agent**. Every caller of
:func:`freshness_block` runs ``auto_refresh.refresh_before_read`` first: where
the app has the import permission, data over an hour old is refreshed before the query, and ``auto_refresh.annotate`` adds what happened
(``refreshed`` with ``credits_charged``, ``refreshing``, or
``refresh_needs_credit``). The hints state facts only (product decisions 3.7).
An app WITHOUT that permission cannot refresh, so :data:`WITHOUT_SCOPE` sends
the user to Postory. A read of the user's OWN replies is never refreshed — a
refresh does not walk them (``classify.refresh_streams``) — so its block, fresh or
stale, says how far the SAVED replies go instead of the account's refresh
(``newest_saved_reply_at``, :func:`saved_replies_words`), whatever the app may
do.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.mcp.common import iso
from app.mcp.scopes import SCOPE_IMPORT, label
from app.services.x_data import metrics_window
from app.services.x_data import refresh as refresh_service
from app.services.x_data.classify import refresh_streams
from app.edition_text import sold

#: What is true of stale data, by what the user gave THIS app. With the import
#: permission the read has already tried its refresh (``auto_refresh``), so a
#: block still stale here is one no refresh ran for: a paging call, writes
#: paused, a voice rebuild holding the account's run, the provider wall.
_ACTION_WITH_SCOPE = (
    "A read refreshes data older than an hour; none ran for this "
    "one, so this is the archive as it was. Tell the user when the data was "
    "last refreshed."
)
#: A read's refresh still walking at its deadline (``auto_refresh.annotate``
#: swaps it in for ``_ACTION_WITH_SCOPE``).
REFRESHING_ACTION = (
    f"A refresh is under way{sold(' and holds 1 credit, charged when its data lands')}; "
    "this answer is the archive before it lands, and get_import_run with "
    "refreshing.run_id shows what landed."
)
#: An app without ``postory:import`` (``reply_prep_ops`` uses it too).
WITHOUT_SCOPE = (
    f"This app was not given '{label(SCOPE_IMPORT)}'; the user can refresh the "
    "channel's data in Postory, on its Channel data tab."
)
_SAY_WHEN = "Tell the user when the data was last refreshed."
#: A read of the user's own replies, which no refresh walks: free, always. The
#: archive holds what Postory sent, what a refresh met under the user's own
#: posts and older imports, so its newest row bounds nothing before it either.
NOT_REFRESHED_ACTION = (
    "A refresh does not fetch the user's own replies, so this read starts none "
    "and costs nothing."
)
#: The key every block of that read carries (None: no reply saved).
NEWEST_SAVED_REPLY = "newest_saved_reply_at"
#: The fresh block's hint. ``{age}`` is ``_age_phrase``'s.
_FRESH_HINT = "Say the data was last refreshed {age} ago."

#: One sentence per stream: an agent quotes it to the user verbatim.
_REFRESHED = {
    "posts": "Posts were last refreshed {age} ago.",
    "received_replies": "Replies to your posts were last refreshed {age} ago.",
}
_NEVER = {
    "posts": "Posts have never been refreshed.",
    "received_replies": "Replies to your posts have never been refreshed.",
}


def _sentence(stream: str, minutes: Optional[int]) -> str:
    if minutes is None:
        return _NEVER[stream]
    return _REFRESHED[stream].format(age=_age_phrase(minutes))


def saved_replies_words(newest: list[tuple[Optional[str], Optional[datetime]]]) -> str:
    """How far the saved own replies go, per ``(account label, newest posted_at)``
    (one unnamed account, or every account of a merged read), and that an empty
    or short answer is no proof there were none."""
    said = ", ".join(
        f"{f'{label} ' if label else ''}"
        f"{_as_utc(at).astimezone(timezone.utc).date().isoformat() + ' UTC' if at else 'none saved'}"
        for label, at in newest
    )
    missing = ("Replies the user wrote outside Postory since then, and some before, may be missing"
               if any(at for _label, at in newest)
               else "Replies the user wrote outside Postory may be missing")
    return (f"Newest saved reply: {said}. {missing}, so an empty or short answer does not mean "
            f"there were none. {NOT_REFRESHED_ACTION}")


def _newest_saved_reply(db: Session, connection) -> Optional[datetime]:
    from app.services.x_data.content import _coverage

    return _coverage(db, connection.id, streams=("replies",))["replies"]["newest_at"]


def age_lead(block: dict) -> str:
    """The age sentences of a ``freshness`` block, rebuilt from its fields.

    For a reader that replaces the block's hint by its ``hint_id`` (REST,
    ``api/v1_rest_text``) and must keep "last refreshed N ago". Read from
    ``stale`` and ``age_minutes`` alone, never from the hint's words; "" when
    the block carries no age, as one of the user's own replies does not
    (:data:`NEWEST_SAVED_REPLY`).
    """
    if NEWEST_SAVED_REPLY in block:
        return ""
    if block.get("stale") is False:
        minutes = block.get("age_minutes")
        if isinstance(minutes, int) and not isinstance(minutes, bool):
            return _FRESH_HINT.format(age=_age_phrase(minutes))
        return ""
    if block.get("stale") is True:
        return " ".join(
            _sentence(stream, block[stream].get("age_minutes"))
            for stream in _REFRESHED
            if isinstance(block.get(stream), dict)
        )
    return ""


def _as_utc(stamp: datetime) -> datetime:
    return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)


def _is_stale(stamp: Optional[datetime], now: datetime) -> bool:
    """Never refreshed, or past the free cache."""
    return not refresh_service.is_fresh(stamp, now)


def _age_minutes(stamp: datetime, now: datetime) -> int:
    """Whole minutes since ``stamp``, floored, never negative (clock skew)."""
    return max(0, int((now - _as_utc(stamp)).total_seconds() // 60))


def _age_hours(stamp: Optional[datetime], now: datetime) -> Optional[int]:
    return None if stamp is None else _age_minutes(stamp, now) // 60


def _age_phrase(minutes: int) -> str:
    """"12 minutes" under two hours, then whole hours ("30 h")."""
    if minutes < 1:
        return "less than a minute"
    if minutes == 1:
        return "1 minute"
    if minutes < 120:
        return f"{minutes} minutes"
    return f"{minutes // 60} h"


def stream_block(db: Session, connection, streams, now: Optional[datetime] = None) -> dict:
    """``{stream: {last_refresh_at, age_hours, stale}, "stale"}`` for ``get_archive_summary``.

    Every stream a refresh walks reports the account's one stamp; one it does
    not (the user's own replies) carries none: the summary's
    ``replies.newest_at`` dates it. Each content stream also carries
    ``metrics_refreshed_at`` (when its latest items' counts were re-read; None
    = never).
    """
    now = now or datetime.now(timezone.utc)
    stamp = refresh_service.refreshed_at(db, connection)
    stale = _is_stale(stamp, now)
    walked = refresh_streams(connection.platform)
    block: dict = {}
    for stream in streams:
        block[stream] = {
            "last_refresh_at": iso(stamp), "age_hours": _age_hours(stamp, now), "stale": stale,
        } if stream in walked else {}
        if stream in metrics_window.CONTENT_STREAMS:
            block[stream]["metrics_refreshed_at"] = iso(
                metrics_window.refreshed_at(db, [connection.id], stream)
            )
    block["stale"] = stale
    return block


def freshness_block(
    db: Session,
    connection,
    streams,
    *,
    has_import_scope: bool,
    now: Optional[datetime] = None,
    coverage: Optional[dict] = None,
) -> dict:
    """The ``freshness`` block for the streams THIS call served — always.

    Fresh (the account's last refresh under an hour old)::

        {"stale": false, "last_refreshed_at": <iso>, "age_minutes": N,
         "hint": "Say the data was last refreshed N minutes ago."}

    Stale: ``{"stale": true, <stream>: {last_refresh_at, age_hours,
    age_minutes}, "hint"}``, and the hint states what is true of them.

    The user's own replies (no refresh walks them): either shape plus
    ``newest_saved_reply_at`` and the hint of :func:`saved_replies_words`.

    ``auto_refresh.annotate`` then adds what the read's own refresh did.
    ``has_import_scope`` is ``SCOPE_IMPORT in caller.scopes`` — required, not
    defaulted, because the wrong branch sends the user somewhere they cannot
    act. ``coverage`` is accepted for the callers' shape and unused.
    """
    del coverage
    wanted = tuple(streams)
    stamp = refresh_service.refreshed_at(db, connection)
    now = now or datetime.now(timezone.utc)
    counts = _counts_stamp(db, connection, wanted)
    walked = refresh_streams(connection.platform)
    own_replies = "replies" in wanted and not any(s in walked for s in wanted)
    saved: dict = {}
    if own_replies:
        newest = _newest_saved_reply(db, connection)
        saved = {NEWEST_SAVED_REPLY: iso(newest)}
        saved_hint = saved_replies_words([(None, newest)])
    if not _is_stale(stamp, now):
        minutes = _age_minutes(stamp, now)
        return {
            "stale": False,
            "last_refreshed_at": iso(_as_utc(stamp)),
            "age_minutes": minutes,
            **counts,
            **saved,
            "hint": saved_hint if own_replies else _FRESH_HINT.format(age=_age_phrase(minutes)),
        }
    block: dict = {"stale": True, **counts, **saved}
    sentences = []
    minutes = _age_minutes(stamp, now) if stamp is not None else None
    for stream in wanted:
        block[stream] = {
            "last_refresh_at": iso(stamp),
            "age_hours": _age_hours(stamp, now),
            "age_minutes": minutes,
        }
        if stream in _REFRESHED:
            sentences.append(_sentence(stream, minutes))
    if own_replies:
        sentences, action = [], saved_hint
    elif has_import_scope:
        action = _ACTION_WITH_SCOPE
    else:
        action = f"{WITHOUT_SCOPE} {_SAY_WHEN}"
    block["hint"] = " ".join(sentences + [action])
    return block


def _counts_stamp(db, connection, wanted) -> dict:
    """``{"metrics_refreshed_at"}`` when a content stream was served; {} otherwise.

    When the latest posts'/replies' counts were last re-read
    (``metrics_window.refreshed_at``), the oldest served stream's; None = never.
    """
    content = [s for s in wanted if s in metrics_window.CONTENT_STREAMS]
    if not content:
        return {}
    stamps = [metrics_window.refreshed_at(db, [connection.id], s) for s in content]
    if any(stamp is None for stamp in stamps):
        return {"metrics_refreshed_at": None}
    return {"metrics_refreshed_at": iso(min(_as_utc(stamp) for stamp in stamps))}
