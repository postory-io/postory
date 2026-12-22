"""The ``post_cards`` card's payload: one card for every post action.

The landing's card (``_kit.js`` postCard, ``motion/components/apps/postory.tsx``):
a header "Postory · 3 posts · 9 deliveries scheduled" over a strip of post
cards — the account's avatar with its network badge, its name, every network
the post goes to, the post's picture, its text (a few lines, the rest of it and
a thread's next parts under "Show more"), the time in the USER's zone and the
state, and a button to its page in Postory. Served by the draft, schedule and publish tools
(``widgets.WIDGETS``); every mutating host is display-only.

Same allowlist rule as every card (``payloads.py``): only what the card draws,
key by key, and only into ``_meta`` — the model's ``content`` does not grow.

**Two halves.** ``plan`` reads the tool's answer and its arguments: which
mode the header speaks in, which posts (validated UUIDs only), and what the
answer alone knows (a refused item's message, a publish's permalink). The
answer of a write is lean and a schedule names ids only, so the posts
themselves come from the database, for the caller alone
(``post_card_facts.load_facts``: owned rows only, at most ``MAX_POSTS``). The
middleware runs this off the event loop, and a failure costs the card, never
the call (``result_middleware``).

Links are OURS (``links.draft_url`` / ``links.calendar_url`` from validated
ids); a network permalink is kept only on its network's own hosts
(``_post_link``); a picture or an avatar only on an origin the card CSP loads
(``_media_source_link``). Never a token, an approval link or a cost the user
did not ask for: a preflight's confirmation stays in the chat.
"""

from __future__ import annotations

from typing import Optional

from app.mcp import links, networks
from app.mcp.widgets import post_card_facts
from app.mcp.widgets.payload_common import (
    PAYLOAD_VERSION,
    _link_platform,
    _media_source_link,
    _num,
    _post_link,
    _social_handle,
    _str,
    _uuid,
)
from app.mcp.widgets.post_card_facts import MAX_POSTS

#: tool → the header's mode (``bulk_*`` by their ``action``).
MODES = {
    "create_draft": "saved",
    "duplicate_draft": "saved",
    "update_draft": "updated",
    # A picture or video goes on in a call of its own after create_draft, whose card shows the post without it.
    "attach_media_from_library": "updated",
    "get_draft": "view",
    "list_drafts": "list",
    "generate_post": "studio",
    "get_generation": "studio",
    "schedule_draft": "scheduled",
    "cancel_scheduled": "cancelled",
    "preflight_publish": "preflight",
    "publish_draft": "published",
    "get_publish_status": "status",
    "list_published": "published_list",
}
BULK_MODES = {
    "bulk_deliveries": {"schedule": "scheduled", "reschedule": "rescheduled", "cancel": "cancelled"},
    # Archive only: a permanent delete is REST's, which draws no card.
    "bulk_drafts": {"archive": "archived"},
}
TOOLS = (*MODES, *BULK_MODES)

#: A delivery's status → the card's state.
_ACTIVE = {"pending", "reminded"}
_RUNNING = {"publishing", "processing", "waiting", "cancel_requested"}
_DONE = {"published", "success", "partial"}
#: A delivery that goes, is going or went out (``failed`` tried): not cancelled or skipped.
_LIVE = _ACTIVE | _RUNNING | _DONE | {"failed"}
_MESSAGE_MAX = 300
#: The characters of post text one card result carries, shared by its posts:
#: a post past its share is cut and says so (``text_cut``).
TEXT_ROOM = 60_000
#: The kit's states.
STATES = ("scheduled", "draft", "published", "failed", "publishing")


def _message(error) -> Optional[str]:
    """A refused item's public message (``errors.error_body``), cut — its
    first issue's when it has issues (``preflight_failed`` says only "cannot
    be scheduled as it is"; the issue says why)."""
    if isinstance(error, dict):
        issues = [i for i in error.get("issues") or [] if isinstance(i, dict) and _str(i.get("message"))]
        return _str((issues[0] if issues else error).get("message"), _MESSAGE_MAX)
    return _str(error, _MESSAGE_MAX)


class _Plan:
    """What the answer says: the mode, the cards to draw, the refusals."""

    def __init__(self, mode: str):
        self.mode = mode
        #: One entry per card: ``{"post_id", "connection_id"?, "state"?, ...}``.
        self.entries: list[dict] = []
        self.delivery_ids: list[str] = []
        self.refused: list[dict] = []
        self.facts: dict = {}
        self.more = 0

    def post(self, post_id, **extra) -> None:
        pid = _uuid(post_id)
        if pid is None:
            return
        if extra.get("connection_id") is None and any(
            e["post_id"] == pid and e.get("connection_id") is None for e in self.entries
        ):
            return
        if len(self.entries) >= MAX_POSTS:
            self.more += 1
            return
        self.entries.append({"post_id": pid, **{k: v for k, v in extra.items() if v is not None}})

    def refuse(self, error, label=None, post_id=None, delivery_id=None) -> None:
        """One refused item's line: its message and its account (``label``);
        its post (``post_id``, or the delivery's, ``delivery_id``) is named
        when the card shows several (``_named_refusals``)."""
        message = _message(error)
        if not label and isinstance(error, dict):
            # A refusal names its account in fields (``reconnect_required``:
            # handle, platform), not in a line label: "@handle · Network".
            from app.mcp.default_account import label_for

            platform = error.get("platform") if error.get("platform") in networks.publish_platforms() else None
            handle = error.get("handle") if isinstance(error.get("handle"), str) else None
            label = label_for(platform, handle) if platform and handle else None
        line = {k: v for k, v in {"message": message, "label": _str(label, 80),
                                  "_post": _uuid(post_id), "_delivery": _uuid(delivery_id)}.items() if v}
        if message and line not in self.refused and len(self.refused) < MAX_POSTS:
            self.refused.append(line)

    def post_ids(self) -> list[str]:
        return [e["post_id"] for e in self.entries]

    def connection_ids(self) -> list[str]:
        """The accounts the answer names per card: drawn even when the post
        row is gone (a published post whose draft was deleted)."""
        return list(dict.fromkeys(e["connection_id"] for e in self.entries if e.get("connection_id")))


def plan(tool: str, body: dict, arguments: Optional[dict]) -> Optional[_Plan]:
    """``tool``'s answer read into a plan, or None when it draws no card."""
    args = arguments if isinstance(arguments, dict) else {}
    if tool in BULK_MODES:
        mode = BULK_MODES[tool].get(body.get("action"))
        if mode is None:
            return None
    else:
        mode = MODES.get(tool)
        if mode is None:
            return None
    p = _Plan(mode)
    reader = _READERS.get(tool)
    if reader is not None:
        reader(p, body, args)
    return p


def _draft(p: _Plan, body: dict, args: dict) -> None:
    # create_draft's `posts` answer `drafts`; with `scheduled_at`, `deliveries`
    # too, read as a bulk schedule's: one card, "3 posts · 9 deliveries scheduled".
    drafts = body.get("drafts") if isinstance(body.get("drafts"), list) else [body.get("draft")]
    if isinstance(body.get("deliveries"), list):
        p.mode = "scheduled"
        _bulk_deliveries(p, {"results": body["deliveries"]}, args)
    for draft in drafts:
        if isinstance(draft, dict):
            p.post(draft.get("id"))
    if body.get("replayed") is True:
        p.facts["replayed"] = True


def _list(p: _Plan, body: dict, args: dict) -> None:
    for item in body.get("items") or []:
        if isinstance(item, dict):
            p.post(item.get("id"))
    if body.get("has_more") is True:
        p.facts["has_more"] = True


def _studio(p: _Plan, body: dict, args: dict) -> None:
    status = body.get("status")
    drafts = [draft for draft in body.get("drafts") or [] if isinstance(draft, dict)]
    p.facts["studio"] = ("writing" if status in ("queued", "running") else "done" if drafts
                         else "failed" if status == "failed" else "no_drafts")
    for draft in drafts:
        # Cut at the end to fit a hard limit (``generation_ops._fit_fields``): the card's tag says it.
        cut = draft.get("cut") if isinstance(draft.get("cut"), dict) else {}
        p.post(draft.get("id"), error=_too_long(draft.get("accounts")), cut=_count(cut.get("limit")))


def _too_long(accounts) -> Optional[str]:
    """A Studio draft past what an account's network accepts (the answer's
    length facts, ``post_check_ops.length_fact``): the card says so."""
    for account in accounts if isinstance(accounts, list) else []:
        if not isinstance(account, dict) or networks.provider(account.get("platform")) is None:
            continue
        for part in account.get("parts") or []:
            if isinstance(part, dict) and part.get("fits") is False:
                chars, limit = _count(part.get("chars")), _count(part.get("limit"))
                size = f": {chars:,} of {limit:,} characters" if chars is not None and limit else ""
                return f"Too long for {networks.name(account['platform'])}{size}."
    return None


def _queued(entry: dict) -> bool:
    """A schedule answer's line (or single answer) that holds a queued
    delivery: an ok line whose row is active. A retry whose key's delivery was
    cancelled but kept answers ok with ``status`` "cancelled" — nothing is
    queued, so no card counts it scheduled (the batch path also
    refuses it, ``bulk_delivery_ops._queued_or_refused``)."""
    from app.services.publish import ACTIVE_DELIVERY_STATUSES

    status = entry.get("status")
    return entry.get("ok", True) is not False and (status is None or status in ACTIVE_DELIVERY_STATUSES)


def _schedule(p: _Plan, body: dict, args: dict) -> None:
    lines = body.get("deliveries")
    if isinstance(lines, list):  # several accounts, one call
        ok = [line for line in lines if isinstance(line, dict) and line.get("ok") and _queued(line)]
        for line in lines:
            if isinstance(line, dict) and not line.get("ok"):
                p.refuse(line.get("error"), line.get("label"), post_id=body.get("post_id"))
        p.post(body.get("post_id"), scheduled=True)
        p.facts["deliveries"] = len(ok)
        p.facts["already"] = bool(ok) and all(line.get("already_scheduled") for line in ok)
        return
    p.post(body.get("post_id"), scheduled=True)
    p.facts["deliveries"] = 1 if body.get("scheduled_post_id") and _queued(body) else 0
    p.facts["already"] = body.get("already_scheduled") is True and _queued(body)


def _cancel(p: _Plan, body: dict, args: dict) -> None:
    # One delivery: the card shows that account alone (its other accounts may
    # still be queued).
    # A cancel that returns the post to a draft removes its delivery rows, so
    # the answer's ``acting_as`` (the delivery's account) names it then.
    acting = body.get("acting_as") if isinstance(body.get("acting_as"), dict) else {}
    nets = [n for n in networks.publish_platforms() if isinstance(acting.get(n), str)]
    p.post(body.get("post_id"), delivery=_uuid(body.get("scheduled_post_id")),
           acting=(nets[0], acting[nets[0]].lower()) if len(nets) == 1 else None)
    p.facts["deliveries"] = 1
    p.facts["back_to_draft"] = body.get("post_status") == "draft"
    p.facts["requested"] = body.get("status") == "cancel_requested"


def _bulk_deliveries(p: _Plan, body: dict, args: dict) -> None:
    lines = [line for line in body.get("results") or [] if isinstance(line, dict)]
    ok = [line for line in lines if line.get("ok")]
    for line in lines:
        if not line.get("ok"):
            # A schedule line names its post (``target_id`` / ``post_id``); a
            # reschedule's or cancel's ``target_id`` is the delivery.
            post_id = line.get("post_id") or (line.get("target_id") if p.mode == "scheduled" else None)
            p.refuse(line.get("error"), line.get("label"), post_id=post_id,
                     delivery_id=line.get("target_id") if p.mode != "scheduled" else None)
    if p.mode == "scheduled":
        ok = [line for line in ok if _queued(line)]
        for line in lines:
            p.post(line.get("post_id") or line.get("target_id"), scheduled=True)
        p.facts["already"] = bool(ok) and all(line.get("already_scheduled") for line in ok)
    elif p.mode == "rescheduled":
        # A reschedule answers the delivery id only: its post comes from the
        # database — a refused one's too (its ``target_id``).
        for line in lines:
            sid = _uuid(line.get("scheduled_post_id") if line.get("ok") else line.get("target_id"))
            if sid and sid not in p.delivery_ids and len(p.delivery_ids) < post_card_facts.MAX_DELIVERIES:
                p.delivery_ids.append(sid)
    else:
        for line in ok:
            p.post(line.get("post_id"))
        for line in lines:  # a refused cancel: the delivery is still where it was
            sid = _uuid(line.get("target_id")) if not line.get("ok") else None
            if sid and sid not in p.delivery_ids and len(p.delivery_ids) < post_card_facts.MAX_DELIVERIES:
                p.delivery_ids.append(sid)
        p.facts["back_to_draft"] = bool(ok) and all(line.get("post_status") == "draft" for line in ok)
        p.facts["requested"] = any(line.get("status") == "cancel_requested" for line in ok)
    p.facts["deliveries"] = len(ok)


def _bulk_drafts(p: _Plan, body: dict, args: dict) -> None:
    lines = [line for line in body.get("results") or [] if isinstance(line, dict)]
    for line in lines:
        if not line.get("ok"):
            p.refuse(line.get("error"))
    p.facts["done"] = sum(1 for line in lines if line.get("ok"))
    for line in lines:
        if line.get("ok"):
            p.post(line.get("post_id"))
    for line in lines:
        if not line.get("ok"):
            p.post(line.get("post_id"), error=_message(line.get("error")))


def _preflight(p: _Plan, body: dict, args: dict) -> None:
    post_id = body.get("post_id") or args.get("post_id")
    lines = body.get("deliveries")
    if isinstance(lines, list):  # one entry per account of the draft
        for line in lines:
            if isinstance(line, dict):
                p.post(post_id, connection_id=_uuid(line.get("connection_id")), state="draft",
                       error=_issue(line), ready=line.get("ok") is True)
        p.facts["ready"] = body.get("all_ok") is True
        p.facts["credits"] = _num(body.get("total_credits"))
        return
    p.post(post_id, connection_id=_uuid(args.get("connection_id")), state="draft",
           error=_issue(body), ready=body.get("ok") is True)
    p.facts["ready"] = body.get("ok") is True
    cost = body.get("cost") if isinstance(body.get("cost"), dict) else {}
    p.facts["credits"] = _num(cost.get("credits_per_delivery"))


def _issue(entry: dict) -> Optional[str]:
    """What stops this account's publish: its first issue, else its refusal."""
    if entry.get("ok") is True:
        return None
    issues = [i for i in entry.get("issues") or [] if isinstance(i, dict)]
    return _message(issues[0]) if issues else _message(entry)


#: A publish answer's status → the card's state.
_OUTCOME = {"success": "published", "failed": "failed", "waiting": "publishing", "publishing": "publishing",
            "processing": "publishing", "partial_delivery": "failed"}


def _went_out_later(p: _Plan, body: dict) -> bool:
    """A failure the account got later (``mcp/superseded``): the card draws what
    went out there (``went_out``: completed deliveries only), not a later queued one."""
    if body.get("status") != "failed" or body.get("superseded") is not True:
        return False
    p.facts["outcome"] = "published"
    p.post(body.get("post_id"), connection_id=_uuid(body.get("connection_id")), state="published",
           went_out=True, gone_ok=True)
    return True


def _publish(p: _Plan, body: dict, args: dict) -> None:
    if _went_out_later(p, body):
        return
    status = body.get("status")
    state = _OUTCOME.get(status, "publishing")
    p.facts["outcome"] = state
    p.facts["parts"] = [_count(body.get("published_part_count")), _count(body.get("part_count"))]
    p.post(body.get("post_id"), connection_id=_uuid(body.get("connection_id")), state=state,
           permalink=_post_link(body.get("permalink")), gone_ok=True,
           error=_message(body.get("last_error")) if state == "failed" else None)


def _status(p: _Plan, body: dict, args: dict) -> None:
    if _went_out_later(p, body):
        return
    status = body.get("status")
    if status in _DONE:
        state = "published"
    elif status == "failed":
        state = "failed"
    elif status in _RUNNING:
        state = "publishing"
    elif status in _ACTIVE:
        # A publish-now task queued is going out; a scheduled delivery waits.
        state = "publishing" if body.get("kind") == "publish" else "scheduled"
    else:  # cancelled, skipped: the post is a draft again or archived
        state = None
    p.facts["outcome"] = state or "draft"
    p.post(body.get("post_id"), connection_id=_uuid(body.get("connection_id")), state=state,
           permalink=_post_link(body.get("permalink")), gone_ok=True,
           when=_str(body.get("published_at") or body.get("scheduled_at") or body.get("completed_at"), 40),
           error=_message(body.get("last_error")) if state == "failed" else None)


def _published(p: _Plan, body: dict, args: dict) -> None:
    account = body.get("account") if isinstance(body.get("account"), dict) else {}
    cid = _uuid(account.get("id"))
    state_of = {"published": "published", "partial": "failed", "in_progress": "publishing"}
    for item in body.get("items") or []:
        if not isinstance(item, dict):
            continue
        text = item.get("text") if isinstance(item.get("text"), str) else None
        own = item.get("account") if isinstance(item.get("account"), dict) else {}
        p.post(item.get("post_id"), connection_id=_uuid(own.get("id")) or cid, delivery=_str(item.get("id")),
               state=state_of.get(item.get("status"), "published"),
               permalink=_post_link(item.get("permalink")), when=_str(item.get("delivered_at"), 40), gone_ok=True,
               text=text[:post_card_facts.TEXT_MAX] if text else None,
               parts=_count(item.get("part_count")))
    if body.get("has_more") is True:
        p.facts["has_more"] = True


def _whole(shown: str, post_text: Optional[str]) -> bool:
    """A published list's text is the start of this one: the card then carries
    the whole post (its answer gives the first words only)."""
    start = shown.rstrip("…").rstrip()
    return bool(start) and isinstance(post_text, str) and post_text.startswith(start)


def _fit_text(text: str, rest: list, room: int) -> tuple[str, list, bool]:
    """A post's parts within ``room`` characters: ``(part 1, the next parts, cut)``."""
    kept: list[str] = []
    for part in [text, *rest]:
        if room <= 0:
            return kept[0], kept[1:], True
        kept.append(part[:room])
        if len(part) > room:
            return kept[0], kept[1:], True
        room -= len(part)
    return kept[0], kept[1:], False


def _count(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


_READERS = {
    "create_draft": _draft, "duplicate_draft": _draft, "update_draft": _draft, "get_draft": _draft,
    "attach_media_from_library": _draft,
    "list_drafts": _list, "generate_post": _studio, "get_generation": _studio,
    "schedule_draft": _schedule, "cancel_scheduled": _cancel,
    "bulk_deliveries": _bulk_deliveries, "bulk_drafts": _bulk_drafts,
    "preflight_publish": _preflight, "publish_draft": _publish,
    "get_publish_status": _status, "list_published": _published,
}


# --------------------------------------------------------------------------- #
# The cards
# --------------------------------------------------------------------------- #
def _account(conn: Optional[dict]) -> dict:
    if not isinstance(conn, dict) or conn.get("platform") not in networks.publish_platforms():
        return {}
    platform = conn["platform"]
    row = {
        "platform": platform,
        "handle": _social_handle(conn.get("handle"), platform),
        "name": _str(conn.get("name"), 80),
        "avatar_url": _media_source_link(conn.get("avatar_url")),
    }
    return {k: v for k, v in row.items() if v}


def _media(items) -> list[dict]:
    out = []
    for item in items or []:
        url = _media_source_link(item.get("url")) if isinstance(item, dict) else None
        if url:
            kind = item.get("type") if item.get("type") in ("image", "video", "gif") else "image"
            out.append({"url": url, "type": "video" if kind == "video" else "image"})
    return out


def _delivery_state(deliveries: list) -> tuple[str, Optional[str], Optional[str]]:
    """``(state, when, error)`` over a post's (or one account's) deliveries."""
    active = [d for d in deliveries if d.get("status") in _ACTIVE | _RUNNING]
    if active:
        running = any(d["status"] in _RUNNING for d in active)
        at = min((d["at"] for d in active if d.get("at")), default=None)
        return ("publishing" if running else "scheduled"), at, None
    done = [d for d in deliveries if d.get("status") in _DONE]
    if done:
        at = max((d.get("published_at") or d.get("at") or "" for d in done), default="") or None
        return "published", at, None
    failed = [d for d in deliveries if d.get("status") == "failed"]
    if failed:
        return "failed", failed[-1].get("at"), _message(failed[-1].get("error"))
    return "draft", None, None


def _permalinks(deliveries: list) -> dict:
    out: dict = {}
    for d in deliveries:
        link = _post_link(d.get("permalink")) if d.get("status") in _DONE else None
        platform = _link_platform(link)
        if link and platform and platform not in out:
            out[platform] = link
    return out


def _card(entry: dict, facts: dict, room: int) -> Optional[dict]:
    post = facts["posts"].get(entry["post_id"])
    connections = facts["connections"]
    cid = entry.get("connection_id")
    gone = post is None
    if gone:
        # Gone from Postory (its draft deleted since): a delivery's own answer
        # (published list, status, publish) still shows the account, what went
        # out and how it ended. ``connections`` holds the caller's own only.
        if not entry.get("gone_ok") or cid not in connections:
            return None
        text = entry.get("text") or ""
        post = {"accounts": [cid], "versions": {cid: {"text": text, "parts": entry.get("parts") or 1}},
                "media": [], "deliveries": [], "status": "published", "first_comment": False}
    accounts = [a for a in post["accounts"] if a in connections]
    if not cid and entry.get("delivery"):  # a cancel names the delivery, not its account
        cid = next((d.get("connection_id") for d in post["deliveries"]
                    if d.get("id") == entry["delivery"] and d.get("kind") == "schedule"), None)
    if not cid and entry.get("acting"):
        platform, handle = entry["acting"]
        cid = next((a for a in accounts if connections[a]["platform"] == platform
                    and (connections[a]["handle"] or "").lower() == handle), None)
    if cid:
        if cid not in connections:
            return None
        accounts = [cid]
    deliveries = [d for d in post["deliveries"] if not cid or d.get("connection_id") == cid]
    if entry.get("went_out"):
        deliveries = [d for d in deliveries if d.get("status") in _DONE] or deliveries
    state, when, error = _delivery_state(deliveries)
    # A post that is going out (or went) wears only the networks it goes to:
    # an account whose schedule was refused (no row) or cancelled draws no
    # badge — the refusals list names it. A draft keeps them all.
    reached = {d.get("connection_id") for d in deliveries if d.get("status") in _LIVE}
    badged = None
    if not cid and state != "draft" and any(a in reached for a in accounts):
        accounts = [a for a in accounts if a in reached]
    elif not cid and entry.get("scheduled") and not any(a in reached for a in accounts):
        # A schedule answer's post that no account took (the pace refused
        # every delivery): no network badge — it goes nowhere.
        badged = []
    if state == "draft":
        when = post.get("event_date")
    state = entry.get("state") or state
    if entry.get("when"):
        when = entry["when"]
    versions = post.get("versions") or {}
    first = versions.get(accounts[0]) if accounts else None
    text = (first or {}).get("text") if first else post.get("text")
    parts = (first or {}).get("parts") if first else post.get("parts")
    rest = (first if first else post).get("rest") or []
    if entry.get("text") and not _whole(entry["text"], text):
        text, parts, rest = entry["text"], entry.get("parts") or parts, []
    text, rest, cut = _fit_text(text or "", rest, room)
    nets = [connections[a]["platform"] for a in (accounts if badged is None else badged)]
    card = {
        "id": entry["post_id"],
        "account": _account(connections.get(accounts[0])) if accounts else {},
        "networks": [n for n in dict.fromkeys(nets) if n in networks.publish_platforms()],
        "text": text,
        "rest": rest,
        "text_cut": cut or None,
        "media": _media(post.get("media")),
        "when": _str(when, 40),
        "state": state if state in STATES else "draft",
        # Deleted from Postory: there is no page to open.
        "link": None if gone else links.draft_url(entry["post_id"]),
    }
    if isinstance(parts, int) and parts > 1:
        card["parts"] = parts
    if post.get("first_comment"):
        # Sent only where the network takes one: named when a
        # network of the card takes none; none takes it, no tag.
        takes = [n for n in card["networks"] if networks.supports(n, "first_comment")]
        if takes:
            card["first_comment"] = True if takes == card["networks"] else takes
    own = [connections[a]["platform"] for a in accounts
           if len(accounts) > 1 and (versions.get(a) or {}).get("own")]
    if own:
        card["own_text"] = list(dict.fromkeys(own))
    if _count(entry.get("cut")):
        card["cut"] = entry["cut"]  # a "Cut to fit N" tag: Studio cut it at the end to fit N characters
    links_out = _permalinks(deliveries)
    if entry.get("permalink"):
        platform = _link_platform(entry["permalink"])
        if platform:
            links_out[platform] = entry["permalink"]
    if links_out and card["state"] == "published":
        card["permalinks"] = links_out
    problem = entry.get("error") or (error if card["state"] == "failed" else None)
    if problem:
        card["error"] = problem
    if post.get("status") == "archived" and card["state"] == "draft":
        # The card's last line, in place of "Draft · <its old slot>": an archived
        # post goes nowhere on that day.
        card["when_label"] = "Archived"
        card["when"] = None
    # `networks: []` stays: a scheduled post no account took wears no badge
    # (the kit falls back to the account's network only when the key is absent).
    return {k: v for k, v in card.items() if k in ("text", "networks") or v not in (None, "", [], {})}


def build(p: _Plan, facts: dict) -> dict:
    """The payload from a plan and the caller's facts (``post_card_facts``)."""
    entries = list(p.entries)
    if p.delivery_ids:  # a reschedule: the posts its deliveries belong to
        for sid in p.delivery_ids:
            post_id = facts["delivery_posts"].get(sid)
            if post_id and not any(e["post_id"] == post_id for e in entries) and len(entries) < MAX_POSTS:
                entries.append({"post_id": post_id})
    room = TEXT_ROOM // max(len(entries), 1)
    cards = [c for c in (_card(e, facts, room) for e in entries) if c]
    payload: dict = {
        "v": PAYLOAD_VERSION,
        "widget": "post_cards",
        "mode": p.mode,
        "tz": _str(facts.get("tz"), 64) or "UTC",
        "posts": cards,
        "networks": list(dict.fromkeys(n for c in cards for n in c.get("networks", []))),
    }
    counts = {k: v for k, v in p.facts.items() if k in ("deliveries", "done") and isinstance(v, int)}
    if counts:
        payload["counts"] = counts
    for key in ("already", "back_to_draft", "requested", "ready", "replayed", "has_more"):
        if p.facts.get(key) is True:
            payload[key] = True
    for key in ("studio", "outcome"):
        if isinstance(p.facts.get(key), str):
            payload[key] = p.facts[key]
    if isinstance(p.facts.get("credits"), float) and p.facts["credits"] > 0:  # a free publish names no price
        payload["credits"] = p.facts["credits"]
    parts = p.facts.get("parts")
    if isinstance(parts, list) and all(isinstance(n, int) for n in parts):
        payload["published_parts"] = parts
    if p.refused:
        payload["refused"] = _named_refusals(p.refused, cards, facts)
    if p.more:
        payload["more"] = p.more
    if p.mode in ("scheduled", "rescheduled", "status", "published_list"):
        payload["links"] = {"calendar": links.calendar_url()}
    return payload


def _named_refusals(refused: list, cards: list, facts: dict) -> list:
    """Each refusal line as the card shows it: on a card of several posts its
    label starts with its post, "Post 2" by the drawn cards' order;
    the internal keys dropped."""
    order = [c["id"] for c in cards]
    out = []
    for line in refused:
        post_id = line.get("_post") or facts.get("delivery_posts", {}).get(line.get("_delivery"))
        shown = {k: v for k, v in line.items() if not k.startswith("_")}
        if len(order) > 1 and post_id in order:
            who = f"Post {order.index(post_id) + 1}"
            shown["label"] = _str(f"{who} · {shown['label']}" if shown.get("label") else who, 80)
        if shown not in out:
            out.append(shown)
    return out


def post_cards_payload(tool: str, body: dict, arguments: Optional[dict], user_id, *, load=None) -> Optional[dict]:
    """``tool``'s card, its posts read for ``user_id`` (``load``: the facts
    reader — ``post_card_facts.load_facts``; the harness and tests pass their own)."""
    p = plan(tool, body, arguments)
    if p is None:
        return None
    reader = load or post_card_facts.load_facts
    return build(p, reader(user_id, p.post_ids(), p.delivery_ids, p.connection_ids()))


BUILDERS = {tool: post_cards_payload for tool in TOOLS}

__all__ = ["BUILDERS", "MODES", "TOOLS", "build", "plan", "post_cards_payload"]
