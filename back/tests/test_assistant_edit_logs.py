"""Seven-day modal edit evidence, ownership and linked erasure on real Postgres."""

import uuid
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.models.assistant_edit_log import AssistantEditLog
from app.models.assistant_request import AssistantRequest
from app.services.llm import OpenRouterError
from app.tasks.retention import expire_assistant_edit_content
from tests.support.concurrency import committed_user, committing_client, real_session_local, second_session
from tests.factories import auth_headers, make_user
from tests.factories.credits import make_credit_purchase
from tests.factories.adk_db_sessions import adk_db_service
from tests.support.fakes.llm import FakeOpenRouterClient, install_fake_openrouter

pytestmark = pytest.mark.integration
URL = "/api/assistant/edit"
TARGETS = ("app.services.post_format.get_llm_client",)


@pytest.fixture()
def funded(db):
    user = make_user(db)
    make_credit_purchase(db, user)
    return user


@pytest.fixture()
def llm(monkeypatch):
    return install_fake_openrouter(monkeypatch, FakeOpenRouterClient(), targets=TARGETS)


@pytest.fixture()
def studio_session(db):
    # Bootstrap ADK's real schema, then insert the parent on the test rollback
    # transaction. Both the app's SessionLocal proxy and this fixture use that
    # transaction, so parent locks cannot leak into a separate cleanup DELETE.
    adk_db_service()

    def seed(user_id, surface="posts"):
        sid = f"edit-log-{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        db.execute(text("""INSERT INTO sessions
            (app_name, user_id, id, state, create_time, update_time)
            VALUES ('postory', :uid, :sid, CAST(:state AS jsonb), :now, :now)"""),
            {"uid": str(user_id), "sid": sid, "state": f'{{"surface":"{surface}"}}', "now": now})
        db.flush()
        return sid

    return seed


def _body(**extra):
    return {"post_text": "private before", "instruction": "make it clearer", **extra}


def _rows(db, user):
    return db.query(AssistantEditLog).filter(AssistantEditLog.user_id == user.id).all()


def test_studio_modal_holds_bounded_content_and_formatter_callers_are_gone(
    client, db, funded, llm, studio_session,
):
    headers = auth_headers(funded)
    sid = studio_session(funded.id)
    llm.queue({"reply": "Done", "new_post_text": "private after"})
    response = client.post(URL, headers=headers, json=_body(caller="studio_modal", ref_id=sid))
    assert response.status_code == 200
    rows = _rows(db, funded)
    assert len(rows) == 1
    assert rows[0].ref_kind == "studio_session" and rows[0].ref_id == sid
    assert rows[0].outcome == "changed" and rows[0].content_state == "held"
    assert rows[0].instruction == "make it clearer" and rows[0].post_after == "private after"
    # The Formatter's callers went with its page: a request naming one is refused.
    for caller in ("formatter_modal", "formatter_panel"):
        assert client.post(URL, headers=headers, json=_body(caller=caller)).status_code == 422
    assert len(_rows(db, funded)) == 1

def test_other_callers_and_foreign_or_missing_refs_are_metadata_only(client, db, funded, llm, studio_session):
    headers = auth_headers(funded)
    foreign = make_user(db)
    sid = studio_session(foreign.id)
    llm.queue({"reply": "Done", "new_post_text": "changed"})
    llm.queue({"reply": "Done", "new_post_text": "changed"})
    llm.queue({"reply": "Done", "new_post_text": "changed"})
    for caller, ref_id in (("studio_modal", sid), ("studio_modal", "missing"), ("home", sid)):
        assert client.post(URL, headers=headers, json=_body(caller=caller, ref_id=ref_id)).status_code == 200
    rows = _rows(db, funded)
    assert len(rows) == 3
    assert all(r.content_state == "none" and r.instruction is None and r.post_before is None for r in rows)
    assert all(r.ref_kind is None and r.ref_id is None for r in rows)
    assert len({r.request_id for r in rows}) == 3


def test_unchanged_schema_miss_and_model_error_each_have_one_row(client, db, funded, llm, monkeypatch):
    headers = auth_headers(funded)
    llm.queue({"reply": "No change", "new_post_text": None})
    llm.queue("bare text")
    assert client.post(URL, headers=headers, json=_body()).status_code == 200
    assert client.post(URL, headers=headers, json=_body()).status_code == 200
    install_fake_openrouter(
        monkeypatch, FakeOpenRouterClient(raises=OpenRouterError("provider unavailable")),
        targets=TARGETS,
    )
    assert client.post(URL, headers=headers, json=_body()).status_code == 502
    assert sorted(r.outcome for r in _rows(db, funded)) == ["model_error", "schema_miss", "unchanged"]
    assert db.query(AssistantRequest).filter(AssistantRequest.user_id == funded.id).count() == 3


def test_log_failure_does_not_change_success_response_or_credit(client, db, funded, llm, monkeypatch):
    from app.services import assistant_edit as assistant

    llm.queue({"reply": "Done", "new_post_text": "edited"})

    def fail(**_kw):
        raise RuntimeError("log unavailable")

    monkeypatch.setattr(assistant, "record_edit", fail)
    response = client.post(URL, headers=auth_headers(funded), json=_body())
    assert response.status_code == 200
    assert response.json()["new_post_text"] == "edited"
    assert db.query(AssistantRequest).filter(AssistantRequest.user_id == funded.id, AssistantRequest.status == "success").count() == 1


def test_seven_day_boundary_clears_only_aged_content(client, db, funded, llm, studio_session):
    sid = studio_session(funded.id)
    llm.queue({"reply": "Done", "new_post_text": "a"})
    llm.queue({"reply": "Done", "new_post_text": "b"})
    headers = auth_headers(funded)
    for _ in range(2):
        assert client.post(URL, headers=headers, json=_body(caller="studio_modal", ref_id=sid)).status_code == 200
    rows = sorted(_rows(db, funded), key=lambda row: str(row.request_id))
    now = datetime.now(timezone.utc)
    db.execute(text("UPDATE assistant_edit_logs SET created_at = :ts WHERE request_id = :rid"),
               {"ts": now - timedelta(days=7), "rid": rows[0].request_id})
    db.execute(text("UPDATE assistant_edit_logs SET created_at = :ts WHERE request_id = :rid"),
               {"ts": now - timedelta(days=6), "rid": rows[1].request_id})
    db.flush()
    assert expire_assistant_edit_content(db, now - timedelta(days=7)) == 1
    db.expire_all()
    assert db.get(AssistantEditLog, rows[0].request_id).content_state == "expired"
    assert db.get(AssistantEditLog, rows[0].request_id).post_before is None
    assert db.get(AssistantEditLog, rows[1].request_id).content_state == "held"


def test_null_scrub_and_cap(client, db, funded, llm, studio_session):
    sid = studio_session(funded.id)
    llm.queue({"reply": "Done", "new_post_text": "a" * 20_000})
    response = client.post(URL, headers=auth_headers(funded), json=_body(
        caller="studio_modal", ref_id=sid, post_text="bad\x00post",
    ))
    assert response.status_code == 200
    row = _rows(db, funded)[0]
    assert row.post_before == "bad�post"
    assert len(row.post_after) == 16_384
    assert row.truncated is True


def test_studio_http_edit_then_delete_clears_linked_log_on_real_adk_transaction(monkeypatch, fastapi_app):
    from app.services.adk_session import delete_session
    from tests.factories.adk_db_sessions import install_adk_db_service, make_db_adk_session

    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    with committed_user(fund=True) as owner:
        sid = make_db_adk_session(service, str(owner.id), state={"surface": "posts"})
        install_fake_openrouter(
            monkeypatch, FakeOpenRouterClient({"reply": "Done", "new_post_text": "private after"}),
            targets=TARGETS,
        )
        with committing_client(fastapi_app) as http:
            response = http.post(URL, headers=auth_headers(owner), json=_body(caller="studio_modal", ref_id=sid))
        assert response.status_code == 200
        with second_session() as check:
            before = check.query(AssistantEditLog).filter(AssistantEditLog.user_id == owner.id).one()
            request_id = before.request_id
            assert before.content_state == "held" and before.post_before == "private before"
        assert asyncio.run(delete_session(owner.id, sid)) is True
        with second_session() as check:
            row = check.get(AssistantEditLog, request_id)
            assert row.content_state == "deleted"
            assert row.instruction is None and row.post_before is None and row.post_after is None


@pytest.mark.serial
@pytest.mark.slow
@pytest.mark.xdist_group("serial")
def test_studio_insert_parent_lock_blocks_delete_until_log_is_visible(monkeypatch):
    from app.services.adk_session import delete_session
    from tests.factories.adk_db_sessions import install_adk_db_service, make_db_adk_session

    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    with committed_user() as owner:
        sid = make_db_adk_session(service, str(owner.id), state={"surface": "posts"})
        request_id = uuid.uuid4()
        with second_session() as seed:
            seed.add(AssistantRequest(id=request_id, user_id=owner.id, status="success"))
            seed.commit()
        with second_session() as insert:
            insert.execute(text("SELECT 1 FROM sessions WHERE app_name = 'postory' AND user_id = :uid AND id = :sid FOR KEY SHARE"),
                           {"uid": str(owner.id), "sid": sid})
            insert.add(AssistantEditLog(
                request_id=request_id, user_id=owner.id, caller="studio_modal",
                ref_kind="studio_session", ref_id=sid, outcome="changed", content_state="held",
                instruction="private", post_before="before", post_after="after",
            ))
            insert.flush()
            async def same_loop_delete():
                deleting = asyncio.create_task(delete_session(owner.id, sid))
                await asyncio.sleep(0.3)
                assert not deleting.done(), "delete must wait without freezing this event loop"
                insert.commit()
                return await asyncio.wait_for(deleting, timeout=10)

            assert asyncio.run(same_loop_delete()) is True
        with second_session() as check:
            row = check.get(AssistantEditLog, request_id)
            assert row.content_state == "deleted" and row.instruction is None


def test_delete_wins_then_edit_keeps_only_metadata_and_account_erasure_removes_it(monkeypatch):
    from app.services.adk_session import delete_session
    from app.services.assistant_edit_logs import record_edit
    from tests.factories.adk_db_sessions import install_adk_db_service, make_db_adk_session

    service = adk_db_service()
    install_adk_db_service(monkeypatch, service)
    with committed_user() as owner:
        sid = make_db_adk_session(service, str(owner.id), state={"surface": "posts"})
        requests = [uuid.uuid4(), uuid.uuid4()]
        with second_session() as seed:
            seed.add_all(AssistantRequest(id=rid, user_id=owner.id, status="success") for rid in requests)
            seed.commit()
        assert asyncio.run(delete_session(owner.id, sid)) is True
        # The second is a caller with no parent any more (the Formatter's): metadata only.
        with real_session_local():
            for rid, caller, ref in zip(requests, ("studio_modal", "formatter_modal"), (sid, str(uuid.uuid4()))):
                record_edit(request_id=rid, user_id=owner.id, caller=caller, ref_id=ref,
                            outcome="changed", instruction="private", selected_text=None,
                            post_before="before", reply="reply", post_after="after")
        with second_session() as check:
            rows = check.query(AssistantEditLog).filter(AssistantEditLog.user_id == owner.id).all()
            assert len(rows) == 2
            assert all(row.content_state == "none" and row.instruction is None and row.post_before is None for row in rows)
        owner_id = owner.id
    with second_session() as check:
        assert check.query(AssistantEditLog).filter(AssistantEditLog.user_id == owner_id).count() == 0


def test_account_erasure_removes_edit_evidence_and_export_includes_it(
    client, db, funded, llm, monkeypatch,
):
    from app.services import user_deletion
    from app.services.user_export import export_user_data

    llm.queue({"reply": "Done", "new_post_text": "edited"})
    assert client.post(URL, headers=auth_headers(funded), json=_body(caller="home")).status_code == 200
    assert len(export_user_data(db, funded.id)["tables"]["assistant_edit_logs"]) == 1
    monkeypatch.setattr(user_deletion, "delete_person", lambda _: None)
    user_deletion.purge_user_data(db, funded)
    assert db.query(AssistantEditLog).filter(AssistantEditLog.user_id == funded.id).count() == 0
