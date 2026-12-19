"""Every card opens a Postory page ("…")."""

from __future__ import annotations

import json

import pytest

from app.mcp import links
from app.mcp.widgets import WIDGETS, build, pages

ACCOUNT = "0a100000-0000-4000-8000-000000000001"
POST = "0a300000-0000-4000-8000-000000000001"


@pytest.mark.parametrize("name", sorted(WIDGETS))
def test_every_card_is_built_with_its_own_page(name):
    """A new card with no page fails here: give it a row in ``pages.HOME``."""
    home = pages.home(name)
    assert home and home["label"].startswith("Open ") and home["url"].startswith(links._base())
    assert f"var HOME = {json.dumps(home)};" in build.render(WIDGETS[name].template)


@pytest.mark.parametrize("payload, body, arguments, label, url", [
    ({"widget": "posts"}, {}, {"connection_id": ACCOUNT}, "Open posts", f"/accounts/{ACCOUNT}/data"),
    ({"widget": "received_replies"}, {}, {"connection_id": ACCOUNT}, "Open replies",
     f"/accounts/{ACCOUNT}/data?tab=received_replies"),
    ({"widget": "performance"}, {}, {"connection_id": ACCOUNT}, "Open analytics", f"/analytics?account={ACCOUNT}"),
    ({"widget": "voice", "mode": "connect"}, {}, None, "Open connectors", "/settings/connectors"),
    ({"widget": "post_cards", "mode": "published_list", "posts": []}, {}, None, "Open published", None),
])
def test_the_exact_page_where_the_answer_names_one(payload, body, arguments, label, url):
    page = pages.stamp_page(dict(payload), body, arguments)["page"]
    assert page["label"] == label and (url is None or page["url"] == links._base() + url)


def test_one_post_s_card_opens_that_post():
    link = links.draft_url(POST)
    card = pages.stamp_page({"widget": "post_cards", "posts": [{"state": "draft", "link": link}]}, {}, None)
    assert card["page"] == {"label": "Open draft", "url": link}


def test_several_accounts_or_a_bad_id_keep_the_card_s_own_page():
    many = {"accounts": [{"handle": "a"}, {"handle": "b"}]}
    assert "page" not in pages.stamp_page({"widget": "performance"}, many, {})
    assert "page" not in pages.stamp_page({"widget": "posts"}, {}, {"connection_id": "../../evil"})
