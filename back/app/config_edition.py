"""What this edition adds to the settings (app/config.py). The addresses all follow from FRONTEND_URL, the one
public address of the installation; nothing is sold here, so no payment key is asked for."""

import base64
import hashlib
import json
from typing import ClassVar, Optional
from urllib.parse import urlsplit

from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import model_validator
from pydantic_settings import BaseSettings


def _signing_jwk(secret: str) -> str:
    """The ES256 key Bluesky knows this installation by, the same at every start: made of its own secret,
    so nobody has to make one by hand."""
    order = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
    seed = hashlib.sha512(b"bluesky client key|" + secret.encode()).digest()
    key = ec.derive_private_key(int.from_bytes(seed, "big") % (order - 1) + 1, ec.SECP256R1())
    point = key.public_key().public_numbers()

    def field(number: int) -> str:
        return base64.urlsafe_b64encode(number.to_bytes(32, "big")).rstrip(b"=").decode()

    public = {"crv": "P-256", "kty": "EC", "x": field(point.x), "y": field(point.y)}
    kid = hashlib.sha256(json.dumps(public, separators=(",", ":"), sort_keys=True).encode()).hexdigest()[:32]
    return json.dumps({**public, "d": field(key.private_numbers().private_value), "kid": kid, "alg": "ES256", "use": "sig"})


class EditionSettings(BaseSettings):
    # Addresses of these domains sign up nowhere.
    OWN_EMAIL_DOMAINS: ClassVar[tuple[str, ...]] = ()
    # The public address people open, with no path: https://postory.example.com
    frontend_url: str = "http://localhost:3000"
    # The name letters come from, and the address people may write to. Empty: the app names none.
    mail_from_name: str = "Postory"
    support_email: str = ""
    # The code the owner's account is made with (services/owner.py); written by setup.sh.
    owner_code: Optional[str] = None
    # The steps a new account is led through before the app: the cloud edition's.
    HAS_WELCOME: ClassVar[bool] = False
    #: The page that tells a person how to add the MCP server.
    MCP_GUIDE_PATH: ClassVar[str] = "/settings/ai-apps"
    # Networks are reached with the owner's own apps, so one with no keys here is not offered
    # (services/networks/registry.py).
    own_network_apps: bool = True
    # The owner's TikTok app is reached with its production keys unless they ask for its sandbox.
    tiktok_use_sandbox: bool = False
    # Other origins that may call the API from a browser, beside FRONTEND_URL's own.
    allowed_origins: list[str] = []
    # The origin ChatGPT serves the in-chat cards from. Unset: FRONTEND_URL when it is https.
    mcp_widget_domain: Optional[str] = None
    # Bluesky's client id is the public address of client-metadata.json, which this API serves. Unset:
    # FRONTEND_URL's when it is https, else Bluesky's localhost mode.
    bluesky_client_id: Optional[str] = None

    @model_validator(mode="after")
    def _own_addresses(self) -> "EditionSettings":
        self.frontend_url = self.frontend_url.rstrip("/")
        if self.frontend_url not in self.allowed_origins:
            self.allowed_origins = [self.frontend_url, *self.allowed_origins]
        if self.frontend_url.startswith("https://"):
            if self.mcp_widget_domain is None:
                self.mcp_widget_domain = self.frontend_url
            if self.bluesky_client_id is None:
                self.bluesky_client_id = f"{self.frontend_url}/api/oauth/bluesky/client-metadata.json"
            from app.config import _DEFAULT_JWT_SECRET  # defined before the class that runs this

            # Never of the published default (a process given no secret, the chat worker): anyone could make it.
            if self.bluesky_client_secret_jwk is None and self.jwt_secret_key not in ("", _DEFAULT_JWT_SECRET):
                self.bluesky_client_secret_jwk = _signing_jwk(self.jwt_secret_key)
        return self

    # Subscriptions are the owner's own logins: nobody else here may spend them (services/llm/local_ai_access.py).
    LOCAL_AI_FOR_OWNER_ALONE: ClassVar[bool] = True

    @property
    def local_ai_on(self) -> bool:
        """Whether the subscription bridge may be called: it runs, and only this app can call it."""
        return bool(self.local_ai_bridge_url.strip() and self.local_ai_bridge_secret) or (
            self.environment.strip().lower() == "development"
        )

    @property
    def ollama_on(self) -> bool:
        """Whether an Ollama server may run the AI (``back/local_ai/ollama.py``): on an own server always, for its
        owner, at the address they set."""
        return True

    @property
    def sends_letters(self) -> bool:
        """Whether this installation has a mail server. Without one an account works at once."""
        return bool(self.mail_from or self.mail_username)

    def callback_origin(self) -> str:
        return self.frontend_url.rstrip("/")

    def default_mcp_origin(self) -> str:
        return self.frontend_url.rstrip("/")

    def public_origin(self) -> str:
        """The address this installation names itself by to others: an AI provider, a Mastodon server, a
        feed, an API error's type."""
        return (self.frontend_url or "").rstrip("/")

    def serves_documents_at(self, host: str) -> bool:
        """Whether an outside server can read what this install publishes at ``host`` over https."""
        return "." in host and not host.endswith((".localhost", ".local", ".internal")) and host != "127.0.0.1"

    def allowed_hosts(self) -> list[str]:
        named = (self.frontend_url, self.api_public_base_url, self.mcp_public_base_url)
        return sorted({host for url in named if url and (host := urlsplit(url).hostname)} | {"localhost", "127.0.0.1"})

    def check_edition_at_boot(self, is_production: bool) -> None:
        """Refusals that hold in a debug build too: none here."""

    def edition_worker_errors(self) -> list[str]:
        """The app starts with no AI key: a feature says which one it needs."""
        return []

    def edition_errors(self, is_production: bool) -> list[str]:
        if is_production and not (self.owner_code or "").strip():
            return ["OWNER_CODE is empty, so anyone could be the first to sign up: run ./setup.sh, which makes one"]
        return []
