"""A stale tab's save never overwrites a newer copy.

``PUT /api/posts/{id}`` takes ``expect_edit_version`` — the post's
``edit_version`` as the caller read it — and refuses (409 ``post_changed``) a
save edited from an older copy. The fingerprint covers what a save writes, so a
schedule, a status move or a date move in the same tab never refuses its next
save; without the field the save goes through as before (MCP, the API).
"""

import uuid

import pytest

from app.models.post import Post
from tests.test_scheduled_delivery_plan import (  # noqa: F401  (fixtures)
    _future,
    _headers,
    connections,
    test_user,
    user_token,
)


@pytest.fixture(autouse=True)
def _no_token_probe(monkeypatch):
    async def _live(db, connections):
        return None

    monkeypatch.setattr("app.services.schedule_token_check._verify_live", _live)


@pytest.fixture()
def draft(db, test_user, connections) -> Post:
    post = Post(
        id=uuid.uuid4(),
        user_id=test_user.id,
        content="first copy",
        status="draft",
        social_connection_id=connections[0].id,
        event_date=_future(5),
    )
    db.add(post)
    db.commit()
    return post


def _read(client, token, post_id) -> dict:
    resp = client.get(f"/api/posts/{post_id}", headers=_headers(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _save(client, token, post_id, **body):
    return client.put(f"/api/posts/{post_id}", headers=_headers(token), json=body)


def test_the_stale_tab_is_refused_and_the_newer_copy_kept(client, db, user_token, draft):
    seen = _read(client, user_token, draft.id)["edit_version"]
    assert seen

    tab_a = _save(client, user_token, draft.id, content="tab A copy", expect_edit_version=seen)
    assert tab_a.status_code == 200, tab_a.text
    assert tab_a.json()["edit_version"] != seen

    tab_b = _save(client, user_token, draft.id, content="tab B stale copy", expect_edit_version=seen)
    assert tab_b.status_code == 409, tab_b.text
    assert tab_b.json()["code"] == "post_changed"
    assert _read(client, user_token, draft.id)["content"] == "tab A copy"


def test_saves_in_a_row_carry_the_version_each_response_returns(client, db, user_token, draft):
    version = _read(client, user_token, draft.id)["edit_version"]
    for text in ("one", "two", "three"):
        resp = _save(client, user_token, draft.id, content=text, expect_edit_version=version)
        assert resp.status_code == 200, resp.text
        version = resp.json()["edit_version"]
        # The response's version is the stored one: a fresh read agrees.
        assert _read(client, user_token, draft.id)["edit_version"] == version


def test_a_schedule_or_date_move_does_not_refuse_the_same_tabs_next_save(
    client, db, user_token, draft, connections
):
    seen = _read(client, user_token, draft.id)["edit_version"]
    moved = _save(client, user_token, draft.id, event_date=_future(8).isoformat())
    assert moved.status_code == 200, moved.text
    plan = client.put(
        f"/api/v1/scheduled-posts/plans/{draft.id}",
        headers=_headers(user_token),
        json={
            "create": [{
                "social_connection_id": str(connections[0].id),
                "scheduled_at": _future(6).isoformat(),
                "mode": "reminder",
            }],
            "update": [],
            "remove_ids": [],
        },
    )
    assert plan.status_code in (200, 201), plan.text
    after = _read(client, user_token, draft.id)
    assert after["status"] == "scheduled"
    assert after["edit_version"] == seen

    resp = _save(client, user_token, draft.id, content="edited after scheduling", expect_edit_version=seen)
    assert resp.status_code == 200, resp.text


def test_a_change_to_a_version_or_comment_elsewhere_refuses_too(client, db, user_token, draft, connections):
    seen = _read(client, user_token, draft.id)["edit_version"]
    other = _save(client, user_token, draft.id, first_comment="added in another tab")
    assert other.status_code == 200, other.text

    resp = _save(client, user_token, draft.id, content="stale", expect_edit_version=seen)
    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "post_changed"


def test_a_save_without_the_field_goes_through_as_before(client, db, user_token, draft):
    _save(client, user_token, draft.id, content="changed elsewhere")
    resp = _save(client, user_token, draft.id, content="no precondition")
    assert resp.status_code == 200, resp.text
    assert resp.json()["content"] == "no precondition"
