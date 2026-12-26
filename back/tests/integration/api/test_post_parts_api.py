"""The composer's part fields over the posts API:

* per-part ``delay_seconds``, ``first_comment`` (+ its delay) and an account's
  own ``comment_override`` — written, validated and read back;
* ``target_connection_ids`` — a draft saved for several accounts keeps every
  one, so reopening it selects them all (the old bug: only the primary came back);
* ``GET /api/posts/{id}/delivery-plan`` — ``effective_delivery_plan`` over HTTP;
* ``GET/PUT /api/accounts/{id}/publish-prefs`` — the account's finisher.
"""

import pytest

from app.models.post import Post
from app.services.post_plan import COMMENT_OVERRIDE_KEY
from app.services.post_variants import TARGET_KEY
from tests.factories import (
    make_bluesky_connection,
    make_linkedin_connection,
    make_threads_connection,
    make_user,
    make_x_connection,
)
from tests.factories.users import auth_headers

pytestmark = pytest.mark.usefixtures("no_paused_channels")  # several unpaid channels


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _thread_payload(**extra):
    return {
        "content": "hook",
        "parts": [
            {"content": "hook"},
            {"content": "second", "delay_seconds": 300},
            {"content": "third", "delay_seconds": 60},
        ],
        **extra,
    }


# ─── part delays and the first comment ──────────────────────────────────────


def test_create_and_read_part_delays_and_first_comment(client, user_token):
    resp = client.post(
        "/api/posts",
        json=_thread_payload(first_comment="  link in here  ", first_comment_delay_seconds=120),
        headers=_h(user_token),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert [s["delay_seconds"] for s in body["segments"]] == [300, 60]
    assert body["first_comment"] == "link in here"
    assert body["first_comment_delay_seconds"] == 120

    again = client.get(f"/api/posts/{body['id']}", headers=_h(user_token)).json()
    assert [s["delay_seconds"] for s in again["segments"]] == [300, 60]
    assert again["first_comment"] == "link in here"


def test_update_keeps_an_omitted_delay_and_clears_a_null_one(client, user_token):
    created = client.post("/api/posts", json=_thread_payload(), headers=_h(user_token)).json()
    seg2, seg3 = created["segments"]
    resp = client.put(
        f"/api/posts/{created['id']}",
        json={
            "content": "hook",
            "parts": [
                {"content": "hook"},
                # No delay key: a surface that never edits delays keeps it.
                {"id": seg2["id"], "content": "second, edited"},
                {"id": seg3["id"], "content": "third", "delay_seconds": None},
            ],
        },
        headers=_h(user_token),
    )
    assert resp.status_code == 200, resp.text
    assert [s["delay_seconds"] for s in resp.json()["segments"]] == [300, None]


def test_update_clears_the_first_comment(client, user_token):
    created = client.post(
        "/api/posts", json={"content": "one", "first_comment": "c"}, headers=_h(user_token)
    ).json()
    resp = client.put(
        f"/api/posts/{created['id']}",
        json={"first_comment": "", "first_comment_delay_seconds": 0},
        headers=_h(user_token),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["first_comment"] is None
    assert resp.json()["first_comment_delay_seconds"] is None


def test_a_delay_outside_one_minute_to_two_hours_is_refused(client, user_token):
    for delay in (30, 7201, -60):
        payload = {"content": "a", "parts": [{"content": "a"}, {"content": "b", "delay_seconds": delay}]}
        assert client.post("/api/posts", json=payload, headers=_h(user_token)).status_code == 422
        resp = client.post(
            "/api/posts",
            json={"content": "a", "first_comment": "c", "first_comment_delay_seconds": delay},
            headers=_h(user_token),
        )
        assert resp.status_code == 422


def test_comment_over_a_free_x_accounts_limit_is_refused_with_its_code(
    client, user_token, test_user, db
):
    x = make_x_connection(db, test_user, subscription_type="None", verified_type=None)
    resp = client.post(
        "/api/posts",
        json={"content": "a", "social_connection_id": str(x.id), "first_comment": "c" * 281},
        headers=_h(user_token),
    )
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == "first_comment_too_long"
    assert body["connection_id"] == str(x.id)
    assert body["limit"] == 280
    assert db.query(Post).filter(Post.user_id == test_user.id).count() == 0


def test_comment_override_is_checked_against_its_own_account(client, user_token, test_user, db):
    x = make_x_connection(db, test_user, subscription_type="Premium")
    bsky = make_bluesky_connection(db, test_user)
    long_comment = "c" * 400  # fine on X Premium, too long for Bluesky (300)
    ok = client.post(
        "/api/posts",
        json={
            "content": "a",
            "social_connection_id": str(x.id),
            "first_comment": long_comment,
            "target_connection_ids": [str(x.id), str(bsky.id)],
            "connection_comment_overrides": {str(bsky.id): "short one for bluesky"},
        },
        headers=_h(user_token),
    )
    assert ok.status_code == 201, ok.text
    entry = ok.json()["per_connection_settings"][str(bsky.id)]
    assert entry[COMMENT_OVERRIDE_KEY] == "short one for bluesky"

    refused = client.put(
        f"/api/posts/{ok.json()['id']}",
        json={"connection_comment_overrides": {str(bsky.id): None}},
        headers=_h(user_token),
    )
    # Without its own comment Bluesky inherits the 400-character one.
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "first_comment_too_long"
    assert refused.json()["platform"] == "bluesky"


def test_an_empty_override_means_no_comment_on_that_account(client, user_token, test_user, db):
    x = make_x_connection(db, test_user)
    threads = make_threads_connection(db, test_user)
    created = client.post(
        "/api/posts",
        json={
            "content": "a",
            "social_connection_id": str(x.id),
            "first_comment": "the comment",
            "target_connection_ids": [str(x.id), str(threads.id)],
            "connection_comment_overrides": {str(threads.id): ""},
        },
        headers=_h(user_token),
    ).json()
    plans = client.get(
        f"/api/posts/{created['id']}/delivery-plan", headers=_h(user_token)
    ).json()["plans"]
    kinds = {plan["platform"]: [part["kind"] for part in plan["parts"]] for plan in plans}
    assert kinds == {"x": ["thread", "comment"], "threads": ["thread"]}


# ─── multi-destination drafts ───────────────────────────────────────────────


def test_a_draft_for_three_accounts_reopens_with_all_three(client, user_token, test_user, db):
    x = make_x_connection(db, test_user)
    threads = make_threads_connection(db, test_user)
    bsky = make_bluesky_connection(db, test_user)
    created = client.post(
        "/api/posts",
        json={
            "content": "everywhere",
            "social_connection_id": str(x.id),
            "target_connection_ids": [str(x.id), str(threads.id), str(bsky.id)],
        },
        headers=_h(user_token),
    )
    assert created.status_code == 201, created.text
    reopened = client.get(f"/api/posts/{created.json()['id']}", headers=_h(user_token)).json()
    settings = reopened["per_connection_settings"]
    assert reopened["social_connection_id"] == str(x.id)
    assert settings[str(threads.id)][TARGET_KEY] is True
    assert settings[str(bsky.id)][TARGET_KEY] is True
    assert TARGET_KEY not in settings.get(str(x.id), {})


def test_deselecting_an_account_drops_its_marker_but_keeps_its_version(
    client, user_token, test_user, db
):
    x = make_x_connection(db, test_user)
    threads = make_threads_connection(db, test_user)
    bsky = make_bluesky_connection(db, test_user)
    created = client.post(
        "/api/posts",
        json={
            "content": "everywhere",
            "social_connection_id": str(x.id),
            "target_connection_ids": [str(x.id), str(threads.id), str(bsky.id)],
            "connection_content_overrides": {str(threads.id): "threads copy"},
        },
        headers=_h(user_token),
    ).json()
    resp = client.put(
        f"/api/posts/{created['id']}",
        json={"target_connection_ids": [str(x.id), str(bsky.id)]},
        headers=_h(user_token),
    )
    assert resp.status_code == 200, resp.text
    settings = resp.json()["per_connection_settings"]
    assert settings[str(bsky.id)][TARGET_KEY] is True
    assert TARGET_KEY not in settings[str(threads.id)]
    assert settings[str(threads.id)]["content_override"] == "threads copy"


def test_another_users_account_cannot_be_a_target(client, user_token, test_user, db):
    other = make_user(db)
    foreign = make_x_connection(db, other)
    resp = client.post(
        "/api/posts",
        json={"content": "a", "target_connection_ids": [str(foreign.id)]},
        headers=_h(user_token),
    )
    assert resp.status_code == 400


# ─── the delivery plan ──────────────────────────────────────────────────────


def test_delivery_plan_orders_parts_finisher_and_comment(client, user_token, test_user, db):
    x = make_x_connection(db, test_user)
    put = client.put(
        f"/api/accounts/{x.id}/publish-prefs",
        json={"finisher_enabled": True, "finisher_text": "Follow for more", "finisher_delay_seconds": 600},
        headers=_h(user_token),
    )
    assert put.status_code == 200, put.text
    created = client.post(
        "/api/posts",
        json=_thread_payload(
            social_connection_id=str(x.id), first_comment="the link", first_comment_delay_seconds=120,
        ),
        headers=_h(user_token),
    ).json()
    resp = client.get(
        f"/api/posts/{created['id']}/delivery-plan",
        params={"connection_id": str(x.id)},
        headers=_h(user_token),
    )
    assert resp.status_code == 200, resp.text
    (plan,) = resp.json()["plans"]
    assert plan["platform"] == "x"
    assert [(p["n"], p["kind"], p["delay_seconds"], p["reply_to"]) for p in plan["parts"]] == [
        (1, "thread", None, "previous"),
        (2, "thread", 300, "previous"),
        (3, "thread", 60, "previous"),
        (4, "finisher", 600, "previous"),
        (5, "comment", 120, "root"),
    ]
    assert plan["parts"][3]["text"] == "Follow for more"


def test_delivery_plan_is_owner_only(client, user_token, test_user, db):
    other = make_user(db)
    created = client.post("/api/posts", json={"content": "mine"}, headers=_h(user_token)).json()
    assert client.get(
        f"/api/posts/{created['id']}/delivery-plan", headers=auth_headers(other)
    ).status_code == 404
    foreign = make_x_connection(db, other)
    assert client.get(
        f"/api/posts/{created['id']}/delivery-plan",
        params={"connection_id": str(foreign.id)},
        headers=_h(user_token),
    ).status_code == 404


# ─── the finisher ───────────────────────────────────────────────────────────


def test_publish_prefs_default_then_saved(client, user_token, test_user, db):
    threads = make_threads_connection(db, test_user)
    got = client.get(f"/api/accounts/{threads.id}/publish-prefs", headers=_h(user_token)).json()
    assert got == {
        "connection_id": str(threads.id), "supported": True, "finisher_enabled": False,
        "finisher_text": None, "finisher_delay_seconds": None, "finisher_min_parts": 2, "last_settings": {},
    }
    saved = client.put(
        f"/api/accounts/{threads.id}/publish-prefs",
        json={"finisher_enabled": True, "finisher_text": " Thanks! ", "finisher_min_parts": 3},
        headers=_h(user_token),
    ).json()
    assert saved["finisher_text"] == "Thanks!"
    assert saved["finisher_min_parts"] == 3
    # A later change of one field leaves the others.
    off = client.put(
        f"/api/accounts/{threads.id}/publish-prefs",
        json={"finisher_enabled": False},
        headers=_h(user_token),
    ).json()
    assert off["finisher_enabled"] is False and off["finisher_text"] == "Thanks!"


def test_publish_prefs_validation(client, user_token, test_user, db):
    bsky = make_bluesky_connection(db, test_user)
    url = f"/api/accounts/{bsky.id}/publish-prefs"
    too_long = client.put(url, json={"finisher_text": "x" * 301}, headers=_h(user_token))
    assert too_long.status_code == 422 and too_long.json()["code"] == "finisher_too_long"
    no_text = client.put(url, json={"finisher_enabled": True}, headers=_h(user_token))
    assert no_text.status_code == 422 and no_text.json()["code"] == "finisher_text_required"
    assert client.put(url, json={"finisher_delay_seconds": 59}, headers=_h(user_token)).status_code == 422
    assert client.put(url, json={"finisher_min_parts": 0}, headers=_h(user_token)).status_code == 422

    linkedin = make_linkedin_connection(db, test_user)
    unsupported = client.put(
        f"/api/accounts/{linkedin.id}/publish-prefs",
        json={"finisher_text": "x"},
        headers=_h(user_token),
    )
    assert unsupported.status_code == 422 and unsupported.json()["code"] == "finisher_unsupported"


def test_publish_prefs_are_owner_only(client, test_user, db):
    other = make_user(db)
    x = make_x_connection(db, test_user)
    url = f"/api/accounts/{x.id}/publish-prefs"
    assert client.get(url, headers=auth_headers(other)).status_code == 404
    assert client.put(url, json={"finisher_text": "x"}, headers=auth_headers(other)).status_code == 404
