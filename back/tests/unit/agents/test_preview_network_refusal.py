"""A post on a preview network its owner may no longer use (a reviewer since
demoted) is refused as that, never as a post gone from the
calendar (S5-T3 H: Studio's Queue and Publish now said "no longer in your calendar")."""

from __future__ import annotations

import pytest

from app.agents.graph.schedule_finalize import result_line
from app.mcp.common import require_post_in_scope
from app.mcp.errors import McpFailure
from tests.factories import make_connection, make_post, make_user

#: Instagram put back in preview: public since Meta's approval.
pytestmark = pytest.mark.usefixtures("meta_preview")


@pytest.mark.parametrize("reviewer, code", [(False, "network_not_available"), (True, None)])
def test_a_draft_on_a_preview_network_names_the_network_not_a_missing_post(db, reviewer, code):
    user = make_user(db, is_app_reviewer=reviewer)
    conn = make_connection(db, user, platform="instagram", platform_username="shop")
    post = make_post(db, user, content="hi", social_connection_id=conn.id)
    db.commit()

    from app.services.networks.registry import act_for

    act_for(user)
    try:
        require_post_in_scope(post)
    except McpFailure as exc:
        assert exc.code == code
    else:
        assert code is None
    finally:
        act_for(None)


def test_the_chat_says_the_network_is_not_available_yet():
    r = {"op": "schedule_next_slot", "ok": False, "code": "network_not_available", "connection_ids": []}
    assert result_line({}, r, False) == "That network isn't available to your account yet."
    assert result_line({}, r, True) == "Ця мережа ще недоступна для вашого акаунта."
