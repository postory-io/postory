"""What an own server's settings work out for themselves."""
import json

import pytest
from authlib.jose import JsonWebKey, jwt

from app import edition
from app.config import _DEFAULT_JWT_SECRET, Settings

pytestmark = pytest.mark.skipif(edition.CLOUD, reason="the open edition's settings")


def open_settings(**values) -> Settings:
    return Settings(_env_file=None, **{"debug": True, "environment": "development",
                                       "bluesky_client_secret_jwk": None, **values})


def test_bluesky_gets_one_signing_key_made_of_the_servers_own_secret():
    raw = open_settings(frontend_url="https://post.example.com", jwt_secret_key="a" * 40).bluesky_client_secret_jwk
    again = open_settings(frontend_url="https://post.example.com", jwt_secret_key="a" * 40).bluesky_client_secret_jwk
    other = open_settings(frontend_url="https://post.example.com", jwt_secret_key="b" * 40).bluesky_client_secret_jwk
    assert raw == again != other
    key = JsonWebKey.import_key(json.loads(raw))
    token = jwt.encode({"alg": "ES256"}, {"sub": "x"}, key)
    assert jwt.decode(token, JsonWebKey.import_key(key.as_dict(is_private=False)))["sub"] == "x"
    assert "d" not in key.as_dict(is_private=False)


def test_the_subscription_bridge_is_on_only_with_its_address_and_secret():
    on = {"local_ai_bridge_url": "http://ai-bridge:8765", "local_ai_bridge_secret": "s", "environment": "test"}
    assert open_settings(**on).local_ai_on is True
    assert open_settings(**{**on, "local_ai_bridge_secret": ""}).local_ai_on is False
    assert open_settings(**{**on, "local_ai_bridge_url": ""}).local_ai_on is False


def test_a_process_given_no_secret_makes_no_bluesky_key_of_the_published_default():
    """The chat worker gets no JWT_SECRET_KEY: a key made of the default would be anyone's to make."""
    worker = open_settings(debug=False, environment="production", service_role="agent-worker",
                           frontend_url="https://post.example.com", r2_endpoint_url="http://files:7070",
                           r2_access_key_id="k", r2_secret_access_key="s", jwt_secret_key=_DEFAULT_JWT_SECRET)
    assert worker.bluesky_client_secret_jwk is None
