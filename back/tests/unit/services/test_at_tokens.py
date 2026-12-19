"""One ``@`` grammar and one ``@`` namespace per user: the token rule the composer shares
(``front/src/components/chat/atTokenCases.json``), ``resolve_at`` (an element of the user's first, else a
connector), an element slug a connector holds refused, a connection's ``@slug`` stepping past the
user's elements and the catalog, and both writers under the one per-user lock at once."""

from __future__ import annotations

import json
import threading
import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.agents.shared import tool_connectors as tc
from app.models.element import Element
from app.models.tool_connector import ToolConnection
from app.schemas.element import CreateElementRequest, UpdateElementRequest
from app.services import at_namespace, at_tokens, elements
from tests.factories import make_user
from tests.support.repo import REPO_ROOT

CASES = json.loads((REPO_ROOT / "front/src/components/chat/atTokenCases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda c: c["text"][:40])
def test_the_token_rule_the_composer_shares(case):
    values = {slug: f"⟦{slug}⟧" for slug in CASES["slugs"]}
    assert at_tokens.replace_tokens(case["text"], values) == case["marked"]


def test_the_slugs_are_read_in_order_once_and_dollar_is_text():
    assert at_tokens.token_slugs("@Anna, @notion and @anna again; $logo me@notion.so") == ["anna", "notion"]


def _custom(db, user, name: str, **over) -> ToolConnection:
    fields = {"provider_slug": "custom", "auth_kind": "none", "tools_snapshot": [],
              "server_url": f"https://{uuid.uuid4().hex[:8]}.example.com/mcp", **over}
    fields.setdefault("id", uuid.uuid4())
    if "chat_slug" not in fields:  # chosen at connect, as service._save does
        fields["chat_slug"] = at_namespace.allocate_chat_slug(db, user.id, provider_slug=fields["provider_slug"],
                                                              name=name, connection_id=fields["id"])
    row = ToolConnection(user_id=user.id, name=name, **fields)
    db.add(row)
    db.commit()
    return row


def _element(db, user, slug: str, text_: str = "x") -> Element:
    return elements.create_element(db, user.id, CreateElementRequest(name=slug.title(), slug=slug, text=text_))


@pytest.mark.db
def test_resolve_at_reads_an_element_first_then_a_connector(db):
    user = make_user(db)
    docs = _custom(db, user, "Docs", chat_slug="docs")
    notion = _custom(db, user, "Notion", provider_slug="notion", chat_slug="notion")
    anna = _element(db, user, "anna")
    found, connector_ids = at_namespace.resolve_at(db, user.id, "@anna with @notion and @docs, @elon")
    assert [e.id for e in found] == [anna.id]
    assert sorted(connector_ids) == sorted([str(notion.id), str(docs.id)])
    assert at_namespace.resolve_at(db, user.id, "no tokens, $anna") == ([], [])


@pytest.mark.db
def test_an_element_slug_a_connector_holds_is_refused_and_a_derived_one_steps_past(db):
    user = make_user(db)
    _custom(db, user, "Docs", chat_slug="docs")
    for slug in ("docs", "notion"):  # the user's connection, a catalog connector they never connected
        with pytest.raises(elements.ElementSlugTakenByConnector):
            _element(db, user, slug)
    item = elements.create_element(db, user.id, CreateElementRequest(name="Notion", text="x"))
    assert item.slug not in {"notion", "docs"} and item.slug.startswith("notion")
    other = _element(db, user, "brand")
    with pytest.raises(elements.ElementSlugTakenByConnector):
        elements.update_element(db, user.id, other.id, UpdateElementRequest(slug="docs"))


@pytest.mark.db
def test_a_connections_slug_steps_past_the_users_elements_and_the_catalog_and_is_kept(db):
    user = make_user(db)
    _element(db, user, "docs")
    first, second = _custom(db, user, "Docs"), _custom(db, user, "Docs")
    canva = _custom(db, user, "Canva")
    hex4 = lambda row: row.id.hex[:4]  # noqa: E731
    assert first.chat_slug == f"docs-{hex4(first)}"
    assert second.chat_slug == f"docs-{hex4(second)}"
    assert canva.chat_slug == f"canva-{hex4(canva)}"
    db.query(Element).filter(Element.user_id == user.id).delete()
    db.commit()
    stored = {first.chat_slug, second.chat_slug, canva.chat_slug}
    assert {c.chat_slug for c in tc.load(db, user.id)} == stored  # deleting the element moves nothing


# --- both writers at once, on real transactions ---------------------------------------------

_MARK = "at-namespace-concurrency"


@pytest.fixture()
def real_db(db_connection):
    """A session that commits for real and every ``SessionLocal`` its own connection (the rollback
    fixture shares one connection, where advisory locks never block); what the test made is deleted."""
    import app.database as database

    factory = sessionmaker(bind=database.engine, autoflush=False)
    database.SessionLocal._set(factory)  # the conftest's proxy; reset after the test
    session = factory()
    try:
        yield factory, session
    finally:
        session.rollback()
        users = [r[0] for r in session.execute(text("SELECT id FROM users WHERE email LIKE :e"), {"e": f"%{_MARK}%"})]
        for user_id in users:
            for table in ("tool_connector_events", "tool_connections", "elements",
                          "email_notification_preferences", "users"):
                column = "id" if table == "users" else "user_id"
                session.execute(text(f"DELETE FROM {table} WHERE {column} = :u"), {"u": user_id})
        session.commit()
        session.close()


def _connect(factory, user_id, name: str) -> str:
    from app.services.tool_connectors import service

    db = factory()
    try:
        row = service._save(db, user_id, slug="custom", name=name, auth_kind="none", tools=[], secrets={},
                            server_url=f"https://{uuid.uuid4().hex[:8]}.example.com/mcp")
        return row.chat_slug
    finally:
        db.close()


@pytest.fixture()
def slow_allocation(monkeypatch):
    """Each allocation holds for a moment after it chose (inside the lock); ``inside`` is set then."""
    inside = threading.Event()
    real = at_namespace.allocate_chat_slug

    def slow(*args, **kwargs):
        slug = real(*args, **kwargs)
        inside.set()
        time.sleep(0.4)
        return slug

    monkeypatch.setattr(at_namespace, "allocate_chat_slug", slow)
    return inside


def _user(factory):
    db = factory()
    try:
        user = make_user(db, email=f"{_MARK}-{uuid.uuid4().hex[:8]}@test.postory")
        db.commit()
        return user.id
    finally:
        db.close()


@pytest.mark.db
def test_two_connections_of_one_name_at_once_get_two_slugs(real_db, slow_allocation):
    factory, _ = real_db
    user_id = _user(factory)
    results: list[str] = []
    errors: list[BaseException] = []

    def go():
        try:
            results.append(_connect(factory, user_id, "Docs"))
        except BaseException as exc:  # noqa: BLE001 - the assertion reports it
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert not errors
    assert len(set(results)) == 2 and "docs" in results


@pytest.mark.db
def test_an_element_written_while_a_connection_takes_its_slug_waits_and_is_refused(real_db, slow_allocation):
    factory, _ = real_db
    user_id = _user(factory)
    connected: list[str] = []
    thread = threading.Thread(target=lambda: connected.append(_connect(factory, user_id, "Docs")))
    thread.start()
    assert slow_allocation.wait(10)  # the connection chose "docs" and holds the lock
    db = factory()
    try:
        with pytest.raises(elements.ElementSlugTakenByConnector):
            elements.create_element(db, user_id, CreateElementRequest(name="Docs", slug="docs", text="x"))
    finally:
        db.close()
    thread.join(30)
    assert connected == ["docs"]
