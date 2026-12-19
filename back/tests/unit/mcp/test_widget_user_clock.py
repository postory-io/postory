"""One clock on every card: the USER's.

A user's walk showed a LinkedIn post at 08:00Z as "8:00" while its X and
Bluesky siblings read "10:00" for 09:00Z (Warsaw). The cards had no
per-account clock: every builder reads the user's saved zone
(``calendar_timezone.user_zone``) — the saved zone itself had been flipped to
UTC by a headless browser logged in as them. What these tests hold:

* every card payload carries the user's ``tz`` and that zone's country
  (``region``), whatever account a post is on — an account's own ``tz`` column
  (the analyzer's) never reaches a card, and a LinkedIn account has none;
* the cards format a time of day in ONE place (the bridge's
  ``clockParts``/``fmtTime``, the kit's ``K.fmtTime``), so the calendar's
  "10:00 AM" and the post card's "10:00" can no longer differ.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.mcp.user_time import region_of
from app.mcp.widgets import payload_common
from app.mcp.widgets import payloads as P
from app.mcp.widgets import payloads_post_cards as PPC
from app.mcp.widgets import post_card_facts
from tests.factories import make_post, make_scheduled_post, make_user, make_x_connection
from tests.factories.connections import make_linkedin_connection
from tests.unit.mcp._caller import as_caller

TEMPLATES = Path(PPC.__file__).parent / "templates"


def test_a_zone_names_its_country():
    assert region_of("Europe/Warsaw") == "PL"
    assert region_of("America/New_York") == "US"
    assert region_of("Europe/Kyiv") == "UA"
    # Browsers still report the old link name.
    assert region_of("Europe/Kiev") == "UA"
    assert region_of("UTC") is None and region_of("Etc/GMT+1") is None
    assert region_of(None) is None and region_of("Not/AZone") is None


def test_stamp_clock_adds_the_zones_country_and_keeps_a_builders_zone(monkeypatch):
    called = []
    monkeypatch.setattr(payload_common, "caller_tz", lambda user_id=None: called.append(1) or "America/New_York")
    stamped = payload_common.stamp_clock({"widget": "post_cards", "tz": "Europe/Warsaw"})
    assert stamped["tz"] == "Europe/Warsaw" and stamped["region"] == "PL" and not called
    other = payload_common.stamp_clock({"widget": "posts"})
    assert other["tz"] == "America/New_York" and other["region"] == "US"
    period = payload_common.stamp_clock({"widget": "performance", "period": {"tz": "Europe/Kyiv"}})
    assert period["tz"] == "Europe/Kyiv" and period["region"] == "UA"
    utc = payload_common.stamp_clock({"widget": "posts", "tz": "UTC"})
    assert utc["tz"] == "UTC" and "region" not in utc


def test_no_caller_no_clock():
    """A test or the harness's fixtures: no caller, the card keeps the host's clock."""
    body = {"items": [], "has_more": False}
    payload = P.build_payload("list_posts", body, {})
    assert payload is not None and "tz" not in payload and "region" not in payload


@pytest.fixture
def warsaw_user(db, monkeypatch):
    user = make_user(db)
    user.calendar_preferences = {"tz": "Europe/Warsaw"}
    # The X account's own tz column (the analyzer's) says New York: a card never reads it.
    x = make_x_connection(db, user, platform_username="me_x", tz="America/New_York")
    linkedin = make_linkedin_connection(db, user, platform_username="Me On LinkedIn", tz=None)
    assert linkedin.tz is None
    db.flush()
    as_caller(monkeypatch, db, user)
    return user, x, linkedin


@pytest.mark.db
def test_a_linkedin_and_an_x_schedule_both_read_the_users_clock(db, warsaw_user):
    user, x, linkedin = warsaw_user
    at = datetime(2026, 11, 26, 8, 0, tzinfo=timezone.utc)
    cards = {}
    for conn in (linkedin, x):
        post = make_post(db, user, social_connection_id=conn.id, status="scheduled")
        sp = make_scheduled_post(db, user, post, conn, scheduled_at=at)
        db.flush()
        cards[conn.platform] = P.build_payload(
            "schedule_draft", {"post_id": str(post.id), "scheduled_post_id": str(sp.id)}, {}, user_id=user.id)
    for platform, card in cards.items():
        assert card["tz"] == "Europe/Warsaw" and card["region"] == "PL", platform
        [post] = card["posts"]
        assert datetime.fromisoformat(post["when"]) == at and post["networks"] == [platform]


@pytest.mark.db
def test_every_other_card_carries_the_users_clock_too(db, warsaw_user):
    """The posts, replies, media and performance cards are built without a
    row read of their own: the caller's saved zone is stamped on them."""
    payload = P.build_payload("list_posts", {"items": [], "has_more": False}, {})
    assert payload["tz"] == "Europe/Warsaw" and payload["region"] == "PL"


@pytest.mark.db
def test_a_user_with_no_saved_zone_reads_utc_on_every_account(db, monkeypatch):
    user = make_user(db)
    linkedin = make_linkedin_connection(db, user, platform_username="Me On LinkedIn", tz=None)
    post = make_post(db, user, social_connection_id=linkedin.id, status="draft")
    db.flush()
    as_caller(monkeypatch, db, user)
    card = P.build_payload("get_draft", {"draft": {"id": str(post.id)}}, {}, user_id=user.id)
    assert card["tz"] == "UTC" and "region" not in card
    assert post_card_facts.load_facts(user.id, [str(post.id)])["tz"] == "UTC"


# --------------------------------------------------------------------------- #
# One time format: only the bridge formats a time of day
# --------------------------------------------------------------------------- #
def _cards() -> dict[str, str]:
    return {p.name: p.read_text() for p in TEMPLATES.iterdir() if p.suffix in (".html", ".js")}


def test_only_the_bridge_formats_a_time_of_day():
    for name, text in _cards().items():
        if name == "_bridge.js":
            continue
        assert "dayPeriod" not in text, f"{name} splits a meridiem itself; use K.clockParts"
        assert "hour12" not in text, f"{name} decides 12/24 hours itself; the bridge does"
        assert not re.search(r'\+ ?":00"', text), f"{name} writes an hour itself; use K.fmtTime"
        # hourCycle only for the calendar's offset maths (offsetAt), never a label.
        for m in re.finditer(r"hourCycle", text):
            line = text[text.rfind("\n", 0, m.start()) + 1:text.find("\n", m.start())]
            assert name == "calendar.html" and "second:" in line, f"{name}: {line.strip()}"


def test_the_kit_and_the_calendar_use_the_one_formatter():
    kit = (TEMPLATES / "_kit.js").read_text()
    assert "B.fmtTime(d, zone)" in kit and "fmtTime: B.fmtTime" in kit
    calendar = (TEMPLATES / "calendar.html").read_text()
    assert "K.clockParts(ms, zone())" in calendar
    assert "K.fmtTime(" in (TEMPLATES / "performance.html").read_text()
    bridge = (TEMPLATES / "_bridge.js").read_text()
    assert "adoptClock(got.payload)" in bridge and '"-" + userRegion' in bridge


def test_every_card_inlines_the_bridge_and_the_kit():
    for name, text in _cards().items():
        if name.endswith(".html"):
            assert "@inline _bridge.js" in text and "@inline _kit.js" in text, name
