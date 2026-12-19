"""A refused ``answer_replies`` line says why on the card.

The plan's refused line carries the preflight issues' own messages (capped,
the first three), ``reconnect`` when an issue's code is a reconnect code, and
the card's reconnect link is rebuilt from ``links`` — the answer's own
``reconnect_url`` and ``hint`` never pass. A refused line has no preview, so a
reply named by its link still shows whose it is; a bare id names no one.
"""

from __future__ import annotations

import json

from app.mcp import links
from app.mcp.widgets import payloads as P
from app.mcp.widgets.dev import fixtures_replies as fr
from app.mcp.widgets.payloads_replies import ERROR_KEYS, ISSUES_CAP


def _plan(body: dict) -> dict:
    return P.build_payload("answer_replies", body, {"items": [{"reply_id": "1"}]})


def test_a_dead_token_refusal_names_the_cause_and_where_to_reconnect():
    payload = _plan(fr.answer_reconnect_body())
    first, second = payload["lines"]
    assert set(first["error"]) <= set(ERROR_KEYS)
    assert first["error"]["issues"] == [{"code": "reconnect_required",
                                        "message": f"Reconnect @{fr.HANDLE} before publishing."}]
    assert first["error"]["reconnect"] is True
    assert payload["links"] == {"reconnect": links.accounts_url()}
    # The refusal's own link and hint stay with the model.
    dumped = json.dumps(payload)
    assert "reconnect_url" not in dumped and "hint" not in dumped
    # A link names its reply's author; a bare id does not.
    assert first["reply_to"] == {"author": "growthnerd"}
    assert "reply_to" not in second
    assert payload["will_send"] == 0 and payload["refused"] == 2


def test_only_a_reconnect_code_asks_for_a_reconnect():
    body = fr.answer_reconnect_body()
    for line in body["items"]:
        line["error"] = {**line["error"], "reconnect_url": "https://evil.example/accounts",
                         "issues": [{"code": "text_too_long", "message": "Part 1 is 312 characters; X allows 280."}]}
    payload = _plan(body)
    assert "links" not in payload
    assert all("reconnect" not in line["error"] for line in payload["lines"])
    assert payload["lines"][0]["error"]["issues"][0]["message"] == "Part 1 is 312 characters; X allows 280."


def test_issues_are_capped_and_a_foreign_link_names_no_author():
    body = fr.answer_reconnect_body()
    body["items"][0]["error"] = {**body["items"][0]["error"], "issues": [
        {"code": f"c{n}", "message": "m" * 2000} for n in range(ISSUES_CAP + 4)]}
    body["items"][0]["reply_to"] = "https://evil.example/growthnerd/status/1"
    body["items"][1]["reply_to"] = "https://bsky.app/profile/did:plc:abc/post/3k"
    line, other = _plan(body)["lines"]
    assert len(line["error"]["issues"]) == ISSUES_CAP
    assert all(len(i["message"]) <= 600 for i in line["error"]["issues"])
    assert "reply_to" not in line and "reply_to" not in other


def test_threads_and_bluesky_links_name_their_author():
    from app.mcp.widgets.payloads_replies import _ref_author

    assert _ref_author("https://www.threads.com/@maker.lab/post/DemoPost001") == "maker.lab"
    assert _ref_author("https://bsky.app/profile/Creator-Lab.bsky.social/post/3demo") == "creator-lab.bsky.social"
    assert _ref_author("https://x.com/i/status/1") is None
    assert _ref_author("1900881200440001") is None
