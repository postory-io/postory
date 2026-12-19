"""Each bell producer stores the facts its English text was worded from.

``data["i18n"] = {"key", "params"}`` (``app/services/notifications.py`` →
``i18n``) is what the bell and /notifications render in the viewer's locale
(``front/src/components/notifications/notificationCopy.ts``, whose test feeds
the same keys and params). A key or param renamed here without the front falls
back to the stored English silently, so each producer pins its write.

Producers whose own tests already pin their row are asserted there: publish
failures (test_publish_failure_alert.py), credit-purchase expiry
(test_billing_tracking_events.py), calendar and reminder sweeps, connection
auth and the auto-run quota alert.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from app.services import notifications

from tests.factories import make_user


@pytest.fixture()
def bells(monkeypatch) -> list[dict]:
    """Every ``notifications.upsert`` call's kwargs, nothing written."""
    calls: list[dict] = []
    monkeypatch.setattr(
        notifications, "upsert", lambda *a, **k: calls.append(k) or SimpleNamespace(id=uuid.uuid4())
    )
    return calls


def test_mcp_publish_and_skip(db, bells, monkeypatch):
    from app.services.publish import notify

    monkeypatch.setattr(notify, "_maybe_first_publish_email", lambda *a, **k: None)
    monkeypatch.setattr(notify, "client_name_for_grant", lambda db, grant_id: "Claude")
    user_id, post_id = uuid.uuid4(), uuid.uuid4()
    notify.notify_mcp_publish(
        db, user_id=user_id, post_id=post_id, dedup_key="d1", grant_id=uuid.uuid4(),
        handle="acme", permalink=None,
    )
    notify.notify_mcp_schedule_skipped(
        db, user_id=user_id, post_id=post_id, dedup_key="d2", grant_id=None, handle=None, paused=True,
    )
    assert [b["data"]["i18n"] for b in bells] == [
        {"key": "mcp_publish", "params": {
            "handle": "acme", "handle_prefix": "@", "client_name": "Claude",
            "client_kind": None, "client_label": None,
        }},
        {"key": "mcp_schedule_skipped", "params": {
            "handle": None, "handle_prefix": "@", "paused": True, "client_kind": None, "client_label": None,
        }},
    ]


@pytest.mark.parametrize(
    ("kind", "title", "body_start"),
    [
        ("api_key", "A scheduled API-key post to @acme was not published", "The API key that queued it"),
        ("ai_app", "A scheduled AI-app post to @acme was not published", "The AI app that queued it"),
    ],
)
def test_a_skipped_key_schedule_names_the_key_not_an_ai_app(db, bells, monkeypatch, kind, title, body_start):
    from app.services.mcp_client_names import ClientIdentity
    from app.services.publish import notify

    monkeypatch.setattr(notify, "client_identity_for_grant", lambda db, grant_id: ClientIdentity(kind, "n8n"))
    monkeypatch.setattr(notify, "client_name_for_grant", lambda db, grant_id: "API key · n8n")
    notify.notify_mcp_schedule_skipped(
        db, user_id=uuid.uuid4(), post_id=uuid.uuid4(), dedup_key="d", grant_id=uuid.uuid4(), handle="acme",
    )
    (bell,) = bells
    assert bell["title"] == title
    assert bell["body"].startswith(body_start)
    assert bell["data"]["client_kind"] == kind and bell["data"]["client_label"] == "n8n"
    assert bell["data"]["i18n"]["params"]["client_kind"] == kind


def test_paced_out_reply_skip(db, bells, monkeypatch):
    from app.services.publish import notify
    from app.tasks.publisher import reply_gate

    monkeypatch.setattr(notify, "client_name_for_grant", lambda db, grant_id: None)
    reply_gate._notify_skipped(
        db, user_id=uuid.uuid4(), post_id=uuid.uuid4(), dedup_key="d3", grant_id=None, handle="acme"
    )
    assert bells[0]["data"]["i18n"] == {"key": "mcp_reply_paced", "params": {"handle": "acme", "handle_prefix": "@"}}


def test_a_page_is_named_bare_in_every_ai_app_row(db, bells, monkeypatch):
    """S7-T2: mcp_publish, mcp_schedule_skipped, mcp_reply_paced
    and mcp_approval_pending carry the registry's handle prefix, as post_failed
    does — "" for a Facebook Page, so neither the title nor the bell says
    "@reverie.example"."""
    from app.services.publish import approval_notify, notify
    from app.tasks.publisher import reply_gate
    from tests.factories import make_connection

    monkeypatch.setattr(notify, "_maybe_first_publish_email", lambda *a, **k: None)
    monkeypatch.setattr(notify, "client_name_for_grant", lambda db, grant_id: "Claude")
    monkeypatch.setattr(approval_notify, "client_name_for_grant", lambda db, grant_id: "Claude")
    user = make_user(db, is_app_reviewer=True)
    page = make_connection(db, user, platform="facebook", platform_user_id="100000000000009",
                           platform_username="reverie.example", auth_version="oauth2")
    ig = make_connection(db, user, platform="instagram", platform_user_id="17841400000000009",
                         platform_username="me", auth_version="oauth2")
    post_id = uuid.uuid4()
    notify.notify_mcp_publish(
        db, user_id=user.id, post_id=post_id, dedup_key="p1", grant_id=uuid.uuid4(),
        handle="reverie.example", permalink=None, connection_id=page.id,
    )
    notify.notify_mcp_schedule_skipped(
        db, user_id=user.id, post_id=post_id, dedup_key="p2", grant_id=None,
        handle="reverie.example", connection_id=page.id,
    )
    reply_gate._notify_skipped(
        db, user_id=user.id, post_id=post_id, dedup_key="p3", grant_id=None,
        handle="reverie.example", connection_id=page.id,
    )
    notify.notify_mcp_publish(
        db, user_id=user.id, post_id=post_id, dedup_key="p4", grant_id=uuid.uuid4(),
        handle="me", permalink=None, connection_id=ig.id,
    )
    approval_notify.notify_approval_pending(db, proposal_id="prop9", record={
        "user_id": str(user.id), "grant_id": None, "kind": "replies",
        "items": [{"preview": {"account": {"handle": "reverie.example", "platform": "facebook"}}}],
    })
    published, skipped, paced, ig_published, waiting = bells
    assert [b["data"]["i18n"]["params"]["handle_prefix"] for b in bells] == ["", "", "", "@", ""]
    assert published["title"] == "An AI app published to reverie.example"
    assert skipped["title"] == "A scheduled AI-app post to reverie.example was not published"
    assert paced["title"] == "A reply to reverie.example was not sent"
    assert ig_published["title"] == "An AI app published to @me"
    assert waiting["body"].startswith("Waiting to send 1 reply from reverie.example.")


@pytest.mark.parametrize(
    ("record", "params"),
    [
        (
            {"kind": "replies", "items": [{"preview": {"account": {"handle": "acme"}}}] * 3},
            {"kind": "replies", "count": 3, "handle": "acme", "handle_prefix": "@"},
        ),
        # Publish-now: the only single delivery still asked for.
        (
            {"kind": "publish", "post_id": "p", "connection_id": "c"},
            {"kind": "publish", "count": 1, "handle": None, "handle_prefix": "@"},
        ),
    ],
)
def test_approval_pending(db, bells, monkeypatch, record, params):
    from app.services.publish import approval_notify

    monkeypatch.setattr(approval_notify, "client_name_for_grant", lambda db, grant_id: None)
    user = make_user(db)
    approval_notify.notify_approval_pending(
        db, proposal_id="prop1", record={"user_id": str(user.id), "grant_id": None, **record}
    )
    assert bells[0]["data"]["i18n"] == {
        "key": "mcp_approval_pending",
        "params": {"client_name": None, **params, "client_kind": None, "client_label": None},
    }
    assert bells[0]["data"]["client_kind"] is None
