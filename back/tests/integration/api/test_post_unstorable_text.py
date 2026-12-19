"""A lone surrogate in a post's text over HTTP: 422, no row; an emoji sent as
its escaped surrogate pair is stored as the emoji."""

from app.models.post import Post


def _send(client, method, url, raw_json, token):
    return client.request(
        method, url, content=raw_json.encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )


def test_create_with_a_lone_surrogate_is_422_and_writes_nothing(client, user_token, test_user, db):
    resp = _send(client, "POST", "/api/posts", '{"content": "a\\ud800b"}', user_token)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"][0]["type"] == "unstorable_text"
    assert db.query(Post).filter(Post.user_id == test_user.id).count() == 0


def test_update_with_a_lone_surrogate_in_a_part_is_422(client, user_token):
    created = _send(client, "POST", "/api/posts", '{"content": "kept"}', user_token).json()
    resp = _send(
        client, "PUT", f"/api/posts/{created['id']}",
        '{"content": "kept", "parts": [{"content": "kept"}, {"content": "x\\udc00"}]}', user_token,
    )
    assert resp.status_code == 422, resp.text
    again = client.get(f"/api/posts/{created['id']}", headers={"Authorization": f"Bearer {user_token}"}).json()
    assert again["content"] == "kept"
    assert again["segments"] == []


def test_an_escaped_emoji_is_stored_as_the_emoji(client, user_token):
    resp = _send(client, "POST", "/api/posts", '{"content": "hi \\ud83d\\ude00"}', user_token)
    assert resp.status_code == 201, resp.text
    again = client.get(f"/api/posts/{resp.json()['id']}", headers={"Authorization": f"Bearer {user_token}"}).json()
    assert again["content"] == "hi 😀"
