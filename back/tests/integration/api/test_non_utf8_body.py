"""A non-UTF-8 body on a JSON route (a multipart binary file sent to it):
422 with the usual ``detail`` list, never 500."""

import pytest


def test_a_binary_multipart_body_on_a_json_route_is_422(client, user_token):
    auth = {"Authorization": f"Bearer {user_token}"}
    post = client.post("/api/posts", json={"content": "kept"}, headers=auth).json()
    resp = client.post(
        f"/api/posts/{post['id']}/media/upload",
        files={"file": ("x.bin", bytes(range(256)), "application/octet-stream")},
        headers=auth,
    )
    assert resp.status_code == 422, resp.text
    assert isinstance(resp.json()["detail"], list) and resp.json()["detail"]


def test_a_non_finite_number_in_a_json_body_is_422(client, user_token):
    """Python's json reads NaN/Infinity; the 422 echoes it as a string, never a
    500 whose traceback carries the other fields."""
    import json

    for literal in ("NaN", "Infinity", "-Infinity"):
        anon = client.post(
            "/api/auth/register",
            content=f'{{"email":{literal},"password":"password123"}}',
            headers={"content-type": "application/json"},
        )
        authed = client.post(
            "/api/posts",
            content=f'{{"content":{literal}}}',
            headers={"content-type": "application/json", "Authorization": f"Bearer {user_token}"},
        )
        for resp in (anon, authed):
            assert resp.status_code == 422, resp.text
            body = json.loads(resp.text, parse_constant=lambda c: pytest.fail(f"non-JSON constant {c}"))
            assert [e["input"] for e in body["detail"] if e["input"] == literal], body


def test_a_non_string_topic_tag_or_community_id_is_422(client, user_token):
    """A before-validator that strips must not .strip() a number: 422, never 500."""
    auth = {"content-type": "application/json", "Authorization": f"Bearer {user_token}"}
    post = client.post("/api/posts", json={"content": "kept"}, headers=auth).json()
    for literal in ("NaN", "Infinity", "5", "true"):
        bodies = [
            f'{{"content":"x","topic_tag":{literal}}}',
            f'{{"content":"x","community_id":{literal}}}',
            '{"content":"x","connection_platform_settings":{"00000000-0000-0000-0000-000000000001":'
            f'{{"community_id":{literal}}}}}}}',
        ]
        for body in bodies:
            for resp in (
                client.post("/api/posts", content=body, headers=auth),
                client.put(f"/api/posts/{post['id']}", content=body, headers=auth),
            ):
                assert resp.status_code == 422, (body, resp.text)
                assert isinstance(resp.json()["detail"], list)


def test_a_non_number_delay_is_422(client, user_token):
    """The delay before-validators compare a raw value with ints: a string or a
    list is a 422, never a TypeError's 500."""
    auth = {"content-type": "application/json", "Authorization": f"Bearer {user_token}"}
    post = client.post("/api/posts", json={"content": "kept"}, headers=auth).json()
    for literal in ('"60"', '[60]', '{}'):
        bodies = [
            f'{{"content":"x","first_comment":"c","first_comment_delay_seconds":{literal}}}',
            f'{{"content":"x","parts":[{{"content":"a"}},{{"content":"b","delay_seconds":{literal}}}]}}',
        ]
        for body in bodies:
            for resp in (
                client.post("/api/posts", content=body, headers=auth),
                client.put(f"/api/posts/{post['id']}", content=body, headers=auth),
            ):
                assert resp.status_code == 422, (body, resp.text)
                assert isinstance(resp.json()["detail"], list)


def test_a_non_iso_scheduled_at_is_422(client, user_token):
    """The scheduled_at before-validators read .tzinfo: a number, bool, list or
    object is a 422 on create, update and delivery plan, never a 500."""
    auth = {"content-type": "application/json", "Authorization": f"Bearer {user_token}"}
    post = client.post("/api/posts", json={"content": "kept"}, headers=auth).json()
    conn, row = "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
    for literal in ("NaN", "5", "true", "[]", "{}", '"x"'):
        entry = f'{{"social_connection_id":"{conn}","scheduled_at":{literal}}}'
        calls = [
            ("post", "/api/v1/scheduled-posts/", f'{{"post_id":"{post["id"]}","entries":[{entry}]}}'),
            ("patch", f"/api/v1/scheduled-posts/{row}", f'{{"scheduled_at":{literal}}}'),
            ("put", f"/api/v1/scheduled-posts/plans/{post['id']}", f'{{"create":[{entry}]}}'),
            (
                "put",
                f"/api/v1/scheduled-posts/plans/{post['id']}",
                f'{{"update":[{{"scheduled_post_id":"{row}","scheduled_at":{literal}}}]}}',
            ),
        ]
        for method, url, body in calls:
            resp = getattr(client, method)(url, content=body, headers=auth)
            assert resp.status_code == 422, (url, body, resp.text)
            assert isinstance(resp.json()["detail"], list)


def test_scheduled_at_keeps_its_naive_and_past_messages(client, user_token):
    """Beside the type check, the timezone and future checks still speak."""
    auth = {"Authorization": f"Bearer {user_token}"}
    post = client.post("/api/posts", json={"content": "kept"}, headers=auth).json()
    conn = "00000000-0000-0000-0000-000000000001"
    for when, msg in (
        ("2099-01-01T10:00:00", "must include timezone info"),
        ("2000-01-01T10:00:00+00:00", "must be in the future"),
    ):
        resp = client.post(
            "/api/v1/scheduled-posts/",
            json={"post_id": post["id"], "entries": [{"social_connection_id": conn, "scheduled_at": when}]},
            headers=auth,
        )
        assert resp.status_code == 422, resp.text
        assert msg in resp.text, resp.text
