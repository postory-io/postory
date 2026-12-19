"""A sheet skill's card survives the chat's GET (a Create location sheet was drawn, its card gone).

``image_draw`` stamps ``save_as`` with the sheet's Element category (``skill_defaults.SHEET_CATEGORIES``); the
card schema dropped every value it did not list, and ``attach_action_cards`` dropped the whole card with it.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.agents.shared.constants import ACTION_CARDS_LOG_KEY
from app.schemas.session import ChatMessage, MessageType
from app.services.sessions.action_cards import attach_action_cards
from app.services.skill_defaults import SHEET_CATEGORIES


@pytest.mark.parametrize("category", sorted(set(SHEET_CATEGORIES.values())))
def test_every_sheet_category_keeps_its_card_on_the_reply(category):
    stamp = datetime.now(timezone.utc) - timedelta(minutes=1)
    state = {ACTION_CARDS_LOG_KEY: [{"ts": stamp.timestamp(), "cards": [
        {"kind": "image", "prompt": "a sheet", "photo_n": 2, "save_as": category,
         "generation": {"id": "00000109-0000-4000-8000-000000000109", "status": "succeeded", "image_url": "http://x/y.jpg"}},
    ]}]}
    reply = ChatMessage(type=MessageType.agent, content="Here's your image", timestamp=stamp + timedelta(seconds=5))
    [message] = attach_action_cards([reply], state)
    assert message.cards and message.cards[0].save_as == category
