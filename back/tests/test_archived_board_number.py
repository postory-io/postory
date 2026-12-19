"""An ARCHIVED IN THIS CHAT line says the board number the card had ("was board post N").

"restore post 2" right after board post 2 was archived by the offer's click answered "I can't find an archived
post 2": the planner's line for the card carried no trace of the number the user knew it by. The card keeps its
0-based board place (``restore_index``); the line now shows it +1, and the planner maps a restore of "post N" to it.
"""

from __future__ import annotations

import pytest

from tests.factories import make_x_connection
from tests.factories.adk_sessions import make_session_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)


def _line(item: dict) -> str:
    from app.agents.graph.pipeline.schedule_targets import _calendar_block

    return next(line for line in _calendar_block([item], {}).splitlines() if line.startswith("[1]"))


def test_an_archived_line_names_the_board_post_it_was():
    from app.agents.graph.pipeline.schedule_more_ops import CHAT_ARCHIVED

    item = {"post_id": "c1", "kind": "archived", CHAT_ARCHIVED: True, "at": None, "preview": "Tea brewing",
            "connection_ids": [], "was_board_n": 2}
    line = _line(item)
    assert "ARCHIVED IN THIS CHAT" in line and "post_id=c1 (was board post 2):" in line
    assert "was board post" not in _line({k: v for k, v in item.items() if k != "was_board_n"})


@pytest.mark.integration
def test_each_archived_card_carries_its_board_number(db, user, fake_redis):
    from app.agents.graph.pipeline.schedule_more_ops import chat_archive_items
    from app.agents.tools.post_core import archive_posts_core

    x = make_x_connection(db, user)
    a, b, c = (make_session_post(post=t, social_connection_id=str(x.id)) for t in ("Roses", "Tea", "Bread"))
    state = {"posts": [a, b, c], "archived_posts": [], "_user_id": str(user.id)}
    archive_posts_core(state, [b["id"]])  # board post 2
    archive_posts_core(state, [a["id"]])  # then board post 1
    numbers = {i["post_id"]: i.get("was_board_n") for i in chat_archive_items(db, user, state)}
    assert numbers == {b["id"]: 2, a["id"]: 1}

    legacy = dict(state["archived_posts"][0])
    legacy.pop("restore_index")
    state["archived_posts"] = [legacy]
    [item] = chat_archive_items(db, user, state)
    assert "was_board_n" not in item
