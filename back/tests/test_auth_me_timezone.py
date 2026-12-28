"""GET /api/auth/me opportunistically persists the browser timezone so email
send windows and background-task clocks work for users who never open the
calendar. Invalid values must never break the profile read."""

from tests.factories import auth_headers, make_user


def test_me_persists_a_valid_browser_tz(client, db):
    u = make_user(db)
    r = client.get(
        "/api/auth/me?tz=Europe/Kyiv", headers=auth_headers(u)
    )
    assert r.status_code == 200
    db.refresh(u)
    assert (u.calendar_preferences or {}).get("tz") == "Europe/Kyiv"


def test_me_ignores_an_invalid_tz(client, db):
    u = make_user(db)
    r = client.get(
        "/api/auth/me?tz=Not/AZone", headers=auth_headers(u)
    )
    assert r.status_code == 200
    db.refresh(u)
    assert (u.calendar_preferences or {}).get("tz") is None


def test_me_updates_a_stale_tz_like_the_calendar_does(client, db):
    u = make_user(db, calendar_preferences={"tz": "UTC"})
    r = client.get(
        "/api/auth/me?tz=America/New_York", headers=auth_headers(u)
    )
    assert r.status_code == 200
    db.refresh(u)
    assert u.calendar_preferences["tz"] == "America/New_York"


def test_me_without_tz_changes_nothing(client, db):
    u = make_user(db, calendar_preferences={"tz": "Europe/Kyiv"})
    r = client.get("/api/auth/me", headers=auth_headers(u))
    assert r.status_code == 200
    db.refresh(u)
    assert u.calendar_preferences["tz"] == "Europe/Kyiv"


def _qa_headers(user) -> dict[str, str]:
    """The token an automated test browser logs in with (its `qa` mark)."""
    from app.utils.security import create_access_token

    token = create_access_token(
        str(user.id),
        is_admin=user.is_admin,
        status=user.status or "active",
        token_version=user.token_version or 0,
        extra={"qa": True},
    )
    return {"Authorization": f"Bearer {token}"}


def test_me_keeps_the_saved_tz_for_a_qa_token(client, db):
    """A QA browser (playwright-cli, webdriver hidden) sends tz=UTC; it
    must not overwrite the real user's zone."""
    u = make_user(db, calendar_preferences={"tz": "Europe/Warsaw"})
    r = client.get("/api/auth/me?tz=UTC", headers=_qa_headers(u))
    assert r.status_code == 200
    db.refresh(u)
    assert u.calendar_preferences["tz"] == "Europe/Warsaw"


def test_me_saves_utc_for_a_normal_token(client, db):
    u = make_user(db, calendar_preferences={"tz": "Europe/Warsaw"})
    r = client.get("/api/auth/me?tz=UTC", headers=auth_headers(u))
    assert r.status_code == 200
    db.refresh(u)
    assert u.calendar_preferences["tz"] == "UTC"


def test_only_a_person_s_own_sign_in_counts_as_a_person(client, db, monkeypatch):
    """What they ask for on a development stack is made for real (``ai_access.media_headers``); a test browser's in
    their account, and a test account's, is not."""
    from app.api import deps
    from app.request_context import by_person_var

    seen = []

    async def enforce(_request, _user):
        seen.append(by_person_var.get())

    monkeypatch.setattr(deps.view_mode, "enforce", enforce)
    person, test_account = make_user(db, email="someone@example.com"), make_user(db, email="qa-one@test.postory")
    for headers in (auth_headers(person), _qa_headers(person), auth_headers(test_account)):
        assert client.get("/api/auth/me", headers=headers).status_code == 200
    assert seen == [True, False, False]
