"""The calendar card's payload (``payloads_calendar``): the app's
week from ``list_scheduled``.

What each line holds:

* a slot is one of the app's week cards — a delivery, a dated draft, or what
  went out — with the cap the app draws (``cardStatus.ts``), and a scheduled
  delivery that went out is drawn once;
* every key is on the allowlist; no account id, delivery mode or token
  reaches the card;
* what the tool does not name (an avatar, a picture, a label's colour, the
  user's timezone) is read by validated id for the caller only, in one batch,
  and a failed read leaves the tool's names, never fails the call;
* at most ``MAX_SLOTS`` slots; a cut page says ``has_more`` and drops a
  cursor that would page from elsewhere;
* the card's week arrows replay ``include`` and ``tag`` with the call's other
  filters, and the bridge holds the same allowlist as Python.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.mcp import links
from app.mcp.widgets import payloads as P
from app.mcp.widgets import payloads_calendar as C
from app.mcp.widgets.payload_common import ARG_ITEM_MAX_LEN, ARG_KEYS, ARG_MAX_LEN, _args

CID = str(uuid4())
POST = str(uuid4())
DRAFT = str(uuid4())
PUB_POST = str(uuid4())
PBS = "https://pbs.twimg.com/media/a.jpg"
ACTING = {"postory": "owner@example.com", "x": "me", "plan": "pro"}


def _delivery(**extra) -> dict:
    row = {"id": "d1", "post_id": POST, "text": "queued", "part_count": 3,
           "scheduled_at": "2026-11-24T09:00:00Z", "status": "pending", "mode": "publish",
           "connection_id": CID, "platform": "x", "handle": "me", "labels": ["Launch"],
           "last_error": None, "permalink": None}
    row.update(extra)
    return row


def _body(**extra) -> dict:
    body = {"items": [_delivery()], "has_more": False,
            "account": {"id": CID, "platform": "x", "handle": "me"}, "acting_as": ACTING}
    body.update(extra)
    return body


class _Row:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _found(**extra) -> dict:
    out = {"tz": "Europe/Warsaw",
           "accounts": {UUID(CID): _Row(id=UUID(CID), platform="x", platform_username="me",
                                        platform_display_name="Kiln Studio",
                                        platform_avatar_url="https://pbs.twimg.com/profile_images/1/a.jpg")},
           "media": {UUID(POST): (2, PBS, "image")},
           "labels": {UUID(POST): [("Launch", "spot"), ("Odd", "not-a-colour")]}}
    out.update(extra)
    return out


def _seams(monkeypatch, found=None, calls=None):
    monkeypatch.setattr(C, "_caller_id", lambda user_id: UUID(int=7))

    def lookup(user_id, connection_ids, post_ids):
        if calls is not None:
            calls.append((user_id, list(connection_ids), list(post_ids)))
        return found if found is not None else _found()

    monkeypatch.setattr(C, "_lookup", lookup)


def test_a_week_draws_deliveries_drafts_and_what_went_out_once(monkeypatch):
    _seams(monkeypatch)
    body = _body(
        items=[_delivery(),
               _delivery(id="d2", status="failed", last_error="Bluesky refused the image.",
                         scheduled_at="2026-11-23T08:00:00Z"),
               _delivery(id="d3", status="published", scheduled_at="2026-11-23T07:00:00Z",
                         permalink="https://x.com/me/status/1"),
               _delivery(id="d4", mode="reminder", scheduled_at="2026-11-25T10:00:00Z")],
        drafts=[{"id": DRAFT, "status": "draft", "text": "an idea", "event_date": "2026-11-24T14:00:00Z",
                 "targets": [{"connection_id": CID, "platform": "x", "handle": "me"},
                             {"connection_id": str(uuid4()), "platform": "threads", "handle": "me.t"}]}],
        published=[
            # Already drawn as d3: once only.
            {"id": "d3", "post_id": POST, "status": "published", "delivered_at": "2026-11-23T07:00:01Z",
             "permalink": "https://x.com/me/status/1", "connection_id": CID, "platform": "x"},
            {"id": "pub1", "post_id": PUB_POST, "status": "partial", "delivered_at": "2026-11-26T12:00:00Z",
             "text": "half a thread", "permalink": "https://x.com/me/status/2",
             "connection_id": CID, "platform": "x", "handle": "me"}])
    payload = P.build_payload("list_scheduled", body, {
        "status": "all", "include": ["drafts", "published"], "connection_id": CID,
        "since": "2026-11-23T00:00:00.000Z", "until": "2026-11-30T00:00:00.000Z", "limit": 100})

    slots = payload["items"]
    assert [s["id"] for s in slots] == ["d3", "d2", "d1", DRAFT, "d4", "pub1"]  # soonest first
    by = {s["id"]: s for s in slots}
    assert [by[i]["state"] for i in ("d3", "d2", "d1", DRAFT, "d4", "pub1")] == [
        "published", "failed", "scheduled", "draft", "reminder", "failed"]
    assert by["d2"]["error"] == "Bluesky refused the image."
    assert by["pub1"]["error"] == C.PARTIAL_ERROR
    assert by["d3"]["permalink"] == "https://x.com/me/status/1"
    assert by[DRAFT]["networks"] == ["x", "threads"] and by[DRAFT]["kind"] == "draft"
    assert by[DRAFT]["account"]["name"] == "Kiln Studio"  # the calendar's own account's face
    assert by["d1"]["parts"] == 3
    # The enrichment: the face, the first picture, the labels with a palette colour.
    assert by["d1"]["account"] == {"platform": "x", "handle": "me", "name": "Kiln Studio",
                                   "avatar_url": "https://pbs.twimg.com/profile_images/1/a.jpg"}
    assert by["d1"]["media"] == [{"url": PBS, "type": "image"}] and by["d1"]["media_count"] == 2
    assert by["d1"]["labels"] == [{"name": "Launch", "color": "spot"}, {"name": "Odd"}]
    assert by["d1"]["link"] == links.draft_url(POST)
    assert payload["tz"] == "Europe/Warsaw" and payload["week_starts_on"] == 1
    assert payload["account"]["name"] == "Kiln Studio"
    assert payload["args"]["include"] == ["drafts", "published"]
    for slot in slots:
        assert set(slot) <= set(C.SLOT_KEYS)
        assert set(slot.get("account", {})) <= set(C.ACCOUNT_KEYS)
        assert "connection_id" not in slot and "mode" not in slot
    assert P.find_forbidden(payload) == []
    assert "owner@example.com" not in json.dumps(payload)


def test_a_several_account_draft_wears_the_calendars_own_account(monkeypatch):
    _seams(monkeypatch, found={})
    other = str(uuid4())
    draft = {"id": DRAFT, "status": "draft", "text": "both", "event_date": "2026-11-24T14:00:00Z",
             "targets": [{"connection_id": other, "platform": "bluesky", "handle": "me.bsky.social"},
                         {"connection_id": CID, "platform": "x", "handle": "me"}]}
    slot = P.build_payload("list_scheduled", _body(items=[], drafts=[draft]), {})["items"][0]
    assert slot["account"] == {"platform": "x", "handle": "me"}
    assert slot["networks"] == ["x", "bluesky"]


def test_every_accounts_merged_list_draws_each_rows_own_account(monkeypatch):
    """2+ accounts, none named and no default — no envelope
    ``account``; each slot wears its own row's account."""
    _seams(monkeypatch, found={})
    other = str(uuid4())
    items = [_delivery(), _delivery(id="d2", post_id=str(uuid4()), connection_id=other,
                                    platform="bluesky", handle="me.bsky.social")]
    body = {"items": items, "has_more": False, "acting_as": {"postory": "owner@example.com"},
            "accounts": [{"connection_id": CID, "platform": "x", "handle": "me", "label": "@me · X"},
                         {"connection_id": other, "platform": "bluesky", "handle": "me.bsky.social",
                          "label": "@me.bsky.social · Bluesky"}]}
    payload = P.build_payload("list_scheduled", body, {})
    assert [s["account"] for s in payload["items"]] == [
        {"platform": "x", "handle": "me"}, {"platform": "bluesky", "handle": "me.bsky.social"}]
    assert payload["account"] == {}
    assert P.find_forbidden(payload) == []


def test_the_read_is_one_batch_for_the_callers_own_ids(monkeypatch):
    calls: list = []
    _seams(monkeypatch, calls=calls)
    items = [_delivery(id=f"d{i}", post_id=str(uuid4()), connection_id=CID) for i in range(30)]
    items.append(_delivery(id="bad", post_id="not-a-uuid", connection_id="../etc"))
    P.build_payload("list_scheduled", _body(items=items), {})
    assert len(calls) == 1
    caller, connection_ids, post_ids = calls[0]
    assert caller == UUID(int=7)
    assert connection_ids == [UUID(CID)]  # validated ids only, deduped
    assert len(post_ids) == 30 and all(isinstance(p, UUID) for p in post_ids)


def test_a_failed_read_or_no_caller_leaves_the_tools_names(monkeypatch):
    def boom(*a):
        raise RuntimeError("db down")

    monkeypatch.setattr(C, "_caller_id", lambda user_id: UUID(int=7))
    monkeypatch.setattr(C, "_lookup", boom)
    payload = P.build_payload("list_scheduled", _body(), {})
    slot = payload["items"][0]
    assert slot["account"] == {"platform": "x", "handle": "me"}
    assert slot["labels"] == [{"name": "Launch"}] and "media" not in slot and "tz" not in payload

    monkeypatch.setattr(C, "_caller_id", lambda user_id: None)
    assert P.build_payload("list_scheduled", _body(), {})["items"][0]["account"] == {
        "platform": "x", "handle": "me"}


def test_a_picture_or_avatar_off_the_card_csp_is_dropped(monkeypatch):
    found = _found(media={UUID(POST): (1, "http://localhost:9000/bucket/a.jpg", "image")})
    found["accounts"][UUID(CID)].platform_avatar_url = "https://evil.example.com/a.jpg"
    _seams(monkeypatch, found=found)
    slot = P.build_payload("list_scheduled", _body(), {})["items"][0]
    assert "media" not in slot and slot["media_count"] == 1
    assert "avatar_url" not in slot["account"]
    # A video draws its tile, never a URL.
    _seams(monkeypatch, found=_found(media={UUID(POST): (1, "https://pbs.twimg.com/v.mp4", "video")}))
    assert P.build_payload("list_scheduled", _body(), {})["items"][0]["media"] == [{"type": "video"}]


def test_a_page_is_capped_and_a_cut_one_keeps_no_cursor(monkeypatch):
    _seams(monkeypatch, found={})
    # Each its own post: one post's rows at one time are one chip.
    items = [_delivery(id=f"d{i:03}", post_id=str(uuid4()), scheduled_at=f"2026-11-24T09:{i % 60:02}:00Z")
             for i in range(C.MAX_SLOTS + 5)]
    payload = P.build_payload("list_scheduled", _body(items=items, next_cursor="c" * 20), {})
    assert len(payload["items"]) == C.MAX_SLOTS and payload["has_more"] is True
    assert "next_cursor" not in payload
    whole = P.build_payload("list_scheduled", _body(has_more=True, next_cursor="c" * 20), {})
    assert whole["next_cursor"] == "c" * 20 and whole["has_more"] is True
    assert "next_cursor" not in P.build_payload("list_scheduled", _body(next_cursor="c" * 1001), {})
    # Drafts or published left unread also say there is more.
    assert P.build_payload("list_scheduled", _body(drafts_has_more=True), {})["has_more"] is True


def test_an_empty_week_is_a_card_not_nothing(monkeypatch):
    _seams(monkeypatch, found={})
    payload = P.build_payload("list_scheduled", _body(items=[], period={
        "since": "2026-11-23T00:00:00Z", "until": "2026-11-30T00:00:00Z"}), {"status": "all"})
    assert payload["items"] == [] and payload["has_more"] is False
    assert payload["period"] == {"since": "2026-11-23T00:00:00Z", "until": "2026-11-30T00:00:00Z"}


def test_the_week_arrows_replay_include_and_tag_and_never_the_cursor():
    args = _args("list_scheduled", {
        "status": "all", "include": ["drafts", "published"], "tag": "Launch", "connection_id": CID,
        "since": "2026-11-23", "until": "2026-11-30", "limit": 100, "cursor": "c"})
    assert args == {"status": "all", "include": ["drafts", "published"], "tag": "Launch",
                    "connection_id": CID, "since": "2026-11-23", "until": "2026-11-30", "limit": 100}
    # A list past the tool's own size, an item that is not a string or too
    # long, or an empty list is dropped whole.
    assert "include" not in _args("list_scheduled", {"include": ["drafts", "published", "drafts"]})
    assert "include" not in _args("list_scheduled", {"include": ["drafts", 1]})
    assert "include" not in _args("list_scheduled", {"include": ["x" * (ARG_ITEM_MAX_LEN + 1)]})
    assert "include" not in _args("list_scheduled", {"include": []})
    assert "tag" not in _args("list_scheduled", {"tag": "x" * 41})


def test_the_bridge_caps_a_replayed_list_item_as_python_does():
    # ARG_KEYS / ARG_MAX_LEN parity is test_widget_templates_lint's; the item cap here.
    bridge = (Path(C.__file__).parent / "templates" / "_bridge.js").read_text()
    assert f"var ARG_ITEM_MAX_LEN = {ARG_ITEM_MAX_LEN};" in bridge
    assert ARG_KEYS["list_scheduled"][-2:] == ("tag", "include") and ARG_MAX_LEN["list_scheduled"]["include"] == 2


def _dated(*whens: str) -> list[dict]:
    return [{"id": f"s{i}", "when": w} for i, w in enumerate(whens)]


def test_a_month_opens_on_its_first_posts_week_not_an_empty_one(monkeypatch):
    # Since Dec 1 until Dec 31 opened on Nov 30–Dec 6, "Nothing
    # planned", while both drafts were in the Dec 7 week.
    now = datetime(2026, 11, 19, 12, tzinfo=timezone.utc)
    month = {"since": "2026-12-01", "until": "2026-12-31"}
    two = _dated("2026-12-08T09:00:00Z", "2026-12-10T15:00:00Z")
    assert C._open_week(two, month, "Europe/Warsaw", now) == "2026-12-07"
    # Today's week inside the range and holding a post: today's week.
    nov = {"since": "2026-11-01T00:00:00Z", "until": "2026-12-01T00:00:00Z"}
    assert C._open_week(_dated("2026-11-03T09:00:00Z", "2026-11-20T09:00:00Z"), nov, "UTC", now) == "2026-11-16"
    # Today's week empty: the range's first post's week.
    assert C._open_week(_dated("2026-11-03T09:00:00Z", "2026-11-27T09:00:00Z"), nov, "UTC", now) == "2026-11-02"
    # On the user's clock: 23:30Z on Sunday Dec 6 is Monday Dec 7 in Warsaw.
    assert C._open_week(_dated("2026-12-06T23:30:00Z"), month, "Europe/Warsaw", now) == "2026-12-07"
    assert C._open_week(_dated("2026-12-06T23:30:00Z"), month, "UTC", now) == "2026-11-30"
    # A post outside the range is not a reason to open there.
    assert C._open_week(_dated("2026-11-20T09:00:00Z"), month, "UTC", now) is None
    # "The next 7 days" from a Saturday is two weeks of the card: Monday's post's week.
    days7 = {"since": "2026-11-21", "until": "2026-11-27"}
    assert C._open_week(_dated("2026-11-23T09:00:00Z"), days7, "UTC", now) == "2026-11-23"
    # One card week, no posts, no range or a broken zone: the card's own rule.
    week = {"since": "2026-12-01T00:00:00Z", "until": "2026-12-08T00:00:00Z"}
    assert C._open_week(two, week, "UTC", now) is None
    assert C._open_week([], month, "UTC", now) is None
    assert C._open_week(two, {}, "UTC", now) is None
    assert C._open_week(two, month, "Not/AZone", now) == "2026-12-07"


def test_the_payload_names_the_week_to_open(monkeypatch):
    _seams(monkeypatch, found={"tz": "Europe/Warsaw"})
    drafts = [{"id": DRAFT, "status": "draft", "text": "winter", "event_date": "2026-12-08T09:00:00Z",
               "target": {"connection_id": CID, "platform": "x", "handle": "me"}}]
    body = _body(items=[], drafts=drafts, period={"since": "2026-12-01", "until": "2026-12-31"})
    payload = P.build_payload("list_scheduled", body, {"since": "2026-12-01", "until": "2026-12-31"})
    assert payload["open_week"] == "2026-12-07"
    one_week = _body(items=[], drafts=drafts, period={"since": "2026-12-07", "until": "2026-12-13"})
    assert "open_week" not in P.build_payload("list_scheduled", one_week, {})


def test_an_empty_range_carries_the_next_posts_time_to_jump_to(monkeypatch):
    _seams(monkeypatch)
    asked = {"since": "2026-12-01", "until": "2026-12-07"}
    body = _body(items=[], period=asked, next_post_at="2026-12-20T09:00:00Z")
    assert P.build_payload("list_scheduled", body, asked)["next_post_at"] == "2026-12-20T09:00:00Z"
    assert "next_post_at" not in P.build_payload("list_scheduled", {**body, "items": [_delivery()]}, asked)


# --------------------------------------------------------------------------- #
# one chip per post and time, as the app's week (calendarGroups.ts)
# --------------------------------------------------------------------------- #
def _three(**by_platform) -> list[dict]:
    """One post to X, LinkedIn and Bluesky at one time (listed out of registry order)."""
    rows = []
    for i, (platform, handle) in enumerate((("linkedin", "Kiln Studio"), ("bluesky", "kiln.bsky.social"), ("x", "me"))):
        rows.append(_delivery(id=f"d{i}", platform=platform, handle=handle, connection_id=str(uuid4()),
                              **by_platform.get(platform, {})))
    return rows


def test_a_posts_deliveries_at_one_time_are_one_slot(monkeypatch):
    _seams(monkeypatch)
    payload = P.build_payload("list_scheduled", _body(items=_three()), {})
    [slot] = payload["items"]
    assert slot["deliveries"] == 3 and slot["state"] == "scheduled"
    assert [a["platform"] for a in slot["accounts"]] == ["x", "bluesky", "linkedin"]  # the registry's order
    assert slot["account"]["platform"] == "x" and slot["networks"] == ["x", "bluesky", "linkedin"]
    assert slot["text"] == "queued" and slot["link"] == links.draft_url(POST)
    assert "connection_id" not in json.dumps(payload)
    for account in slot["accounts"]:
        assert set(account) <= set(C.ACCOUNT_KEYS)


def test_a_failure_never_hides_behind_its_siblings(monkeypatch):
    _seams(monkeypatch)
    rows = _three(bluesky={"status": "failed", "last_error": "Bluesky refused the image."},
                  x={"status": "published", "permalink": "https://x.com/me/status/1"})
    [slot] = P.build_payload("list_scheduled", _body(items=rows), {})["items"]
    assert slot["state"] == "failed" and slot["error"] == "Bluesky refused the image."
    cancelled = _three(**{p: {"status": "cancelled"} for p in ("x", "bluesky", "linkedin")})
    [slot] = P.build_payload("list_scheduled", _body(items=cancelled), {})["items"]
    assert slot["state"] == "cancelled"
    mixed = _three(x={"status": "cancelled"}, bluesky={"status": "skipped"}, linkedin={"status": "cancelled"})
    [slot] = P.build_payload("list_scheduled", _body(items=mixed), {})["items"]
    assert slot["state"] == "skipped"


def test_a_superseded_failure_is_grey_posted_later_and_never_a_groups_worst(monkeypatch):
    """A failure the account got later is the app's grey
    "posted later" (``cardStatus.ts`` ``superseded``), with no error line; a
    group keeps a live failure, or what went out, before it."""
    _seams(monkeypatch)
    gone = _delivery(id="d9", status="failed", superseded=True, last_error="Reconnect the account.")
    [slot] = P.build_payload("list_scheduled", _body(items=[gone]), {})["items"]
    assert slot["state"] == "superseded" and slot.get("error") is None
    live = _delivery(id="d8", status="failed", last_error="Reconnect the account.")
    [slot] = P.build_payload("list_scheduled", _body(items=[live]), {})["items"]
    assert slot["state"] == "failed" and slot["error"] == "Reconnect the account."
    rows = _three(x={"status": "failed", "superseded": True, "last_error": "old"},
                  bluesky={"status": "failed", "last_error": "Bluesky refused the image."})
    [slot] = P.build_payload("list_scheduled", _body(items=rows), {})["items"]
    assert slot["state"] == "failed" and slot["error"] == "Bluesky refused the image."
    rows = _three(x={"status": "failed", "superseded": True}, bluesky={"status": "cancelled"},
                  linkedin={"status": "cancelled"})
    [slot] = P.build_payload("list_scheduled", _body(items=rows), {})["items"]
    assert slot["state"] == "superseded"
    html = (Path(C.__file__).parent / "templates" / "calendar.html").read_text()
    # The card and its raw mode draw it the same way, with the app's word and hint.
    assert 'superseded: "Posted later"' in html and '"Failed, then posted later on this account"' in html
    assert 'if (st === "failed" && kind === "delivery" && row.superseded === true) st = "superseded";' in html
    assert ".cal-cap-superseded" in html


def test_another_time_another_post_or_a_draft_stays_its_own_slot(monkeypatch):
    _seams(monkeypatch)
    other_post = str(uuid4())
    rows = _three() + [
        _delivery(id="later", scheduled_at="2026-11-24T10:00:00Z", connection_id=str(uuid4())),
        _delivery(id="other", post_id=other_post, connection_id=str(uuid4())),
    ]
    drafts = [{"id": DRAFT, "text": "a draft", "event_date": "2026-11-24T09:00:00Z", "status": "draft"}]
    payload = P.build_payload("list_scheduled", _body(items=rows, drafts=drafts), {"include": ["drafts"]})
    by_id = {s["id"]: s for s in payload["items"]}
    # The group keeps its first account's row (X, the registry's first).
    assert set(by_id) == {"d2", "later", "other", DRAFT}
    assert by_id["d2"]["deliveries"] == 3
    for one in ("later", "other", DRAFT):
        assert "deliveries" not in by_id[one] and "accounts" not in by_id[one]


def test_the_chip_stacks_a_groups_accounts_and_counts_posts_and_deliveries():
    card = (Path(C.__file__).parent / "templates" / "calendar.html").read_text()
    assert "list.slice(0, 3).forEach" in card and "cal-stack" in card
    assert '" (" + sent + " deliveries)"' in card


# --------------------------------------------------------------------------- #
# (A): a draft dated only by its creation shows its day, no time
# --------------------------------------------------------------------------- #
def _draft_week(planned):
    found = _found(planned={UUID(DRAFT): planned} if planned is not None else {})
    body = _body(items=[], drafts=[{"id": DRAFT, "status": "draft", "text": "an idea",
                                    "event_date": "2026-11-24T07:59:12Z"}])
    return found, body


def test_a_draft_with_no_planned_day_is_undated(monkeypatch):
    for planned, undated in ((False, True), (True, False), (None, False)):
        found, body = _draft_week(planned)
        _seams(monkeypatch, found=found)
        [slot] = P.build_payload("list_scheduled", body, {"include": ["drafts"]})["items"]
        # Still on its day (the app's week puts it there too), never a fake slot time.
        assert slot["when"] == "2026-11-24T07:59:12Z" and slot["kind"] == "draft"
        assert slot.get("undated", False) is undated, planned


def test_the_calendar_drops_an_undated_drafts_time():
    html = (Path(C.__file__).parent / "templates" / "calendar.html").read_text()
    assert "var t = slot.undated ? null : msOf(slot);" in html
    assert 'slot.undated ? { time: "", meridiem: "" } : clock(t)' in html


@pytest.mark.db
def test_lookup_reads_whether_a_drafts_day_was_planned(db):
    from datetime import timedelta

    from tests.factories import make_post, make_user, make_x_connection

    user = make_user(db)
    x = make_x_connection(db, user, platform_username="me_x")
    created = datetime.now(timezone.utc).replace(microsecond=0)
    fresh = make_post(db, user, social_connection_id=x.id, status="draft", created_at=created, event_date=created)
    chosen = make_post(db, user, social_connection_id=x.id, status="draft", created_at=created,
                       event_date=created + timedelta(days=3))
    other = make_user(db)
    theirs = make_post(db, other, status="draft", created_at=created, event_date=created + timedelta(days=3))
    db.flush()
    found = C._lookup(user.id, [], [fresh.id, chosen.id, theirs.id])
    # One rule with the post cards (post_card_facts.planned_date); another user's post reads nothing.
    assert found["planned"] == {fresh.id: False, chosen.id: True}


# --------------------------------------------------------------------------- #
# (B): one post's deliveries split by "Load more" join one chip
# --------------------------------------------------------------------------- #
def test_load_more_regroups_a_split_post_into_its_chip():
    html = (Path(C.__file__).parent / "templates" / "calendar.html").read_text()
    assert "pool = regroup(pool, slotsOf(p));" in html and "pool.concat(slotsOf(p))" not in html
    # The server's key and order: post and time, deliveries only; worst state first.
    assert 's.kind === "delivery" && s.post_id && t !== null ? s.post_id + "|" + t : null' in html
    assert 'var WORST_FIRST = ["failed", "publishing", "scheduled", "reminder", "published", "superseded"];' in html
    assert list(C._WORST_FIRST) == ["failed", "publishing", "scheduled", "reminder", "published", "superseded"]
    assert "g.deliveries = rowsIn(a) + rowsIn(b);" in html and "K.netRank(x.platform) - K.netRank(y.platform)" in html
    assert "g.accounts = list.slice(0, 12);" in html and C.MAX_GROUP_ACCOUNTS == 12


def test_a_cancelled_row_draws_no_face_in_its_group(monkeypatch):
    """A post's live deliveries at one time stack their accounts; a
    cancelled one beside them adds none."""
    _seams(monkeypatch, found={})
    items = [_delivery(id="d1"),
             _delivery(id="d2", status="cancelled", connection_id=str(uuid4()), platform="threads", handle="me.t")]
    [slot] = P.build_payload("list_scheduled", _body(items=items), {"status": "all"})["items"]
    assert slot["state"] == "scheduled" and slot.get("networks") is None
    assert [a["platform"] for a in slot.get("accounts", [slot["account"]])] == ["x"]
    html = (Path(C.__file__).parent / "templates" / "calendar.html").read_text()
    assert 'var sides = dead(a) && !dead(b) ? [b] : (dead(b) && !dead(a) ? [a] : [a, b]);' in html
