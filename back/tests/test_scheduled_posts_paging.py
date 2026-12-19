"""The scheduled list pages in one stable order (Codex I).

The calendar reads a window 500 rows at a time by offset. Rows at one instant
used to have no tie-breaker, so a page boundary between them could skip one
row and repeat another; ``(scheduled_at, id)`` keeps every row on exactly one
page.
"""

from tests.test_scheduled_delivery_plan import (  # noqa: F401  (fixtures)
    _future,
    _headers,
    _row,
    connections,
    test_post,
    test_user,
    user_token,
)


def test_rows_at_one_instant_page_once_each_in_id_order(
    client, db, user_token, test_user, test_post, connections
):
    at = _future(4)
    rows = [_row(db, test_user, test_post, connection, scheduled_at=at) for connection in connections]
    seen = []
    for offset in range(0, len(rows), 2):
        resp = client.get(
            "/api/v1/scheduled-posts",
            headers=_headers(user_token),
            params={"post_id": str(test_post.id), "limit": 2, "offset": offset},
        )
        assert resp.status_code == 200, resp.text
        seen += [r["id"] for r in resp.json()["scheduled_posts"]]
    assert seen == sorted(str(r.id) for r in rows)
