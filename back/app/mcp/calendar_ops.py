"""What ``list_scheduled`` adds for a calendar: each row's card facts, and the
drafts and published posts of the same account and window.

``delivery_ops.run_list_scheduled`` lists one account's deliveries — or,
2+ accounts with none named and no default, every account's merged (
qa: ``accounts.merged_read_connections``); a week on the calendar also holds the
drafts that have a date there and what already went out. ``include`` (``drafts``, ``published``) adds those two lists to the
first page, read by the tools that own them — ``list_drafts``
(``drafts_list_ops``) and ``list_published`` (``published_ops``) — so their
rows keep those tools' shapes, never a third copy.

Every row of the three lists carries what a card shows without a second read
(:func:`stamp`): the account it goes out on (``connection_id``, ``platform``,
``handle``, from the delivery — never from a permalink), ``media_count`` and
the first attachment's ``media_url`` (absent = no media), and ``url``, the
post in Postory. Labels are ``delivery_ops``'s (``labels``).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

from app.mcp.links import draft_url

#: What ``include`` may name.
INCLUDES = ("drafts", "published")
#: ``published`` without ``since``: the week before ``until`` (or now).
PUBLISHED_DEFAULT_DAYS = 7
#: The most rows each included list carries (``list_drafts``' and
#: ``list_published``' own page caps).
INCLUDED_CAP = 50


def media_facts(db, post_ids: list) -> dict:
    """``{post_id: (count, first url)}`` over each post's stored attachments,
    part 1's first. One query for the page."""
    if not post_ids:
        return {}
    from app.models.post_media import PostMedia

    rows = (
        db.query(PostMedia.post_id, PostMedia.public_url)
        .filter(PostMedia.post_id.in_(post_ids), PostMedia.status == "uploaded", PostMedia.unplaced.is_(False))
        .order_by(PostMedia.post_id, PostMedia.segment_id.isnot(None), PostMedia.position, PostMedia.id)
        .all()
    )
    out: dict = {}
    for post_id, url in rows:
        count, first = out.get(post_id, (0, None))
        out[post_id] = (count + 1, first or url)
    return out


def stamp(db, items: list[dict], accounts: list) -> None:
    """The card facts onto each row of the list (module docstring). A row
    that names its account (``connection_id``, a merged list) takes that
    one's; any other row the list's one account."""
    by_id = {str(a.id): a for a in accounts}
    ids = []
    for item in items:
        try:
            ids.append(UUID(str(item.get("post_id") or item.get("id"))))
        except ValueError:
            continue
    media = media_facts(db, ids)
    for item in items:
        post_id = item.get("post_id") or item.get("id")
        if "target" not in item and "targets" not in item:
            account = by_id.get(str(item.get("connection_id"))) or accounts[0]
            item["connection_id"] = str(account.id)
            item["platform"] = account.platform
            item["handle"] = account.platform_username
        try:
            count, first = media.get(UUID(str(post_id)), (0, None))
        except ValueError:
            count, first = 0, None
        if count:
            item["media_count"] = count
            item["media_url"] = first
        item.setdefault("url", draft_url(post_id))


def add_included(caller, params: dict, accounts: list, body: dict) -> None:
    """``drafts`` and ``published`` for these accounts and window, first page
    only. Merged, each account is read as its own list and its rows name it
    (``connection_id``, for ``stamp``), then the lists join: a draft for
    several accounts once, soonest first, at most ``INCLUDED_CAP`` rows each."""
    if len(accounts) == 1:
        _add_included(caller, params, accounts[0], body)
        return
    parts = []
    for account in accounts:
        part: dict = {}
        _add_included(caller, params, account, part)
        for key in ("drafts", "published"):
            for row in part.get(key) or []:
                row.setdefault("connection_id", str(account.id))
        parts.append((account, part))
    for key, at in (("drafts", "event_date"), ("published", "delivered_at")):
        if not any(key in part for _a, part in parts):
            continue
        rows, seen = [], set()
        for _account, part in parts:
            for row in part.get(key) or []:
                if row.get("id") not in seen:
                    seen.add(row.get("id"))
                    rows.append(row)
        rows.sort(key=lambda row: str(row.get(at) or ""), reverse=key == "published")
        body[key] = rows[:INCLUDED_CAP]
        if len(rows) > INCLUDED_CAP or any(part.get(f"{key}_has_more") for _a, part in parts):
            body[f"{key}_has_more"] = True
    if any(part.get("drafts_outside_range") for _a, part in parts):
        body["drafts_outside_range"] = True


def _add_included(caller, params: dict, account, body: dict) -> None:
    include = set(params.get("include") or ())
    if "drafts" in include:
        from app.mcp.drafts_list_ops import list_page

        asked = {
            "status": "draft", "connection_id": account.id, "q": None,
            # ``until`` is exclusive here (a bare date already moved to the next
            # midnight by ``list_scheduled``); the drafts filter is ``<=``.
            "date_from": params["since"],
            "date_to": params["until"] - timedelta(microseconds=1) if params["until"] else None,
            "has_media": None,
            "created_via": None, "tag": params.get("tag"), "limit": min(params["limit"], INCLUDED_CAP),
            "cursor": None, "include_replies": False,
        }
        page = list_page(caller, asked)
        body["drafts"] = page["items"]
        if page.get("has_more"):
            body["drafts_has_more"] = True
        # An undated draft sits on the day it was made: an app asking for the days ahead read "no drafts" while
        # two waited, then one draft of three with nothing said of the others.
        outside = []
        if params["since"]:
            outside.append({"date_from": None, "date_to": params["since"] - timedelta(microseconds=1)})
        if params["until"]:
            outside.append({"date_from": params["until"], "date_to": None})
        if any(list_page(caller, {**asked, **days, "limit": 1})["items"] for days in outside):
            body["drafts_outside_range"] = True
    if "published" in include:
        from app.mcp.published_ops import run_list_published

        until = params["until"] or datetime.now(timezone.utc)
        since = params["since"] or until - timedelta(days=PUBLISHED_DEFAULT_DAYS)
        page = run_list_published(caller, {
            "connection_id": account.id, "since": since, "until": until,
            "limit": min(params["limit"], INCLUDED_CAP), "cursor": None,
        })
        body["published"] = page["items"]
        if page.get("has_more"):
            body["published_has_more"] = True


def drafts_wait(caller, params: dict, accounts: list) -> bool:
    """Drafts of these accounts that no delivery is queued for, on any day. An app that checks the queue and does
    not ask for drafts heard "empty" for two days while three of them waited, the nearest three days off."""
    from app.mcp.drafts_list_ops import list_page

    asked = {
        "status": "draft", "q": None, "date_from": None, "date_to": None, "has_media": None, "created_via": None,
        "tag": params.get("tag"), "limit": 1, "cursor": None, "include_replies": False,
    }
    return any(list_page(caller, {**asked, "connection_id": account.id})["items"] for account in accounts)


def stamp_included(db, body: dict, accounts: list) -> None:
    """The included lists' card facts; a merged list's rows name their
    account (``add_included``)."""
    for key in ("drafts", "published"):
        if body.get(key):
            stamp(db, body[key], accounts)

