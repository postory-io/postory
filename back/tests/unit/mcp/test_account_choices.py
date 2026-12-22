"""The account-dependent settings choices on MCP and /api/v1.

* ``get_platform_rules`` with ``connection_id`` answers a field marked
  ``x-postory-options`` (Pinterest's ``board_id``) as ``account_choices``, read
  live through the provider; a failed read keeps the rules and names what
  failed in that field's entry; the served schema points at ``account_choices``,
  never the web session's path, and leaves out the creator's own fields.
* ``create_account_choice`` makes one through the provider, answers a choice of
  that name already there (any case) as ``already_exists``, refuses a field that
  takes none (``capability_unsupported``) and a dead sign-in (``reconnect_required``).
* ``network_settings`` refuses a field the creator picks on Postory's review
  screen (``creator_preview``); ``null`` passes.
* A ``setting_required`` preflight issue says how to fill it.

The provider's network calls are faked: no request leaves the test.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastmcp.exceptions import ToolError

from app.services.coded_http_error import CodedHTTPException
from app.services.networks.registry import PROVIDERS
from tests.factories import make_connection, make_post, make_post_media, make_user, make_x_connection
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller

pytestmark = pytest.mark.db

BOARDS = [{"value": "111", "label": "Recipes", "detail": "public"},
          {"value": "222", "label": "Travel Ideas", "detail": "secret"}]


@pytest.fixture()
def accounts(db, monkeypatch):
    user = make_user(db, is_admin=True)
    pin = make_connection(db, user, platform="pinterest", platform_username="me_pin")
    tik = make_connection(db, user, platform="tiktok", platform_username="me_tik")
    x = make_x_connection(db, user, platform_username="me_x")
    as_caller(monkeypatch, db, user)
    return user, pin, tik, x


@pytest.fixture()
def boards(monkeypatch):
    """The Pinterest provider's network calls, faked: a list and what was made."""
    state = {"boards": [dict(b) for b in BOARDS], "made": [], "fail": None}
    provider = type(PROVIDERS["pinterest"])

    async def account_choices(self, db, account, field):
        if state["fail"] is not None:
            raise state["fail"]
        return [dict(b) for b in state["boards"]]

    async def create_account_choice(self, db, account, field, label):
        made = {"value": str(900 + len(state["made"])), "label": label, "detail": "public"}
        state["made"].append(made)
        state["boards"].append(made)
        return made

    monkeypatch.setattr(provider, "account_choices", account_choices)
    monkeypatch.setattr(provider, "create_account_choice", create_account_choice)
    return state


async def _refused(call, **kw) -> dict:
    with pytest.raises(ToolError) as raised:
        await call(**kw)
    return json.loads(str(raised.value))


async def _rules(**kw):
    from app.mcp.tools_platform import get_platform_rules

    return await get_platform_rules(**kw)


async def _create(**kw):
    from app.mcp.tools_platform import create_account_choice

    return await create_account_choice(**kw)


# --------------------------------------------------------------------------- #
# The served schema
# --------------------------------------------------------------------------- #
def test_the_served_schema_points_at_account_choices_and_hides_creator_fields():
    from app.mcp.platform_rules_ops import rules

    pin = rules("pinterest")["settings_schema"]["properties"]
    assert pin["board_id"]["x-postory-options"] == "account_choices"
    # The web composer's own schema still names its path.
    assert PROVIDERS["pinterest"].settings_schema()["properties"]["board_id"]["x-postory-options"].startswith("/api/")
    tik = rules("tiktok")["settings_schema"]
    assert set(tik["properties"]) == {"post_type"}
    assert not set(PROVIDERS["tiktok"].creator_preview_keys()) & set(tik.get("required") or [])


# --------------------------------------------------------------------------- #
# get_platform_rules: account_choices
# --------------------------------------------------------------------------- #
async def test_rules_for_an_account_list_its_choices(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    out = await _rules(platform="pinterest", connection_id=str(pin.id))
    assert out["account_choices"] == {"board_id": {"options": BOARDS, "can_create": True}}
    assert out["text"]["limit"] == 500


async def test_tiktok_rules_name_the_creator_choices_and_where_they_are_picked(db, fake_redis, accounts, boards):
    _, _, tik, _ = accounts
    keys = list(PROVIDERS["tiktok"].creator_preview_keys())
    assert {"privacy_level", "allow_comment"} <= set(keys)
    for out in (await _rules(platform="tiktok"), await _rules(platform="tiktok", connection_id=str(tik.id))):
        creator = out["creator_choices"]
        assert creator["fields"] == keys and not set(keys) & set(out["settings_schema"]["properties"])
        assert "preview_url" in creator["note"] and "review screen" in creator["note"]
        assert all(key in creator["note"] for key in keys)


async def test_a_network_with_no_creator_choices_has_no_key(db, fake_redis, accounts, boards):
    _, pin, _, x = accounts
    assert "creator_choices" not in await _rules(platform="x", connection_id=str(x.id))
    assert "creator_choices" not in await _rules(platform="pinterest", connection_id=str(pin.id))


def test_creator_choices_read_as_routes_on_rest():
    from app.api.v1_rest_text import rest_text
    from app.mcp.platform_rules_ops import rules

    creator = rest_text(rules("tiktok"))["creator_choices"]
    assert "POST /api/v1/drafts/{post_id}/schedule" in creator["note"] and "schedule_draft" not in creator["note"]


async def test_rules_without_an_account_say_none_is_listed(db, fake_redis, accounts, boards):
    out = await _rules(platform="pinterest")
    assert out["account_choices"] is None
    assert "connection_id" in out["account_choices_note"]


async def test_a_network_with_no_account_choices_has_no_key(db, fake_redis, accounts, boards):
    _, _, _, x = accounts
    assert "account_choices" not in await _rules(platform="x", connection_id=str(x.id))
    assert "account_choices_note" not in await _rules(platform="x")


async def test_a_dead_sign_in_keeps_the_rules_and_says_reconnect(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    boards["fail"] = CodedHTTPException(401, detail="gone", code="pinterest_auth_failed")
    out = await _rules(platform="pinterest", connection_id=str(pin.id))
    entry = out["account_choices"]["board_id"]
    assert entry["options"] is None and entry["can_create"] is True
    assert entry["error"]["code"] == "reconnect_required" and entry["error"]["reconnect_url"]
    assert out["settings_schema"] is not None


async def test_a_network_refusal_keeps_its_code(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    boards["fail"] = CodedHTTPException(429, detail="Pinterest's rate limit was reached. Try again later.",
                                        code="pinterest_rate_limited")
    entry = (await _rules(platform="pinterest", connection_id=str(pin.id)))["account_choices"]["board_id"]
    assert entry["error"]["code"] == "pinterest_rate_limited"


async def test_a_timeout_or_bug_is_temporarily_unavailable(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    boards["fail"] = TimeoutError()
    entry = (await _rules(platform="pinterest", connection_id=str(pin.id)))["account_choices"]["board_id"]
    assert entry["error"]["code"] == "temporarily_unavailable"
    boards["fail"] = KeyError("items")
    entry = (await _rules(platform="pinterest", connection_id=str(pin.id)))["account_choices"]["board_id"]
    assert entry["error"]["code"] == "temporarily_unavailable"


async def test_a_suspended_account_is_not_read(db, fake_redis, accounts, boards, monkeypatch):
    from app.services import plan_limits
    from app.services.plan_limits import LimitExceeded

    _, pin, _, _ = accounts

    def suspended(db, user, connection_id):
        raise LimitExceeded(code="connection_suspended", metric="social_accounts", current=3, limit=2, plan="free",
                            upgrade_message="Paused.")

    monkeypatch.setattr(plan_limits, "require_connection_active", suspended)
    boards["fail"] = AssertionError("never read")
    entry = (await _rules(platform="pinterest", connection_id=str(pin.id)))["account_choices"]["board_id"]
    assert entry["options"] is None and entry["error"]["code"] == "connection_suspended"


# --------------------------------------------------------------------------- #
# create_account_choice
# --------------------------------------------------------------------------- #
async def test_create_makes_one_and_a_retry_finds_it(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    first = await _create(connection_id=str(pin.id), field="board_id", name="  Postory test  ")
    assert first["already_exists"] is False and first["choice"]["label"] == "Postory test"
    again = await _create(connection_id=str(pin.id), field="board_id", name="POSTORY TEST")
    assert again["already_exists"] is True and again["choice"]["value"] == first["choice"]["value"]
    assert len(boards["made"]) == 1


def test_a_padded_name_is_trimmed_before_its_length_is_checked():
    """qa FIX: 52 characters raw, 18 trimmed, is a valid name on MCP and REST."""
    import typing

    from pydantic import TypeAdapter, ValidationError

    from app.api.routes.v1.accounts import CreateAccountChoiceBody
    from app.mcp.tools_platform import create_account_choice

    padded = " " * 30 + "Postory test board" + " " * 4
    assert len(padded) == 52
    arg = TypeAdapter(typing.get_type_hints(create_account_choice, include_extras=True)["name"])
    assert arg.validate_python(padded) == "Postory test board"
    assert CreateAccountChoiceBody.model_validate({"name": padded}).name == "Postory test board"
    for bad in ("   ", "x" * 51):
        with pytest.raises(ValidationError):
            arg.validate_python(bad)
        with pytest.raises(ValidationError):
            CreateAccountChoiceBody.model_validate({"name": bad})


def test_create_is_open_world():
    import app.mcp.tools_platform  # noqa: F401  (registers the tool)
    from app.mcp.registry import TOOL_MANIFEST

    assert TOOL_MANIFEST["create_account_choice"].open_world is True


async def test_an_existing_name_any_case_makes_none(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    out = await _create(connection_id=str(pin.id), field="board_id", name="travel ideas")
    assert out["already_exists"] is True and out["choice"]["value"] == "222" and boards["made"] == []


async def test_a_field_with_no_new_choices_is_capability_unsupported(db, fake_redis, accounts, boards):
    _, pin, tik, x = accounts
    for conn, field in ((pin, "title"), (tik, "privacy_level"), (x, "board_id")):
        body = await _refused(_create, connection_id=str(conn.id), field=field, name="New")
        assert body["code"] == "capability_unsupported", (conn.platform, body)
    assert boards["made"] == []


async def test_a_blank_name_is_refused(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    body = await _refused(_create, connection_id=str(pin.id), field="board_id", name="   ")
    assert body["code"] == "invalid_argument" and body["field"] == "name"


async def test_a_dead_sign_in_is_reconnect_required(db, fake_redis, accounts, boards):
    _, pin, _, _ = accounts
    boards["fail"] = CodedHTTPException(401, detail="gone", code="pinterest_auth_failed")
    body = await _refused(_create, connection_id=str(pin.id), field="board_id", name="New")
    assert body["code"] == "reconnect_required" and body["reconnect_url"]


async def test_another_users_account_is_not_found(db, fake_redis, accounts, boards):
    other = make_user(db, is_admin=True)
    theirs = make_connection(db, other, platform="pinterest", platform_username="them")
    body = await _refused(_create, connection_id=str(theirs.id), field="board_id", name="New")
    assert body["code"] in ("not_found", "account_not_found"), body
    assert boards["made"] == []


def test_create_is_a_publish_class_write():
    import app.main  # noqa: F401 — fills TOOL_MANIFEST
    from app.mcp.ratelimit import RateClass
    from app.mcp.registry import SCOPE_PUBLISH, TOOL_MANIFEST, ToolClass

    spec = TOOL_MANIFEST["create_account_choice"]
    assert spec.scope == SCOPE_PUBLISH and spec.tool_class == ToolClass.PUBLISH
    assert spec.rate_class == RateClass.WRITE


# --------------------------------------------------------------------------- #
# network_settings: the creator's own fields
# --------------------------------------------------------------------------- #
async def test_a_creator_field_is_refused_and_null_passes(db, fake_redis, accounts):
    from app.mcp.tools_drafts import create_draft, update_draft

    _, _, tik, _ = accounts
    draft = (await create_draft(parts=[{"text": "Clip"}], connection_ids=[str(tik.id)]))["draft"]
    body = await _refused(update_draft, post_id=draft["id"], network_settings={
        str(tik.id): {"privacy_level": "PUBLIC_TO_EVERYONE", "allow_comment": True}})
    assert body["code"] == "creator_preview" and body["fields"] == ["privacy_level", "allow_comment"]
    body = await _refused(create_draft, parts=[{"text": "Clip"}], connection_ids=[str(tik.id)],
                          network_settings={str(tik.id): {"is_aigc": True}})
    assert body["code"] == "creator_preview"
    ok = await update_draft(post_id=draft["id"], network_settings={str(tik.id): {"privacy_level": None,
                                                                                    "post_type": "photo"}})
    assert ok["draft"]["post_type"] == "photo"


def test_creator_preview_is_a_422_on_rest():
    from app.api.v1_invoke import STATUS_BY_CODE

    assert STATUS_BY_CODE["creator_preview"] == 422


# --------------------------------------------------------------------------- #
# A setting the user must pick: how to fill it
# --------------------------------------------------------------------------- #
def test_a_missing_choice_issue_says_where_its_ids_are():
    from types import SimpleNamespace

    from app.mcp.errors import public_issues
    from app.services.post_delivery_validation import Issue

    board = Issue("settings.board_id", "setting_required", "Choose a Pinterest board for this post.",
                  fields={"platform": "pinterest", "field": "board_id"})
    title = Issue("settings.title", "setting_required", "Choose a YouTube title for this post.",
                  fields={"platform": "youtube", "field": "title"})
    rows = public_issues([SimpleNamespace(to_dict=lambda: {"field": b.field, "code": b.code,
                                                           "message": b.message}, exc=b.as_http())
                          for b in (board, title)])
    assert rows[0]["hint_id"] == "pick_account_choice" and "account_choices" in rows[0]["hint"]
    assert rows[0]["network"] == "pinterest" and rows[0]["setting"] == "board_id"
    assert rows[1]["hint_id"] == "fill_setting" and "network_settings" in rows[1]["hint"]


async def test_a_tiktok_post_hands_its_user_the_page_that_confirms_it(db, fake_redis, accounts):
    """``preflight_publish`` and ``schedule_draft`` both carry the link and say it is the
    user's step: a model neither edits a sound draft nor calls again."""
    from app.mcp.tools_publish import preflight_publish, schedule_draft

    user, _pin, tik, _x = accounts
    post = make_post(db, user, content="clip", social_connection_id=tik.id)
    make_post_media(db, post, media_type="video", mime_type="video/mp4", duration_seconds=10)
    db.commit()

    checked = await preflight_publish(post_id=str(post.id), connection_id=str(tik.id))
    at = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    refused = await _refused(schedule_draft, post_id=str(post.id), connection_id=str(tik.id), scheduled_at=at)
    [now], [later] = ([i for i in body["issues"] if i["code"] == "tiktok_consent_required"]
                      for body in (checked, refused))
    for body in (now, later):
        assert f"/calendar/tiktok?post={post.id}" in body["preview_url"], body
        assert "give the user preview_url" in body["hint"]
    assert "at=" in later["preview_url"]


async def test_a_preview_network_not_open_to_the_user_is_refused(db, fake_redis, monkeypatch, boards):
    user = make_user(db)  # no admin, no reviewer; Pinterest put back in preview (public)
    monkeypatch.setattr(PROVIDERS["pinterest"], "release", "preview")
    pin = make_connection(db, user, platform="pinterest", platform_username="me_pin")
    as_caller(monkeypatch, db, user)
    body = await _refused(_create, connection_id=str(pin.id), field="board_id", name="New")
    assert body["code"] == "network_not_available"
    body = await _refused(_rules, platform="pinterest", connection_id=str(pin.id))
    assert body["code"] == "network_not_available"
    assert boards["made"] == []
