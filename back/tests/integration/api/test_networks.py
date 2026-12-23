"""`GET /api/networks` and the per-account network facts on `/api/accounts`.

The frontend holds no limit numbers: it reads the registry from this endpoint and
each account's ceiling from its connector. The X tier (280 free / 25,000 Premium,
Premium Basic included) is computed once, here.
"""

from __future__ import annotations

import pytest

from app.services.networks.registry import PROVIDERS, platforms
from tests.factories import (
    auth_headers,
    make_bluesky_connection,
    make_paid_user,
    make_threads_connection,
    make_user,
    make_x_connection,
)

pytestmark = pytest.mark.integration


def test_networks_requires_authentication(client):
    assert client.get("/api/networks").status_code == 401


def test_networks_serves_an_unverified_user(client, db):
    """The catalog is no account data: an X signup with a typed, not yet
    confirmed email reads it like anyone signed in."""
    user = make_user(db, is_email_verified=False)

    resp = client.get("/api/networks", headers=auth_headers(user))

    assert resp.status_code == 200
    assert {n["platform"] for n in resp.json()["networks"]} >= {"x", "threads", "bluesky"}


def test_networks_serves_every_provider_with_its_rules_and_schema(client, db):
    user = make_paid_user(db, plan="pro")

    resp = client.get("/api/networks", headers=auth_headers(user))

    assert resp.status_code == 200
    body = resp.json()
    by_platform = {n["platform"]: n for n in body["networks"]}
    # A pro user without preview access: the public networks only.
    assert list(by_platform) == [p for p in platforms() if PROVIDERS[p].release == "public"]
    assert by_platform["linkedin"]["paused"] is False  # LinkedIn Personal
    assert [p for p, n in by_platform.items() if not n["paused"]] == [
        "x", "threads", "bluesky", "linkedin", "instagram", "facebook", "tiktok", "youtube", "pinterest", "mastodon",
        "telegram", "discord",
    ]
    x = by_platform["x"]
    assert x["counting"] == "x_weighted"
    assert x["limits"] == {
        "base": PROVIDERS["x"].text.limit, "premium": PROVIDERS["x"].text.premium_limit, "links": None,
        "hashtags": PROVIDERS["x"].text.max_hashtags,
    }
    assert x["media"]["max_images"] == PROVIDERS["x"].media.max_images
    assert x["capabilities"]["reply_control"] == "available"
    assert by_platform["threads"]["limits"]["links"] == PROVIDERS["threads"].text.max_links
    # The settings JSON Schema each panel is generated from.
    assert set(x["settings_schema"]["properties"]) == {"community_id", "share_with_followers", "reply_settings"}
    assert set(by_platform["threads"]["settings_schema"]["properties"]) == {"topic_tag", "is_ghost", "reply_control"}
    assert set(by_platform["bluesky"]["settings_schema"]["properties"]) == {
        "reply_gate", "reply_allow", "allow_quotes",
    }
    assert body["writing_only_limits"] == {}  # Instagram and Facebook public since 2026-12-11


@pytest.mark.parametrize(
    ("verified_type", "subscription_type", "expected"),
    [
        # X told us it is free: 280 to write for and to publish.
        ("none", "None", {"limit": 280, "publish_limit": 280, "tier": "free"}),
        # Premium Basic has no checkmark: only its subscription says it is paid.
        (None, "Basic", {"limit": 25000, "publish_limit": 25000, "tier": "premium"}),
        ("blue", None, {"limit": 25000, "publish_limit": 25000, "tier": "premium"}),
        # Not read yet: written for at 280, refused only past 25,000.
        (None, None, {"limit": 280, "publish_limit": 25000, "tier": "unknown"}),
    ],
)
def test_accounts_carry_the_x_tier_text_limits(client, db, verified_type, subscription_type, expected):
    user = make_paid_user(db, plan="pro")
    conn = make_x_connection(db, user, verified_type=verified_type, subscription_type=subscription_type)

    resp = client.get("/api/accounts?include_paused=true", headers=auth_headers(user))

    assert resp.status_code == 200
    row = next(c for c in resp.json()["connectors"] if c["id"] == str(conn.id))
    assert row["text_limits"] == {**expected, "url_chars": None}
    assert row["capability_states"]["thread"] == "available"
    assert row["capability_states"]["reply_control"] == "available"


def test_accounts_carry_threads_and_bluesky_facts(client, db):
    user = make_paid_user(db, plan="pro")
    threads = make_threads_connection(db, user, reply_permission=False)
    bluesky = make_bluesky_connection(db, user)

    resp = client.get("/api/accounts?include_paused=true", headers=auth_headers(user))

    rows = {c["id"]: c for c in resp.json()["connectors"]}
    t = rows[str(threads.id)]
    assert t["text_limits"] == {"limit": 500, "publish_limit": 500, "tier": None, "url_chars": None}
    # A thread's later parts need threads_manage_replies: missing means reconnect.
    assert t["capability_states"]["thread"] == "needs_reconnect"
    assert t["capability_states"]["ghost"] == "available"
    b = rows[str(bluesky.id)]
    assert b["text_limits"] == {"limit": 300, "publish_limit": 300, "tier": None, "url_chars": None}
    assert b["capability_states"]["ghost"] == "unsupported"
