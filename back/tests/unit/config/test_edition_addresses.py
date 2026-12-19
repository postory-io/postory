"""The open edition's addresses all follow from FRONTEND_URL; the cloud's are its own."""
from __future__ import annotations

import pytest

from app import edition
from app.config import _CALLBACKS, Settings

ENV = {"debug": True, "environment": "development"}


def _settings(monkeypatch, **values) -> Settings:
    for name in (*_CALLBACKS, "frontend_url", "allowed_origins", "mcp_widget_domain", "bluesky_client_id",
                 "mcp_public_base_url", "api_public_base_url", "r2_public_endpoint_url", "r2_endpoint_url",
                 "support_email"):
        monkeypatch.delenv(name.upper(), raising=False)
    return Settings(_env_file=None, **{**ENV, **values})


def test_a_callback_the_environment_names_wins(monkeypatch):
    s = _settings(monkeypatch, youtube_redirect_uri="https://own.example.com/cb")
    assert s.youtube_redirect_uri == "https://own.example.com/cb"
    assert s.threads_redirect_uri == f"{s.callback_origin()}/accounts/threads/callback"


@pytest.mark.skipif(edition.CLOUD, reason="the cloud edition's addresses are fixed")
def test_one_address_gives_every_other(monkeypatch):
    s = _settings(monkeypatch, frontend_url="https://social.example.com/")
    assert {getattr(s, name) for name in _CALLBACKS} == {f"https://social.example.com{p}" for p in _CALLBACKS.values()}
    assert s.allowed_origins == ["https://social.example.com"]
    assert "social.example.com" in s.allowed_hosts()
    assert s.mcp_public_origin == s.mcp_widget_domain == "https://social.example.com"
    assert s.bluesky_client_id == "https://social.example.com/api/oauth/bluesky/client-metadata.json"


@pytest.mark.skipif(edition.CLOUD, reason="the cloud edition sells and needs its keys")
def test_a_hardened_start_needs_its_own_secrets_and_nothing_else(monkeypatch):
    with pytest.raises(ValueError) as refused:
        Settings(_env_file=None, debug=False, environment="production", jwt_secret_key="", token_encryption_key="", owner_code=" ")
    said = str(refused.value)
    assert "JWT_SECRET_KEY" in said and "TOKEN_ENCRYPTION_KEY" in said and "OWNER_CODE" in said
    assert "STRIPE" not in said and "ANTHROPIC" not in said


@pytest.mark.skipif(not edition.CLOUD, reason="the cloud edition alone")
def test_the_cloud_keeps_its_own_hosts(monkeypatch):
    s = _settings(monkeypatch)
    assert {"postory.io", "www.postory.io"} <= set(s.allowed_hosts())
    assert s.callback_origin() == "https://postory.io"


def test_an_address_others_open_is_signed_for_the_stores_public_host(monkeypatch):
    from app.services import r2_storage

    def clear():
        r2_storage.get_r2_client.cache_clear()
        r2_storage._public_client.cache_clear()

    for name, value in {"r2_account_id": None, "r2_access_key_id": "k", "r2_secret_access_key": "s",
                        "r2_bucket_name": "media", "r2_endpoint_url": "http://minio:9000"}.items():
        monkeypatch.setattr(r2_storage.settings, name, value)
    try:
        monkeypatch.setattr(r2_storage.settings, "r2_public_endpoint_url", "https://social.example.com")
        clear()
        put = r2_storage.generate_presigned_upload_url("u/a.png", "image/png")
        assert put.startswith("https://social.example.com/media/u/a.png?")
        assert r2_storage.generate_presigned_get_url("u/a.png").startswith("https://social.example.com/media/u/a.png?")
        # A local http address is one only the browser opens: the server reads the store from inside.
        monkeypatch.setattr(r2_storage.settings, "r2_public_endpoint_url", "http://localhost:3000")
        clear()
        assert r2_storage.generate_presigned_upload_url("u/a.png", "image/png").startswith("http://localhost:3000/media/")
        assert r2_storage.generate_presigned_get_url("u/a.png").startswith("http://minio:9000/media/")
    finally:
        clear()
