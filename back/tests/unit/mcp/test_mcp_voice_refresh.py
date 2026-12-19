"""``refresh_voice_profile`` and its ``/api/v1`` routes: the
app's "Refresh writing profile" for AI apps and API keys.

What each case pins: the quote charges and writes nothing and names what the
rebuild replaces; the token alone starts ONE ``voice`` run of the app's own
service (trigger ``mcp``, the app's 1-credit hold), charged only when a profile
was built; the same token again answers that run; every refusal (the post
minimum, a network with no archive, a live data refresh, a short balance,
another grant's or account's token) comes before the token is spent; a live
rebuild is joined, never doubled; ``get_import_run`` tells a rebuild truthfully.
The model call is never made: ``voice.refresh_voice_if_due`` is scripted, and
the detached build (``account_voice.spawn_voice_run``) is recorded, then run here.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from fastmcp.exceptions import ToolError

from app.mcp import confirm_store, tools_voice, voice_refresh_ops
from app.mcp.scopes import SCOPE_DATA, SCOPE_DRAFTS, SCOPE_IMPORT, SCOPE_READ
from app.mcp.tools_import import get_import_run
from app.models.mcp_oauth import McpAuditEvent
from app.models.x_import import XImportedPost, XImportRun
from app.services import account_voice
from app.services.x_data import runs, voice
from tests.factories import (
    make_credit_purchase,
    make_linkedin_connection,
    make_threads_connection,
    make_user,
)
from tests.factories.x_archive import make_x_imported_post
from tests.support.fakes.redis import fake_redis  # noqa: F401  (fixture import)
from tests.unit.mcp._caller import as_caller
from app.edition_text import sold

pytestmark = pytest.mark.db

BUILT_AT = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)


def _error(raised) -> dict:
    return json.loads(str(raised.value))


@pytest.fixture()
def build(monkeypatch):
    """The detached build is recorded (``spawned``), the model call scripted
    (``built``: True writes a profile, False builds none), and the start answers
    at once."""
    state = {"spawned": [], "built": True, "calls": 0}

    async def fake_build(db, connection, *, force=False):
        state["calls"] += 1
        assert force is True
        if state["built"]:
            connection.voice_refreshed_at = BUILT_AT
            db.commit()
        return state["built"]

    monkeypatch.setattr(voice, "refresh_voice_if_due", fake_build)
    monkeypatch.setattr(account_voice, "spawn_voice_run", lambda run_id: state["spawned"].append(run_id))
    monkeypatch.setattr(tools_voice, "WAIT_S", 0)
    monkeypatch.setattr(runs.x_read_capacity, "ensure_available", lambda *a, **k: None)
    return state


def _account(db, user, pid="th-1", posts=12):
    connection = make_threads_connection(db, user, platform_user_id=pid, platform_username=f"me_{pid}")
    for i in range(posts):
        make_x_imported_post(db, user, connection, text=f"post {i}")
    return connection


@pytest.fixture()
def owner(db, monkeypatch, fake_redis):
    user = make_user(db)
    make_credit_purchase(db, user, credits=10)
    connection = _account(db, user)
    as_caller(monkeypatch, db, user)
    return user, connection


def _runs(db, connection) -> list[XImportRun]:
    db.expire_all()
    return db.query(XImportRun).filter(XImportRun.social_connection_id == connection.id).all()


def _unspent(token: str) -> bool:
    record = confirm_store.peek(token)
    return record is not None and record.get("state") == "approved"


async def _run_build(run_id):
    """What the spawned task does: claim, build (scripted), land."""
    await account_voice.execute_voice_run(run_id)


# --------------------------------------------------------------------------- #
# quote → start → landed
# --------------------------------------------------------------------------- #
async def test_quote_names_the_users_own_texts_it_keeps(db, owner, build):
    _user, connection = owner
    connection.voice_profile_auto, connection.voice_profile_override = False, "Short and dry."
    connection.bio_auto_enabled, connection.bio_override = False, "A founder."
    db.commit()

    quote = await tools_voice.refresh_voice_profile(connection_id=str(connection.id))

    assert "own writing-profile text" in quote["keeps"] and "own bio" in quote["keeps"]


def _caller_of():
    from app.mcp.auth import resolve_caller

    return resolve_caller()


async def test_a_failed_build_charges_nothing(db, owner, build):
    _user, connection = owner
    build["built"] = False
    quote = await tools_voice.refresh_voice_profile()
    started = await tools_voice.refresh_voice_profile(confirmation_token=quote["confirmation_token"])

    await _run_build(started["run_id"])

    (run,) = _runs(db, connection)
    assert (run.status, run.credits_charged, run.error_code) == ("failed", Decimal(0), "voice_not_built")
    body = voice_refresh_ops.read(_caller_of(), run.id)
    assert body["credits_charged"] == 0 and body["note"] == voice_refresh_ops.FAILED_NOTE
    followed = await get_import_run(run_id=str(run.id))
    assert followed["credits_charged"] == 0
    assert followed["result"]["error_label"] == "the writing profile could not be built" + sold("; nothing was charged")


# --------------------------------------------------------------------------- #
# refusals: before the token is spent, recorded `refused`
# --------------------------------------------------------------------------- #
async def test_under_the_post_minimum_is_refused_at_the_quote_and_the_start(db, owner, build):
    user, connection = owner
    quote = await tools_voice.refresh_voice_profile()
    token = quote["confirmation_token"]
    for post in db.query(XImportedPost).filter(XImportedPost.social_connection_id == connection.id).limit(3):
        db.delete(post)
    db.commit()

    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(confirmation_token=token)
    body = _error(raised)
    assert (body["code"], body["posts"], body["min_posts"]) == ("voice_needs_posts", 9, 10)
    assert _unspent(token) and _runs(db, connection) == []
    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile()
    assert _error(raised)["code"] == "voice_needs_posts"
    statuses = {r.status for r in db.query(McpAuditEvent).filter(
        McpAuditEvent.tool == "refresh_voice_profile", McpAuditEvent.error_code == "voice_needs_posts")}
    assert statuses == {"refused"}


async def test_a_network_with_no_archive_is_refused(db, owner, build):
    user, _connection = owner
    linkedin = make_linkedin_connection(db, user)

    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(connection_id=str(linkedin.id))

    assert _error(raised)["code"] == "capability_unsupported"
    assert _runs(db, linkedin) == []


async def test_a_live_data_refresh_is_refused_before_the_token_is_spent(db, owner, build):
    user, connection = owner
    quote = await tools_voice.refresh_voice_profile()
    runs.create_run(db, connection=connection, actor=user, kind="refresh", enqueue=False)

    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(confirmation_token=quote["confirmation_token"])

    assert _error(raised)["code"] == "import_active"
    assert _unspent(quote["confirmation_token"])
    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile()
    assert _error(raised)["code"] == "import_active"


async def test_a_token_of_another_grant_or_account_is_a_mismatch_unspent(db, owner, build, monkeypatch):
    user, connection = owner
    other_account = _account(db, user, pid="th-2")
    quote = await tools_voice.refresh_voice_profile(connection_id=str(connection.id))
    token = quote["confirmation_token"]

    # Another account named beside the token.
    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(connection_id=str(other_account.id), confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_mismatch"

    # The same user's other AI app (another grant).
    as_caller(monkeypatch, db, user)
    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_mismatch"
    assert _unspent(token) and _runs(db, connection) == []


async def test_a_replay_holds_the_grant_and_account_it_was_spent_for(db, owner, build, monkeypatch):
    """A used token's replay answered another grant and another account."""
    user, connection = owner
    other_account = _account(db, user, pid="th-3")
    quote = await tools_voice.refresh_voice_profile(connection_id=str(connection.id))
    token = quote["confirmation_token"]
    started = await tools_voice.refresh_voice_profile(confirmation_token=token)
    run_id = started["run_id"]

    # Another account named beside the used token.
    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(connection_id=str(other_account.id), confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_mismatch"
    # The same account beside it is the replay.
    same = await tools_voice.refresh_voice_profile(connection_id=str(connection.id), confirmation_token=token)
    assert same["replayed"] is True and same["run_id"] == run_id

    # The same grant still replays once the record's 10 minutes are over.
    confirm_store._redis().delete(confirm_store._key(token))
    late = await tools_voice.refresh_voice_profile(confirmation_token=token)
    assert late["replayed"] is True and late["run_id"] == run_id

    # Another grant of the same user: a mismatch while the spent record lives, recorded refused.
    await _run_build(run_id)
    second = await tools_voice.refresh_voice_profile(connection_id=str(connection.id))
    await tools_voice.refresh_voice_profile(confirmation_token=second["confirmation_token"])
    as_caller(monkeypatch, db, user)
    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(confirmation_token=second["confirmation_token"])
    assert _error(raised)["code"] == "confirmation_mismatch"
    row = db.query(McpAuditEvent).filter(McpAuditEvent.tool == "refresh_voice_profile").order_by(
        McpAuditEvent.id.desc()
    ).first()
    assert (row.status, row.error_code) == ("refused", "confirmation_mismatch")
    # ...and expired once it is gone: never the first grant's run.
    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(confirmation_token=token)
    assert _error(raised)["code"] == "confirmation_expired"
    assert len(_runs(db, connection)) == 2


async def test_an_image_token_is_no_voice_token(db, owner, build):
    from app.mcp import confirm_store as store

    user, connection = owner
    token = store.mint_chat_approved({"kind": store.KIND_IMAGE, "user_id": str(user.id)})

    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile(confirmation_token=token)

    assert _error(raised)["code"] == "confirmation_mismatch" and _unspent(token)


async def test_without_the_import_scope_it_is_denied(db, fake_redis, monkeypatch, build):
    user = make_user(db)
    make_credit_purchase(db, user, credits=10)
    _account(db, user, pid="th-scope")
    as_caller(monkeypatch, db, user, scopes=[SCOPE_READ, SCOPE_DRAFTS, SCOPE_DATA])

    with pytest.raises(ToolError) as raised:
        await tools_voice.refresh_voice_profile()

    assert "scope_required" in str(raised.value) and SCOPE_IMPORT in str(raised.value)


# --------------------------------------------------------------------------- #
# a live rebuild is joined, never doubled
# --------------------------------------------------------------------------- #
async def test_a_live_rebuild_is_joined_and_a_replay_answers_it(db, owner, build):
    user, connection = owner
    quote = await tools_voice.refresh_voice_profile()
    token = quote["confirmation_token"]
    # The app's own click lands between the quote and the yes.
    app_run = account_voice.start_voice_refresh(db, connection, user)

    joined = await tools_voice.refresh_voice_profile(confirmation_token=token)

    assert joined["joined"] is True and joined["run_id"] == str(app_run.id)
    assert len(_runs(db, connection)) == 1
    again = await tools_voice.refresh_voice_profile(confirmation_token=token)
    assert again["replayed"] is True and again["run_id"] == str(app_run.id)
    # A quote while it runs mints nothing: the start would only join it.
    running = await tools_voice.refresh_voice_profile()
    assert running["status"] == "running" and running["run_id"] == str(app_run.id)
    assert "confirmation_token" not in running


async def test_cancel_of_a_running_rebuild_says_it_cannot_stop(db, owner, build):
    from app.mcp.tools_import import cancel_import

    user, connection = owner
    run = account_voice.start_voice_refresh(db, connection, user, trigger="mcp")
    assert runs.mark_running(db, run.id)

    body = await cancel_import(run_id=str(run.id))

    assert "cannot stop" in body["note"] and "hint_id" not in body


# --------------------------------------------------------------------------- #
# /api/v1
# --------------------------------------------------------------------------- #
