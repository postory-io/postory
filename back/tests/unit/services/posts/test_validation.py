"""`validate_draft` — the report an agent gets instead of a 400.

Issues never block a save; they are reported so the model can fix the draft
before ``preflight_publish``. Warnings never block anything at all and never
affect ``ok``.

DB-free: the only query ``validate_draft`` makes is the uploaded-media lookup
(``uploaded_post_media``), so a stub session that answers
``query(...).filter(...).order_by(...).all()`` is the whole harness.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.services.posts.validation import validate_draft

CONNECTION_ID = "22222222-2222-2222-2222-222222222222"


class _Query:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def filter(self, *a, **k) -> "_Query":
        return self

    def order_by(self, *a, **k) -> "_Query":
        return self

    def all(self) -> list:
        return self._rows


class _Db:
    """Answers only the uploaded-media query; anything else is a test bug."""

    def __init__(self, media: list | None = None) -> None:
        self._media = list(media or [])

    def query(self, *a, **k) -> _Query:
        return _Query(self._media)


def _conn(platform: str = "x") -> SimpleNamespace:
    return SimpleNamespace(
        id=CONNECTION_ID,
        platform=platform,
        platform_username="acme",
        reply_permission=True,
    )


def _post(**kw) -> SimpleNamespace:
    base = dict(
        id="33333333-3333-3333-3333-333333333333",
        user_id="44444444-4444-4444-4444-444444444444",
        content="hello",
        segments=[],
        per_connection_settings={},
        social_connection_id=CONNECTION_ID,
        topic_tag=None,
        community_id=None,
        share_with_followers=True,
        is_ghost=False,
        is_thread=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _image(**kw) -> SimpleNamespace:
    base = dict(
        id="aaaaaaaa-0000-0000-0000-000000000001",
        media_type="image",
        mime_type="image/jpeg",
        file_size=1_000,
        status="uploaded",
        position=0,
        segment_id=None,
        expires_at=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_two_issues_and_one_warning_are_all_reported() -> None:
    """A blank part and a double cashtag block; a 306-char part only warns."""
    post = _post(
        content="$AAA $BBB " + "x" * 300,
        segments=[SimpleNamespace(id="s1", position=0, content="   ")],
        is_thread=True,
    )

    result = validate_draft(_Db(), post, _conn("x"))

    assert result.ok is False
    assert [(i.field, i.code) for i in result.issues] == [
        ("parts[1].text", "empty_part"),
        ("parts[0].text", "too_many_cashtags"),
    ]
    assert [(w.field, w.code) for w in result.warnings] == [
        ("parts[0].text", "over_280")
    ]
    shape = result.to_dict()
    assert shape["ok"] is False
    assert set(shape["issues"][0]) == {"field", "code", "message"}
    assert set(shape["warnings"][0]) == {"field", "code", "message"}


def test_no_target_account_runs_the_structural_subset_only() -> None:
    """Two cashtags would be an X issue; with no connection X rules are skipped."""
    post = _post(content="$AAA $BBB", social_connection_id=None)

    result = validate_draft(_Db(), post, None)

    assert result.issues == []
    assert result.ok is True
    assert [(w.field, w.code, w.message) for w in result.warnings] == [
        ("connection_id", "no_target_account", "No target account: X rules not checked")
    ]


def test_no_target_account_still_catches_a_blank_draft() -> None:
    """The structural checks are the ones that need no platform — they still run."""
    result = validate_draft(_Db(), _post(content="   "), None)
    assert [(i.field, i.code) for i in result.issues] == [
        ("parts[0].text", "empty_part")
    ]
    assert result.ok is False


def test_expiring_media_only_warns() -> None:
    soon = datetime.now(timezone.utc) + timedelta(days=1)
    result = validate_draft(_Db([_image(expires_at=soon)]), _post(), _conn("x"))
    assert result.ok is True
    assert [(w.field, w.code) for w in result.warnings] == [
        ("media.parts[0]", "media_expiring")
    ]


def test_media_outside_the_window_says_nothing() -> None:
    later = datetime.now(timezone.utc) + timedelta(days=30)
    result = validate_draft(_Db([_image(expires_at=later)]), _post(), _conn("x"))
    assert result.warnings == []


def test_expiring_media_is_reported_without_a_target_account() -> None:
    """Expiry is a property of the file, so it does not wait for a connection."""
    soon = datetime.now(timezone.utc) + timedelta(days=2)
    result = validate_draft(_Db([_image(expires_at=soon)]), _post(), None)
    assert [(w.field, w.code) for w in result.warnings] == [
        ("connection_id", "no_target_account"),
        ("media.parts[0]", "media_expiring"),
    ]
    assert result.ok is True


def test_non_numeric_community_id_warns() -> None:
    post = _post(community_id="not-a-number")
    codes = [w.code for w in validate_draft(_Db(), post, _conn("x")).warnings]
    assert codes == ["community_id_not_numeric"]


def test_share_with_followers_is_never_a_warning() -> None:
    """``crud.create_draft`` writes the flag on every create and the default is
    True, so a "set without a community" warning would ride along on nearly every
    web draft — and X just ignores the flag with no community. Owner decision."""
    post = _post(
        per_connection_settings={CONNECTION_ID: {"share_with_followers": True}}
    )
    assert validate_draft(_Db(), post, _conn("x")).warnings == []
    assert validate_draft(_Db(), _post(), _conn("x")).warnings == []
