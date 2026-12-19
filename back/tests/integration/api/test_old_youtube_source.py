"""A chat that holds an earlier reader's YouTube transcript opens with its stored text."""

from __future__ import annotations

import pytest

from tests.factories.adk_sessions import fake_adk, make_session_state  # noqa: F401  (fixture import)
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)

pytestmark = pytest.mark.integration

OLD = "Video title: Ten plugins\n\nthe old transcript"


def test_an_old_transcript_chat_opens_with_its_text(client, db, fake_adk, user, as_user, fake_redis):  # noqa: F811
    sid = fake_adk.seed(user.id, state=make_session_state(
        _user_id=str(user.id), _parsed_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", _parsed_content=OLD,
        _parsed_meta={"v": 2, "source_type": "youtube_transcript", "condensed": False, "original_length": 40,
                      "cleaned_length": 40},
    ))

    got = client.get(f"/api/sessions/{sid}", headers=as_user)

    assert got.status_code == 200
    assert got.json()["parsed_content"] == OLD
