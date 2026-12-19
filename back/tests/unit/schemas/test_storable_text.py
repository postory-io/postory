"""``StorableTextModel``: a lone surrogate or a NUL anywhere in a post's text
is a 422 ``unstorable_text``; a surrogate pair (an emoji) is kept."""

import json

import pytest
from pydantic import BaseModel, ValidationError

from app.schemas.post import CreatePostRequest, UpdatePostRequest
from app.schemas.storable_text import UNSTORABLE_TEXT, unstorable_path

ACCOUNT = "00000107-0000-4000-8000-000000000107"  # fixed: it is in test names, and xdist workers must agree
LONE = json.loads('"a\\ud800b"')
EMOJI = json.loads('"\\ud83d\\ude00"')


def test_an_unconstrained_str_alone_lets_a_lone_surrogate_through():
    # The defect's mechanism: without the check the text reaches the DB write.
    class Plain(BaseModel):
        content: str

    assert Plain(content=LONE).content == LONE


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"content": LONE}, "content"),
        ({"content": "a", "parts": [{"content": "a"}, {"content": LONE}]}, "parts.1.content"),
        ({"content": "a", "connection_content_overrides": {ACCOUNT: LONE}}, f"connection_content_overrides.{ACCOUNT}"),
        (
            {"content": "a", "connection_parts_overrides": {ACCOUNT: [{"content": LONE}]}},
            f"connection_parts_overrides.{ACCOUNT}.0.content",
        ),
        ({"content": "a", "connection_comment_overrides": {ACCOUNT: LONE}}, f"connection_comment_overrides.{ACCOUNT}"),
        (
            {"content": "a", "connection_platform_settings": {ACCOUNT: {"title": LONE}}},
            f"connection_platform_settings.{ACCOUNT}.title",
        ),
        ({"content": "a\x00b"}, "content"),
    ],
)
@pytest.mark.parametrize("model", [CreatePostRequest, UpdatePostRequest])
def test_unstorable_text_is_refused_with_its_field(model, body, field):
    with pytest.raises(ValidationError) as caught:
        model.model_validate(body)
    (error,) = caught.value.errors()
    assert error["type"] == UNSTORABLE_TEXT
    assert error["ctx"] == {"field": field}


@pytest.mark.parametrize("model", [CreatePostRequest, UpdatePostRequest])
def test_first_comment_lone_surrogate_is_refused(model):
    # Constrained (max_length): pydantic's own ``string_unicode`` refuses it first.
    with pytest.raises(ValidationError):
        model.model_validate({"content": "a", "first_comment": LONE})


@pytest.mark.parametrize("model", [CreatePostRequest, UpdatePostRequest])
def test_a_surrogate_pair_is_one_code_point_and_kept(model):
    body = {"content": f"hi {EMOJI}", "parts": [{"content": EMOJI}], "first_comment": EMOJI}
    parsed = model.model_validate(body)
    assert parsed.content == "hi 😀"
    assert parsed.parts[0].content == "😀"


def test_a_dict_key_is_checked():
    assert unstorable_path({LONE: "x"}) == (LONE,)
    assert unstorable_path({"ok": ["fine", {"deep": LONE}]}) == ("ok", 1, "deep")
    assert unstorable_path({"ok": ["fine", 3, None]}) is None
