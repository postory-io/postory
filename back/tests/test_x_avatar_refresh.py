"""refresh_user_avatar_from_x: the users row follows X's rotated profile image."""

from types import SimpleNamespace

from app.services.x_connector_auth import refresh_user_avatar_from_x

FRESH = "https://pbs.twimg.com/profile_images/2/new_normal.jpg"
FRESH_400 = "https://pbs.twimg.com/profile_images/2/new_400x400.jpg"
STALE = "https://pbs.twimg.com/profile_images/1/old_400x400.png"


def _user(avatar, x_user_id="x1"):
    return SimpleNamespace(avatar_url=avatar, x_user_id=x_user_id)


def test_fresh_twimg_replaces_stale_twimg():
    user = _user(STALE)
    assert refresh_user_avatar_from_x(user, "x1", FRESH) is True
    assert user.avatar_url == FRESH_400


def test_empty_avatar_is_filled():
    user = _user(None)
    assert refresh_user_avatar_from_x(user, "x1", FRESH) is True
    assert user.avatar_url == FRESH_400


def test_google_avatar_untouched():
    google = "https://lh3.googleusercontent.com/a/abc"
    user = _user(google)
    assert refresh_user_avatar_from_x(user, "x1", FRESH) is False
    assert user.avatar_url == google


def test_other_x_account_untouched():
    user = _user(STALE, x_user_id="x1")
    assert refresh_user_avatar_from_x(user, "x2", FRESH) is False
    assert user.avatar_url == STALE


def test_empty_fresh_url_untouched():
    user = _user(STALE)
    assert refresh_user_avatar_from_x(user, "x1", None) is False
    assert user.avatar_url == STALE
