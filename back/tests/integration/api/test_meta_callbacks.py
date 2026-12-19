"""Meta's Deauthorize and Data Deletion callbacks.

Real router and DB; the request is signed the way Meta signs it
(``base64url(HMAC-SHA256(secret, base64url(payload))).base64url(payload)``).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.config import settings
from app.models.social_connection import SocialConnection
from app.services.connectors.meta_callbacks import deauthorize_meta_account
from app.services.connectors.meta_signed_request import (
    InvalidSignedRequest,
    parse_signed_request,
)
from tests.factories import make_connection, make_threads_connection, make_user

#: Issued as the tests run: a row made since a request is none of its business (the last section).
def issued_now() -> int:
    """Meta's request time, read when the request is made: a module-level one goes stale in a long run, and rows
    made more than a minute after it are taken for later grants the callback must not touch."""
    return int(time.time())
SECRETS = {"threads": "threads-secret", "instagram": "ig-secret", "meta": "fb-secret"}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def sign(secret: str, payload: dict) -> str:
    encoded = _b64(json.dumps(payload).encode())
    sig = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).digest()
    return f"{_b64(sig)}.{encoded}"


def payload(user_id: str = "1789", **extra) -> dict:
    return {"algorithm": "HMAC-SHA256", "issued_at": issued_now(), "user_id": user_id, **extra}


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    monkeypatch.setattr(settings, "threads_app_secret", SECRETS["threads"])
    monkeypatch.setattr(settings, "instagram_app_secret", SECRETS["instagram"])
    monkeypatch.setattr(settings, "meta_app_secret", SECRETS["meta"])


@pytest.fixture()
def _sessions_table(db):
    """The ADK ``sessions`` table disconnect scrubs (absent from the migrated template)."""
    db.execute(
        text(
            "CREATE TABLE IF NOT EXISTS sessions ("
            "app_name VARCHAR(128) NOT NULL, user_id VARCHAR(128) NOT NULL, "
            "id VARCHAR(128) NOT NULL, state JSONB NOT NULL, "
            "create_time TIMESTAMP NOT NULL, update_time TIMESTAMP NOT NULL, "
            "PRIMARY KEY (app_name, user_id, id))"
        )
    )
    db.flush()


# --- parse_signed_request ---------------------------------------------------


@pytest.mark.parametrize("product", ["threads", "instagram", "meta"])
def test_each_secret_verifies_and_names_its_product(product):
    sent = payload()
    parsed = parse_signed_request(sign(SECRETS[product], sent), SECRETS)
    assert parsed["product"] == product
    assert parsed["user_id"] == "1789"
    assert parsed["issued_at"] == sent["issued_at"]


def test_forged_signature_is_refused():
    with pytest.raises(InvalidSignedRequest, match="bad signature"):
        parse_signed_request(sign("not-our-secret", payload()), SECRETS)


def test_tampered_payload_is_refused():
    sig, _ = sign(SECRETS["threads"], payload("1789")).split(".")
    forged = f"{sig}.{_b64(json.dumps(payload('42')).encode())}"
    with pytest.raises(InvalidSignedRequest, match="bad signature"):
        parse_signed_request(forged, SECRETS)


def test_wrong_algorithm_is_refused():
    with pytest.raises(InvalidSignedRequest, match="algorithm"):
        parse_signed_request(
            sign(SECRETS["threads"], payload(algorithm="HMAC-SHA1")), SECRETS
        )


@pytest.mark.parametrize("raw", ["", "no-dot", "a.b.c", "!!!.???"])
def test_malformed_is_refused(raw):
    with pytest.raises(InvalidSignedRequest):
        parse_signed_request(raw, SECRETS)


def test_no_configured_secret_refuses_everything():
    with pytest.raises(InvalidSignedRequest):
        parse_signed_request(sign(SECRETS["threads"], payload()), {})


def _ig(db, platform_user_id, variant, *, signer=None, exempt=False, **meta):
    """An Instagram row connected one way (``variant``); ``variant=None`` is a
    row from before the variant was written."""
    auth = {"meta_user_id": signer or platform_user_id, **meta}
    if variant:
        auth["auth_variant"] = variant
    return make_connection(
        db, make_user(db), platform="instagram", platform_user_id=platform_user_id,
        platform_auth_meta=json.dumps(auth), ownership_exempt=exempt,
    )


def _fb_page(db, page_id, signer):
    return make_connection(
        db, make_user(db), platform="facebook", platform_user_id=page_id,
        platform_auth_meta=json.dumps({"auth_variant": "facebook_login", "meta_user_id": signer, "page_id": page_id}),
    )


# --- routes -------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/meta/deauthorize", "/api/meta/data-deletion"])
def test_routes_refuse_forged_wrong_algorithm_and_missing(client, path):
    forged = sign("not-our-secret", payload())
    sha1 = sign(SECRETS["threads"], payload(algorithm="HMAC-SHA1"))
    for data in ({"signed_request": forged}, {"signed_request": sha1}, {}):
        resp = client.post(path, data=data)
        assert resp.status_code == 400, (data, resp.text)
        assert resp.json()["detail"] == "Invalid signed_request"


def test_deauthorize_marks_only_that_accounts_rows_revoked(client, db):
    user = make_user(db)
    target = make_threads_connection(db, user, platform_user_id="1789")
    other = make_threads_connection(db, user, platform_user_id="2000")
    # An Instagram row with the same id is another product's account.
    ig = make_connection(db, make_user(db), platform="instagram", platform_user_id="1789")

    resp = client.post(
        "/api/meta/deauthorize",
        data={"signed_request": sign(SECRETS["threads"], payload("1789"))},
    )

    assert resp.status_code == 200, resp.text
    for row in (target, other, ig):
        db.refresh(row)
    assert target.token_status == "revoked"
    assert target.access_token is not None  # marked dead, not deleted
    assert other.token_status == "valid"
    assert ig.token_status == "valid"


def test_meta_product_reaches_facebook_and_instagram_rows(client, db):
    fb = make_connection(db, make_user(db), platform="facebook", platform_user_id="55")
    ig = _ig(db, "55", "facebook_login")
    th = make_threads_connection(db, make_user(db), platform_user_id="55")

    resp = client.post(
        "/api/meta/deauthorize",
        data={"signed_request": sign(SECRETS["meta"], payload("55"))},
    )

    assert resp.status_code == 200
    for row in (fb, ig, th):
        db.refresh(row)
    assert (fb.token_status, ig.token_status, th.token_status) == ("revoked", "revoked", "valid")


def test_data_deletion_removes_the_rows_and_answers_url_and_code(client, db, _sessions_table):
    user = make_user(db)
    target = make_threads_connection(db, user, platform_user_id="1789")
    keep = make_threads_connection(db, user, platform_user_id="2000")
    target_id, keep_id = target.id, keep.id
    signed = sign(SECRETS["threads"], payload("1789"))

    resp = client.post("/api/meta/data-deletion", data={"signed_request": signed})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    code = body["confirmation_code"]
    assert len(code) == 18 and code.isalnum()
    assert body["url"] == f"{settings.frontend_url.rstrip('/')}/data-deletion?code={code}"
    db.expire_all()
    assert db.get(SocialConnection, target_id) is None
    assert db.get(SocialConnection, keep_id) is not None

    # The code is storage-free and stable: Meta's retry gets the same one.
    again = client.post("/api/meta/data-deletion", data={"signed_request": signed})
    assert again.status_code == 200
    assert again.json()["confirmation_code"] == code


def test_data_deletion_with_no_rows_still_answers(client, db):
    resp = client.post(
        "/api/meta/data-deletion",
        data={"signed_request": sign(SECRETS["instagram"], payload("nobody"))},
    )
    assert resp.status_code == 200
    assert resp.json()["confirmation_code"]


def test_the_status_page_knows_only_the_codes_it_answered(client, db):
    """S7-T2: /data-deletion said "processed" for any code; the
    status route answers processed only for a code this server sealed."""
    resp = client.post(
        "/api/meta/data-deletion",
        data={"signed_request": sign(SECRETS["instagram"], payload("someone"))},
    )
    code = resp.json()["confirmation_code"]

    def status(value):
        r = client.get("/api/meta/data-deletion/status", params={"code": value})
        assert r.status_code == 200, r.text
        return r.json()["status"]

    assert status(code) == "processed"
    assert status(code.lower()) == "processed"
    assert status("ABCDEF123456") == "unknown"  # an invented (or pre-seal) code
    forged = code[:12] + ("0" if code[12] != "0" else "1") + code[13:]
    assert status(forged) == "unknown"
    assert status("") == "unknown"


# --- each app reaches only the rows it authorized ------
# Instagram Login's user id is the Instagram account id — the id an "Instagram
# (via Facebook)" row stores too. Removing the Instagram-Login app revoked and
# deleted rows Facebook Login still serves.


def _deauthorize(client, product, user_id):
    resp = client.post("/api/meta/deauthorize", data={"signed_request": sign(SECRETS[product], payload(user_id))})
    assert resp.status_code == 200, resp.text


def test_instagram_app_leaves_a_facebook_login_row_of_the_same_id(client, db):
    via_fb = _ig(db, "1789", "facebook_login", signer="1789", page_id="P1")

    assert deauthorize_meta_account(db, "instagram", "1789") == 0
    _deauthorize(client, "instagram", "1789")

    db.refresh(via_fb)
    assert via_fb.token_status == "valid"


def test_instagram_app_revokes_its_own_instagram_login_row(client, db):
    own = _ig(db, "1789", "instagram_login")
    legacy = _ig(db, "1790", None)  # no variant, no Page: Instagram Login

    _deauthorize(client, "instagram", "1789")
    _deauthorize(client, "instagram", "1790")

    db.refresh(own)
    db.refresh(legacy)
    assert (own.token_status, legacy.token_status) == ("revoked", "revoked")


def test_meta_app_revokes_page_and_facebook_login_rows_not_instagram_login(client, db):
    page = _fb_page(db, "P1", signer="FB9")
    via_fb = _ig(db, "1789", "facebook_login", signer="FB9", page_id="P1")
    legacy_via_fb = _ig(db, "1791", None, signer="FB9", page_id="P2")  # a Page id: via Facebook
    ig_login = _ig(db, "FB9", "instagram_login")  # the same id, the other app's grant

    _deauthorize(client, "meta", "FB9")

    for row in (page, via_fb, legacy_via_fb, ig_login):
        db.refresh(row)
    assert (page.token_status, via_fb.token_status, legacy_via_fb.token_status) == ("revoked",) * 3
    assert ig_login.token_status == "valid"


def test_data_deletion_reaches_only_the_signing_apps_rows(client, db, _sessions_table):
    via_fb = _ig(db, "1789", "facebook_login", signer="FB9", page_id="P1")
    page = _fb_page(db, "P1", signer="FB9")
    ig_login = _ig(db, "1789", "instagram_login", exempt=True)
    via_fb_id, page_id, ig_login_id = via_fb.id, page.id, ig_login.id

    resp = client.post("/api/meta/data-deletion", data={"signed_request": sign(SECRETS["instagram"], payload("1789"))})
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(SocialConnection, ig_login_id) is None
    assert db.get(SocialConnection, via_fb_id) is not None
    assert db.get(SocialConnection, page_id) is not None

    survivor = _ig(db, "FB9", "instagram_login")  # the Facebook app's id on an Instagram-Login row
    survivor_id = survivor.id
    resp = client.post("/api/meta/data-deletion", data={"signed_request": sign(SECRETS["meta"], payload("FB9"))})
    assert resp.status_code == 200, resp.text
    db.expire_all()
    assert db.get(SocialConnection, via_fb_id) is None
    assert db.get(SocialConnection, page_id) is None
    assert db.get(SocialConnection, survivor_id) is not None


# --- a request sent again later -------------------------------------------------
# The signature never expires, and neither may a deletion request: what is left alone is the account
# connected after it was issued.


def _ago(**delta) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**delta)


def test_an_old_deauthorize_leaves_an_account_granted_again_since(client, db):
    again = make_threads_connection(db, make_user(db), platform_user_id="1789",
                                    created_at=_ago(days=30), token_refreshed_at=_ago(hours=1))
    still = make_threads_connection(db, make_user(db), platform_user_id="1789", ownership_exempt=True,
                                    created_at=_ago(days=30), token_refreshed_at=_ago(days=9))
    old = int(_ago(days=2).timestamp())
    resp = client.post("/api/meta/deauthorize",
                       data={"signed_request": sign(SECRETS["threads"], payload("1789", issued_at=old))})
    assert resp.status_code == 200
    for row in (again, still):
        db.refresh(row)
    assert (again.token_status, still.token_status) == ("valid", "revoked")


def test_an_old_deletion_still_deletes_the_rows_it_was_for_and_no_later_one(client, db, _sessions_table):
    asked_for = make_threads_connection(db, make_user(db), platform_user_id="1789", created_at=_ago(days=30),
                                        token_refreshed_at=_ago(hours=1))
    later = make_threads_connection(db, make_user(db), platform_user_id="1789", ownership_exempt=True,
                                    created_at=_ago(hours=1))
    asked_id, later_id = asked_for.id, later.id
    old = int(_ago(days=2).timestamp())
    resp = client.post("/api/meta/data-deletion",
                       data={"signed_request": sign(SECRETS["threads"], payload("1789", issued_at=old))})
    assert resp.status_code == 200 and resp.json()["confirmation_code"]
    db.expire_all()
    assert db.get(SocialConnection, asked_id) is None
    assert db.get(SocialConnection, later_id) is not None


def test_a_request_with_no_issue_time_acts_as_ever(client, db):
    row = make_threads_connection(db, make_user(db), platform_user_id="1789")
    signed = sign(SECRETS["threads"], {"algorithm": "HMAC-SHA256", "user_id": "1789"})
    assert client.post("/api/meta/deauthorize", data={"signed_request": signed}).status_code == 200
    db.refresh(row)
    assert row.token_status == "revoked"
