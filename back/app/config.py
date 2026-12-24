from datetime import datetime
from functools import lru_cache
from typing import Optional

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import SettingsConfigDict

from app.config_edition import EditionSettings

# Insecure placeholder shipped as the jwt_secret_key default. Must never be the
# effective value in production — see _validate_production_secrets below.
_DEFAULT_JWT_SECRET = "change-this-in-production-to-a-secure-random-string"


#: The page each provider sends the user back to, registered in that provider's app.
_CALLBACKS = {
    **{f"{network}_redirect_uri": f"/accounts/{network}/callback" for network in (
        "google_business", "youtube", "tiktok", "pinterest", "discord", "threads", "x", "bluesky", "linkedin")},
    "meta_redirect_uri_facebook": "/accounts/facebook/callback",
    "meta_redirect_uri_instagram": "/accounts/instagram/callback",
    "x_auth_redirect_uri": "/auth/x/callback",
}


class Settings(EditionSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Postory API"
    # Postory Cloud, for a copy somebody runs themselves (services/cloud_link): a key from its Settings →
    # API keys links the owner's account at once; without one anybody links their own in Settings.
    postory_cloud_url: str = "https://postory.io"
    postory_cloud_key: Optional[str] = None
    # A copy's weekly ping to Postory Cloud (tasks/copy_ping.py): an id made of this server's secret, the version,
    # the edition, whether it is linked and about how many accounts it has. "off" sends nothing: no ping, and no
    # hourly read of what the cloud offers (services/cloud_link/offer.py) — only what a person here links or asks for.
    postory_telemetry: str = "on"
    app_version: str = "1.0.0"
    debug: bool = False
    environment: str = "development"

    # Server
    host: str = "0.0.0.0"
    port: int = 5551

    # Database
    database_url: str = "postgresql://postgres:postgres@localhost:5432/postory"

    # The direct Gemini API key: Gemini Helium (the chat agent model) goes here first,
    # OpenRouter its fallback (agents/gemini_direct.py). Unset: OpenRouter only.
    # GEMINI_BASE_URL points the client elsewhere (a local stub in a test); unset in production.
    gemini_api_key: Optional[str] = None
    gemini_base_url: Optional[str] = None

    # Google OAuth (Sign in with Google)
    # Used to validate the audience of access tokens / ID tokens that the FE
    # sends to /api/auth/google. Must match the OAuth client_id the FE renders
    # (NEXT_PUBLIC_GOOGLE_CLIENT_ID).
    google_oauth_client_id: Optional[str] = None
    google_oauth_client_secret: Optional[str] = None
    # Google Business Profile connect (services/connectors/google_business.py):
    # its own OAuth client, else the sign-in one above. Empty both = off (503).
    google_business_client_id: Optional[str] = None
    google_business_client_secret: Optional[str] = None
    google_business_redirect_uri: str = ""
    # YouTube connect (services/connectors/youtube.py): its own OAuth client in
    # the "Postory YouTube" Cloud project (no fallback). Empty = off (503).
    youtube_client_id: Optional[str] = None
    youtube_client_secret: Optional[str] = None
    youtube_redirect_uri: str = ""

    # OpenRouter: every model (chat, writing, pictures, videos) and the embeddings.
    openrouter_api_key: Optional[str] = None
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # fal.ai: the ByteDance video upscaler (services/videos/fal.py). Unset: its two upscale
    # options fail as provider_unavailable; Flux (OpenRouter) still works.
    fal_key: Optional[str] = None
    # A stand-in on this machine that answers for the picture and video providers (OpenRouter's pictures and videos,
    # fal.ai), so a development stack makes none it pays for; the chat models are not touched. Unset: the providers
    # themselves. Production ignores it (services/ai_access.media_standin).
    ai_media_base_url: Optional[str] = None
    # Shared single-call analysis runs on Haiku through services/llm/client.py.
    llm_default_model: str = Field("claude-haiku-5-5", validation_alias=AliasChoices("LLM_DEFAULT_MODEL", "ANALYZER_LLM_MODEL"))
    # Multimodal model used for shared image analysis.
    llm_vision_model: str = Field("claude-haiku-5-5", validation_alias=AliasChoices("LLM_VISION_MODEL", "ANALYZER_VISION_MODEL"))

    # Email (FastAPI-Mail)
    mail_username: Optional[str] = None
    mail_password: Optional[str] = None
    mail_from: Optional[str] = None
    mail_port: int = 587
    mail_server: str = "smtp.gmail.com"
    mail_starttls: bool = True
    mail_ssl_tls: bool = False
    mail_use_credentials: bool = True
    # Reply-To on every outgoing letter. Unset = fall back to support_email.
    mail_reply_to: str | None = None

    @property
    def telemetry_off(self) -> bool:
        """POSTORY_TELEMETRY=off: this copy calls Postory Cloud only for what a person here links or asks for."""
        return (self.postory_telemetry or "").strip().lower() in {"off", "false", "0", "no"}

    @property
    def reply_to_email(self) -> str:
        return self.mail_reply_to or self.support_email

    @property
    def reply_to(self) -> list[str]:
        """A letter's Reply-To; none when this install names no address."""
        return [self.reply_to_email] if self.reply_to_email else []

    # TikTok OAuth (TIKTOK_USE_SANDBOX's default is the edition's, config_edition.py)
    tiktok_sandbox_client_key: Optional[str] = None
    tiktok_sandbox_client_secret: Optional[str] = None
    tiktok_client_key: Optional[str] = None
    tiktok_client_secret: Optional[str] = None
    tiktok_redirect_uri: str = ""
    # Pinterest API v5 (services/connectors/pinterest.py). Empty = connecting is
    # off (503 pinterest_not_configured). PINTEREST_API_BASE: Trial access's
    # sandbox host (https://api-sandbox.pinterest.com/v5) for test calls.
    pinterest_client_id: Optional[str] = None
    pinterest_client_secret: Optional[str] = None
    pinterest_redirect_uri: str = ""
    pinterest_api_base: str = "https://api.pinterest.com/v5"
    # Discord (services/discord_servers): the app's OAuth2 client and its bot's token. Empty =
    # connecting is off (503 discord_not_configured).
    discord_client_id: Optional[str] = None
    discord_client_secret: Optional[str] = None
    discord_bot_token: Optional[str] = None
    discord_redirect_uri: str = ""

    threads_app_id: Optional[str] = None
    threads_app_secret: Optional[str] = None
    threads_redirect_uri: str = ""
    # Meta apps beside Threads (Facebook Login, Instagram Login). Their secrets
    # also verify Meta's signed deauthorize / data-deletion callbacks
    # (services/connectors/meta_signed_request.py). Empty = that product is off.
    meta_app_id: Optional[str] = None
    meta_app_secret: Optional[str] = None
    instagram_app_id: Optional[str] = None
    instagram_app_secret: Optional[str] = None
    # Meta connect (services/connectors/meta_oauth.py): each network's callback
    # page, registered in the Meta app; the network rides the state. A local
    # stack uses these too — Meta refuses localhost for a live app.
    meta_redirect_uri_facebook: str = ""
    meta_redirect_uri_instagram: str = ""
    # Facebook Login for Business configuration id; set, it replaces ``scope``
    # in the Facebook dialog.
    meta_login_config_id: Optional[str] = None

    # X (Twitter) OAuth 2.0 (PKCE) — confidential client (client_id + secret).
    x_client_id: Optional[str] = None
    x_client_secret: Optional[str] = None
    # App-only bearer for the official X API v2 (used for counts/recent).
    x_bearer_key: Optional[str] = None
    x_redirect_uri: str = ""
    # Sign-in / sign-up with X. A SECOND redirect URI on the same X app: the
    # connect flow lands on /accounts/x/callback with a session already in hand,
    # while this one lands on a public page that mints the session. Both must be
    # registered in the X developer portal.
    x_auth_redirect_uri: str = ""

    bluesky_redirect_uri: str = ""
    # ES256 private JWK JSON string (generate with authlib / cookbook generate_jwk.py).
    bluesky_client_secret_jwk: Optional[str] = None

    # Salt for hashing client IPs before they touch Redis/Postgres. Falls back to
    # jwt_secret_key so an unset value is never a plaintext-IP situation.
    ip_hash_salt: Optional[str] = None

    # LinkedIn OAuth 2.0
    linkedin_client_id: Optional[str] = None
    linkedin_client_secret: Optional[str] = None
    linkedin_redirect_uri: str = ""

    # Exa AI (web search)
    exa_ai_api_key: Optional[str] = None

    # AI on a person's own Claude, ChatGPT, Grok or Gemini subscription (services/llm/local_ai.py): the
    # local bridge's URL (local_ai/README.md) and the secret both sides hold. Who may use it is
    # `local_ai_on` (config_edition.py) and services/llm/local_ai_access.py; they also opt in in General
    # settings and select a source explicitly.
    local_ai_bridge_url: str = ""
    local_ai_bridge_secret: str = ""
    # A remote Ollama server behind auth (back/local_ai/ollama.py): its address and key, the owner's, in the
    # server's environment only, never the database. The key goes only to that address, whatever one a user types.
    ollama_url: str = ""
    ollama_api_key: str = ""

    # Token encryption (Fernet key for encrypting OAuth tokens at rest)
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    token_encryption_key: Optional[str] = None
    # Retired keys, newest first, comma-separated. Values encrypted under any of
    # them still decrypt; everything written from now on uses the current key.
    #
    # Without this, rotating TOKEN_ENCRYPTION_KEY is not a migration, it is data
    # loss with no error message: decrypt_value() treats an undecryptable value
    # as "legacy plaintext" and hands the raw ciphertext back, so every stored
    # OAuth token silently turns into garbage and every social connection breaks
    # at once. scripts/rotate_token_encryption_key.py holds the procedure.
    token_encryption_key_previous: Optional[str] = None

    # Tool connectors broker: the agent-worker asks `back` to
    # call a user's MCP server over POST /internal/tool-connectors/*, signed with
    # HMAC-SHA256 under this shared secret (both roles hold it). Unset in a role:
    # the endpoint answers 503 and the worker offers no connector tools.
    tool_broker_secret: Optional[str] = None
    # Where the worker reaches `back` inside the Docker network (a worktree stack: wt-back).
    tool_broker_url: str = "http://back:5551"

    # Security / JWT
    jwt_secret_key: str = _DEFAULT_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_days: int = 30

    # Registration gate (alpha testing)
    registration_enabled: bool = False

    # Plan limit enforcement master switch. When False, usage is still metered
    # everywhere but no limit/feature check ever blocks a request — a one-line
    # ops kill-switch (e.g. to honor a free-promo window). See plan_limits.py.
    plan_enforcement_enabled: bool = True

    # One-time deploy grace for the subscriptions launch: scheduled posts created
    # BEFORE this instant are exempt from the plan's connection-suspension hold, so
    # posts scheduled before limits existed still publish even on a now-suspended
    # account. New posts to suspended accounts are still blocked at create time.
    # Set to the deploy timestamp (UTC I1, e.g. "2026-06-19T12:00:00Z"); when
    # unset, no post is grandfathered (normal suspend-and-hold behavior). Only
    # matters while plan_enforcement_enabled is True. See tasks/scheduler.py.
    scheduled_posts_grandfather_before: Optional[datetime] = None

    # Ngrok (local HTTPS tunnel for OAuth testing)
    ngrok_domain: Optional[str] = None

    # Cloudflare R2
    r2_account_id: Optional[str] = None
    r2_access_key_id: Optional[str] = None
    r2_secret_access_key: Optional[str] = None
    r2_bucket_name: str = "postory-media"
    r2_public_url: Optional[str] = None
    # S3-compatible endpoint override; unset targets Cloudflare R2 at
    # https://<account>.r2.cloudflarestorage.com. Any other server (MinIO, Ceph, a
    # self-hosted gateway) also forces path-style addressing, since virtual-host
    # style needs wildcard DNS they rarely have — see r2_storage.get_r2_client.
    # The e2e stack points it at a local MinIO for the real presign → PUT chain.
    r2_endpoint_url: Optional[str] = None
    # The same store's address as a browser and the networks reach it, when R2_ENDPOINT_URL is one only
    # this server sees (http://minio:9000 in a compose file). Unset: R2_ENDPOINT_URL signs for everyone.
    r2_public_endpoint_url: Optional[str] = None

    @property
    def r2_configured(self) -> bool:
        return bool((self.r2_account_id or self.r2_endpoint_url) and self.r2_access_key_id and self.r2_secret_access_key)

    # User-post storage + semantic search must use the same route so stored and
    # query vectors stay compatible. OpenRouter avoids a separate OPENAI_API_KEY.
    post_embedding_model: str = "openrouter/openai/text-embedding-3-small"

    # Public origin the MCP OAuth issuer lives behind (no trailing slash, no
    # path — "/mcp" is appended). MCP clients fetch the RFC 8414/9728
    # metadata from this origin, so it must be what THEY can reach: the public
    # site in production, the host-mapped backend port in dev (the SDK rejects
    # plain-HTTP issuers except localhost). Override via MCP_PUBLIC_BASE_URL
    # e.g. for an ngrok tunnel.
    mcp_public_base_url: Optional[str] = None
    # More https origins the cards may load Postory's own media from, beside
    # r2_public_url's (comma-separated; each https, no wildcard, no path —
    # widgets/build.py drops anything else): a tunnel in front of a local MinIO
    # or a media custom domain. MCP_CARD_MEDIA_ORIGINS. Unset in production.
    mcp_card_media_origins: str = ""

    @property
    def mcp_public_origin(self) -> str:
        if self.mcp_public_base_url:
            return self.mcp_public_base_url.rstrip("/")
        return self.default_mcp_origin()

    # ----------------------------------------------------------------------- #
    # MCP kill switches and per-user caps.
    #
    # The two switches are one-line ops levers, exactly like
    # `plan_enforcement_enabled` above: flip either to False and the matching
    # class of MCP tool refuses immediately, with reads untouched. They do NOT
    # gate the SEARCH class — a semantic search is a read, and a switch named
    # "writes" must not silently turn it off.
    mcp_writes_enabled: bool = True
    mcp_publish_enabled: bool = True

    # Outgoing webhooks (services/webhooks): a target must be https on a public
    # address, re-resolved and pinned on every attempt. True ONLY in a local
    # stack's override (a receiver on the Docker network or the host, plain
    # http allowed); production never sets it — a test asserts the default.
    webhooks_allow_private_targets: bool = False

    # RSS feeds to Studio drafts (services/feeds), both for a local stack's
    # override only — production never sets either (a test asserts the defaults):
    # * feeds_allow_private_targets: a feed URL may be plain http on a private or
    #   local address (a test feed served on the host), unpinned;
    # * feeds_stub_studio_turn: a feed entry's Studio turn writes one canned post
    #   instead of running the model (the project runs no model in a session); the
    #   session, credit gate, charge, save, placement and notification stay real.
    feeds_allow_private_targets: bool = False
    feeds_stub_studio_turn: bool = False

    # A Studio chat turn runs no model — a local stack's override only (the project
    # runs no model in a session; services/sessions/stub_turn.py). A message that is
    # `stub:` + JSON {"intent": "SCHEDULE", "plan": {...}} runs the real graph with
    # that plan in place of the router and planner, and so does a button no model
    # reads (Delete forever, Publish now…); any other message writes one canned post
    # and its per-network versions with a canned writer instead of the graph. The
    # gates, accounts, ops, refusals, receipts, charge and save stay real. Production
    # never sets it (a test asserts the default).
    studio_stub_turn: bool = False

    # Postory Agent chat v2 (agents/graph/agent_v2): every user's Home chat runs
    # the one-agent graph (services/agent_runner). The kill switch, AGENT_V2_ENABLED=false.
    agent_v2_enabled: bool = True

    # AI images (services/images): True ONLY in a local stack's override — the
    # provider call returns a drawn placeholder with a fixed usage.cost instead of
    # calling OpenRouter (the project runs no model in a session); the credit
    # check, storage, ledger charge and polling stay real. Production never sets
    # it (a test asserts the default).
    images_stub_provider: bool = False

    # The composer's post assistant (services/assistant_edit) answers with a
    # canned edit instead of calling the model — a local stack's override only,
    # so its copilot can be walked end to end without a model call (the project
    # runs none in a session); the credit gate, charge, length check and edit
    # log stay real. Production never sets it (a test asserts the default).
    assistant_stub_model: bool = False

    # Fixed-window caps per user per tool class (app/mcp/ratelimit.py). An agent
    # loop is the threat these exist for, not a human at a keyboard: READ and
    # SEARCH are sized so a real conversation never notices, while the write,
    # delete and publish numbers are deliberately small enough that a runaway
    # loop stops after a handful of actions. A dash in the plan's table means
    # that window is not metered for the class, which is why not every class has
    # all three. Reviewed with us.
    mcp_read_per_minute: int = 120
    mcp_read_daily_cap: int = 5000
    mcp_search_per_minute: int = 30
    mcp_search_daily_cap: int = 500
    mcp_write_per_minute: int = 30
    mcp_write_daily_cap: int = 300
    mcp_import_per_minute: int = 10
    mcp_import_daily_cap: int = 60
    # One unit a file: a full X post (20 photos) fits one minute.
    mcp_media_per_minute: int = 20
    mcp_media_daily_cap: int = 60
    mcp_delete_hourly_cap: int = 20
    mcp_delete_daily_cap: int = 100
    # PUBLISH has no hourly window any more: the per-X-
    # account pace below is what protects an account from X, so the per-user
    # daily number is only a runaway-loop ceiling across all accounts.
    mcp_publish_daily_cap: int = 100

    # Per-X-account posting pace for AI-app publish and schedule
    # (app/services/publish/pacing.py). Every Postory delivery to the account
    # counts — web and AI app alike — but only AI-app actions are refused. A
    # hard block with no override: X restricts or bans accounts that post this
    # often.
    mcp_account_min_gap_minutes: int = 10
    mcp_account_daily_cap: int = 30
    # Replies have their own lane (app/services/publish/reply_pacing.py): a
    # reply neither consumes nor is refused by the post budget above, and the
    # remedy for a refusal is to wait, not to reschedule. Seconds, not minutes,
    # deliberately — the cadence a reply batch stamps its queued rows apart and
    # the floor the pace refuses inside must be the same number in the same
    # unit, so reply_pacing.REPLY_SPACING derives from this setting instead of
    # repeating it.
    mcp_account_reply_min_gap_seconds: int = 60
    mcp_account_reply_daily_cap: int = 50

    # An MCP read refreshes an account whose data is over an hour old ITSELF,
    # stated in its answer (trigger `mcp`, app/mcp/auto_refresh.py;
    # was a free `mcp_auto` refresh). The
    # switch turns that off without a deploy (reads then serve the archive with
    # the stale hint); the wait is how long a read waits for the run to land
    # before answering from the archive with `refreshing` (capped at
    # import_runs_ops.MAX_WAIT_S).
    mcp_auto_refresh_enabled: bool = True
    mcp_auto_refresh_wait_seconds: int = 25

    # Dynamic client registration (RFC 7591) is unauthenticated and writes a row
    # per call. nginx caps the request rate; these cap the number of CLIENTS a
    # single IP — and the whole deployment — can create in a day, which is the
    # thing that actually fills the table (app/middleware/mcp_register_throttle.py).
    mcp_dcr_ip_daily_cap: int = 20
    mcp_dcr_global_daily_cap: int = 500

    # Redis / Celery
    redis_url: str = "redis://redis:6379/0"
    celery_broker_url: str = "redis://redis:6379/0"
    celery_result_backend: str = "redis://redis:6379/1"

    # Publisher kill switch — set False to halt scheduled-post dispatch without
    # stopping the Celery beat. check_due_posts logs a throttled warning while
    # this is False.
    publisher_enabled: bool = True

    # Telegram bot
    postory_telegram_bot_token: Optional[str] = None
    # Header secret Telegram echoes back as X-Telegram-Bot-Api-Secret-Token.
    postory_telegram_webhook_secret: Optional[str] = None
    # Random path segment in the webhook URL — two-layer secret (path + header).
    postory_telegram_webhook_path: Optional[str] = None
    # Public HTTPS base URL the backend is reachable at (Telegram calls this).
    # Must be HTTPS on port 443/80/88/8443.
    api_public_base_url: Optional[str] = None

    # Whether a plan or a trial can be bought. Off hides the offer on every
    # surface; subscriptions already running go on. Unset in production it is on
    # (``_live_plan_prices``): SUBSCRIPTION_SALES_ENABLED=false there closes the sales.
    subscription_sales_enabled: bool = False

    # Which job this container is doing, and therefore which secrets it has to
    # be given (/ plan 1.4).
    #
    # The production secret validator below asks each container only for what
    # its role needs, so a worker can run on a smaller environment than the API
    # and never hold secrets it has no use for.
    #
    # "api" is the default and is byte-for-byte the old behaviour, so no existing
    # deployment changes by upgrading. Only a container that explicitly declares
    # a narrower role gets a narrower requirement. An unrecognised value — a typo
    # like "agentworker" — is NOT a role, so it keeps the full API contract: a
    # mistake costs a crash-loop, never a quiet downgrade.
    #
    # Roles today:
    #   api           (default) everything, as before
    #   agent-worker  the turn worker    — chat-agent runs
    service_role: str = "api"
    #: Chat turns one turn worker runs at once on its event loop.
    turn_concurrency: int = 16

    @property
    def _role(self) -> str:
        """``service_role`` normalised. Hand-written into an env file, so
        ``Agent-Worker``/``agent_worker``/``  agent-worker  `` are all the same intent."""
        return self.service_role.strip().lower().replace("_", "-")

    @property
    def is_agent_worker(self) -> bool:
        """The turn worker (``python -m app.turn_worker``) — every chat-agent run.

        The chat agent reads whatever URL a *free user* pastes (through Exa,
        else a guarded plain-HTTP fetch: ``link_tools/page_reader.py``; no
        browser).
        """
        return self._role == "agent-worker"

    @property
    def token_encryption_keys_previous(self) -> list[str]:
        """Retired Fernet keys, newest first, as a clean list."""
        raw = self.token_encryption_key_previous or ""
        return [part.strip() for part in raw.split(",") if part.strip()]

    @model_validator(mode="after")
    def _callback_addresses(self) -> "Settings":
        """Where each network sends the user back, for the ones the environment does not name."""
        origin = self.callback_origin()
        for name, path in _CALLBACKS.items():
            if not getattr(self, name):
                setattr(self, name, f"{origin}{path}")
        return self

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> "Settings":
        """Fail fast on startup if security-critical secrets are weak/missing.

        Only enforced in production (debug=False) so local onboarding without a
        key still works. Catches two silent footguns:
        - a guessable JWT signing key (would allow forging any user's token), and
        - a missing/invalid token_encryption_key, which makes encrypt_value()
          store OAuth access/refresh tokens in PLAINTEXT (see utils/crypto.py).
        """
        is_production = self.environment.strip().lower() in {"production", "prod"}

        # DEBUG and ENVIRONMENT are independent env vars, but production hardening
        # (and the edition's own secret checks, check_edition_at_boot) is gated on
        # `not debug`. If a production deploy boots with DEBUG=true (e.g. copied
        # from .env.example), it would silently expose /docs, localhost CORS, a
        # disabled TrustedHost, verbose error bodies, AND skip the edition's secret
        # checks. Couple them: refuse to boot a debug build in production.
        if is_production and self.debug:
            raise ValueError(
                "DEBUG must be false when ENVIRONMENT=production — refusing to boot "
                "a debug build in production (it would skip the security checks "
                "and expose debug surfaces)."
            )

        # ENVIRONMENT=e2e mounts the /api/_e2e/* seeding routes, which create
        # users and mint tokens. Couple it to DEBUG the same way production is
        # coupled above, in the opposite direction: an e2e config must be
        # unmistakably a debug config, so it can never be mistaken for — or
        # promoted into — a hardened deployment.
        if self.environment.strip().lower() == "e2e" and not self.debug:
            raise ValueError(
                "DEBUG must be true when ENVIRONMENT=e2e — the e2e environment "
                "mounts the /api/_e2e/* seeding routes and is never a hardened "
                "deployment."
            )

        self.check_edition_at_boot(is_production)

        if self.debug:
            # Never the published default, debug too: anyone who can reach the server could forge a session, and
            # nothing here knows who can (FRONTEND_URL may say localhost while the port answers on every
            # interface). ./setup.sh writes a random one.
            if self.jwt_secret_key in (_DEFAULT_JWT_SECRET, ""):
                raise ValueError(
                    "JWT_SECRET_KEY is unset or still the published default: set a strong random value "
                    "(openssl rand -hex 32)."
                )
            return self

        errors: list[str] = []

        # The chat-agent worker. A narrower contract: it
        # fetches URLs a free user pasted, so it must not hold the
        # secrets it has no use for. It runs only chat turns (the turn worker)
        # plan a turn, call an LLM, read the user's own
        # rows, write Post/session rows. It does NOT mint a JWT, does NOT touch
        # payments, and does NOT publish: post_core_manage writes rows, and the
        # actual platform call is `app.tasks.publisher.*` on the default queue,
        # which is where TOKEN_ENCRYPTION_KEY stays.
        #
        # THE SHARP EDGE (no key) is closed in utils/crypto.py:
        # in this role an encrypted column reads back opaque (the
        # ciphertext, no ERROR) and encrypt_value of plaintext RAISES rather
        # than store plaintext. A Studio draft save loads the connection row,
        # so reads happen here and are harmless. If an agent tool ever needs a
        # real token, add TOKEN_ENCRYPTION_KEY to the requirement below and to
        # .env.agent-worker in the same commit.
        if self.is_agent_worker:
            errors += self.edition_worker_errors()
            # R2: fail closed on what it silently
            # depends on. The agent does not upload, but it does DELETE — when it
            # archives a shadow post or rewrites a thread's parts, agent_runner
            # calls delete_post_media / delete_objects. Without credentials those
            # deletes fail and every such edit orphans blobs in the bucket
            # forever, which is a bill nobody notices.
            if not self.r2_configured:
                errors.append(
                    "R2 credentials are incomplete — the chat-agent worker cannot "
                    "reclaim media when it archives or rewrites a post, so every "
                    "such edit would orphan objects in the bucket."
                )
            # Deliberately NOT required: EXA_AI_API_KEY and X_BEARER_KEY each
            # disable one link/search source and degrade visibly. Only the model keys and R2
            # are the difference between "a feature is unavailable" and "the
            # worker is quietly broken", and only those earn a crash-loop.
            if errors:
                raise ValueError(
                    "Invalid production configuration for SERVICE_ROLE="
                    f"{self.service_role}:\n  - " + "\n  - ".join(errors)
                )
            return self

        if self.jwt_secret_key == _DEFAULT_JWT_SECRET or not self.jwt_secret_key:
            errors.append(
                "JWT_SECRET_KEY is unset or still the insecure default — set a "
                "strong random value in production."
            )

        if not self.token_encryption_key:
            errors.append(
                "TOKEN_ENCRYPTION_KEY is not set — OAuth tokens would be stored "
                "in plaintext. Generate one with: python -c \"from "
                "cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
            )
        else:
            # Verify the key actually constructs a Fernet cipher (matches
            # utils/crypto.py:_get_fernet), so a malformed key fails loudly here
            # rather than silently disabling encryption at runtime.
            from cryptography.fernet import Fernet

            key = self.token_encryption_key
            try:
                Fernet(key.encode() if isinstance(key, str) else key)
            except Exception:
                errors.append(
                    "TOKEN_ENCRYPTION_KEY is set but is not a valid Fernet key "
                    "(must be a url-safe base64-encoded 32-byte key)."
                )

            # A malformed retired key is worse than a malformed current one: it
            # boots fine and only shows up as connections that stopped working,
            # because the value it was supposed to decrypt falls through to the
            # "legacy plaintext" path. Fail on boot instead.
            for retired in self.token_encryption_keys_previous:
                try:
                    Fernet(retired.encode())
                except Exception:
                    errors.append(
                        "TOKEN_ENCRYPTION_KEY_PREVIOUS contains a value that is "
                        "not a valid Fernet key — every token encrypted under it "
                        "would silently fail to decrypt."
                    )
                    break

        errors += self.edition_errors(is_production)
        if errors:
            raise ValueError(
                "Insecure production configuration:\n  - " + "\n  - ".join(errors)
            )

        return self


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


settings = get_settings()
