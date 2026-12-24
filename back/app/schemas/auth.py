"""Authentication schemas for request/response validation."""

import re
import uuid
from datetime import datetime
from typing import Literal, Optional

from pydantic import AliasChoices, Base64Bytes, BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.config import settings
from app.locales import InterfaceLocale
from app.schemas.creator_settings import AiModels, LocalSubscriptions


# bcrypt hashes at most the first 72 BYTES of a password and ignores the rest.
# Until this existed a 200-character passphrase authenticated on
# its first 72 bytes, and two distinct passwords sharing that prefix were
# interchangeable — silently voiding the extra entropy of exactly the users who
# tried hardest.
#
# Bytes, not characters, and therefore a validator rather than
# `Field(max_length=72)`: UTF-8 makes the two disagree. Thirty emoji are 30
# characters and 120 bytes; a character cap would wave that through and let
# bcrypt cut it in half.
#
# Applied ONLY to the four "new password" fields — registration, reset, change
# and first-time set — never to `LoginRequest.password` or `current_password`.
# That asymmetry is the whole point. Accounts created before this check may have
# a stored hash that only ever covered the first 72 bytes of a longer password;
# their clients still send the full string, so rejecting it at login would lock
# out precisely the users the finding is about. Verification keeps the existing
# truncation in `utils/security.py` (`_prepare`), so those credentials go on
# working and only newly-chosen passwords are bounded. Each of them re-chooses
# into the new rule the next time they change or reset.
PASSWORD_MAX_BYTES = 72


def validate_password_strength(password: str) -> str:
    """Validate that a password meets strength requirements."""
    errors = []
    if len(password) < 8:
        errors.append("Password must be at least 8 characters long")
    if len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        errors.append(
            f"Password must be at most {PASSWORD_MAX_BYTES} bytes long — "
            "accented letters and emoji count as more than one"
        )
    if not re.search(r"[A-Z]", password):
        errors.append("Password must contain at least one uppercase letter")
    if not re.search(r"[a-z]", password):
        errors.append("Password must contain at least one lowercase letter")
    if not re.search(r"\d", password):
        errors.append("Password must contain at least one digit")
    if not re.search(r"[^a-zA-Z0-9]", password):
        errors.append("Password must contain at least one special character")
    if errors:
        raise ValueError("; ".join(errors))
    return password


BLOCKED_EMAIL_DOMAINS = settings.OWN_EMAIL_DOMAINS


def normalize_auth_next_path(value: Optional[str]) -> Optional[str]:
    """Return a safe same-origin auth destination, or ``None``.

    OAuth state is server-issued but its payload starts as public query input, so
    callback consumers must not trust it merely because it survived the provider
    round trip. Keep this rule shared by email and X auth so their redirect
    boundaries cannot drift apart.
    """
    if value is None:
        return None
    value = value.strip()
    if re.search(r"[\x00-\x1f\x7f]", value):
        return None
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    path = re.split(r"[?#]", value, maxsplit=1)[0]
    if ":" in path:
        return None
    return value


def normalize_promo_code_value(value: Optional[str]) -> Optional[str]:
    """Trim/uppercase a signup promo code; empty becomes ``None``.

    Mirrors ``promo_codes.normalize`` without importing the service into the
    schema layer.
    """
    if value is None:
        return None
    normalized = value.strip().upper()
    return normalized or None


class UserCreate(BaseModel):
    """Schema for user registration request."""

    email: EmailStr
    # Bounded to the users.name column width. Without it an over-long name
    # reaches the INSERT, Postgres raises 22001 and this public unauthenticated
    # route answers 500 instead of 422 — same bound as UpdateProfileRequest.name
    # on the other write path.
    name: Optional[str] = Field(default=None, max_length=255)
    password: str = Field(min_length=8)
    # Optional conversion attribution. Kept deliberately small and free-form so
    # new first-party funnel surfaces do not require a schema release.
    source: Optional[str] = Field(default=None, max_length=64)
    # Same-origin destination embedded in the verification email. This survives
    # the new-tab/new-device email flow where browser storage cannot.
    next: Optional[str] = Field(default=None, max_length=512)
    # A/B visitor cookie, sent explicitly rather than read from request.cookies:
    # in local dev the frontend is a different origin from the API, so the
    # cookie never reaches this handler on its own.
    visitor_id: Optional[str] = Field(default=None, max_length=64)
    # Promo code captured from ?promote= on /register. Persisted server-side so
    # it survives the new-tab/new-device email-verification hop where browser
    # storage cannot (same reasoning as ``next``). Deliberately NOT checked
    # against the promo tables here: this is an unauthenticated route, and an
    # existence check would be a code-enumeration oracle — besides, a bad code
    # must never cost a signup. Validation happens later on /api/promo/validate.
    promo_code: Optional[str] = Field(default=None, max_length=64)
    # The setup code that makes the first account of an own server its owner's (services/owner.py).
    owner_code: Optional[str] = Field(default=None, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email_domain(cls, v: str) -> str:
        domain = v.lower().split("@")[-1]
        if domain in BLOCKED_EMAIL_DOMAINS:
            raise ValueError("Registration with this email domain is not allowed")
        return v

    @field_validator("password")
    @classmethod
    def validate_password_strength_field(cls, v: str) -> str:
        return validate_password_strength(v)

    @field_validator("next")
    @classmethod
    def validate_next_path(cls, v: Optional[str]) -> Optional[str]:
        """Same-origin relative path only; anything else is dropped, not rejected.

        A funnel destination is a nice-to-have — failing the whole registration
        over one would cost a signup. Mirrors ``safeNextPath`` on the frontend.
        """
        return normalize_auth_next_path(v)

    @field_validator("promo_code")
    @classmethod
    def normalize_promo_code(cls, v: Optional[str]) -> Optional[str]:
        return normalize_promo_code_value(v)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: Optional[str]) -> Optional[str]:
        """Trimmed; a name of only spaces is no name, so the route derives one
        from the email as for a missing name — never a blank to store."""
        return (v.strip() or None) if v is not None else None


class LocalAiProvider(BaseModel):
    """One local subscription provider a development install can enable (``local_ai_contracts.PROVIDERS``)."""

    key: str
    name: str
    #: What turning it on gives, said in Settings.
    description: str
    #: What it does for Postory: ``chat``, ``search``, ``image``, ``video``.
    capabilities: list[str]
    #: How it is reached: ``bridge`` (a subscription signed in through its CLI) or ``ollama`` (an Ollama server
    #: at an address the owner sets, ``/api/local-ai/ollama``).
    transport: str = "bridge"


class UserResponse(BaseModel):
    """Schema for user response (excludes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    local_ai_available: bool = False
    local_subscriptions: LocalSubscriptions = Field(default_factory=LocalSubscriptions)
    #: The AI models they chose, for the app's pickers (``services/model_choice``).
    ai_models: AiModels = Field(default_factory=AiModels)
    #: The providers General settings offers, in order; empty unless ``local_ai_available``.
    local_ai_providers: list[LocalAiProvider] = Field(default_factory=list)
    id: uuid.UUID
    email: str
    name: Optional[str] = None
    avatar_url: Optional[str] = None
    #: The photo is one they uploaded (Settings → General), not Google's or X's: only that one can be removed.
    avatar_uploaded: bool = False
    #: The interface language they chose; None: their browser's.
    locale: Optional[str] = None
    #: The account may be used: its address is confirmed, or the account needs no confirmation here.
    is_email_verified: bool = Field(validation_alias=AliasChoices("is_admitted", "is_email_verified"))
    #: An unverified X sign-up whose typed address may still be corrected.
    can_change_email: bool = False
    #: Unverified, and mail to the address hard-bounced: it does not exist.
    email_bounced: bool = False
    #: Works with its address unconfirmed, and this server can mail a link to confirm it (``POST /auth/confirm-email``).
    email_confirmable: bool = False
    is_admin: bool = False
    #: Sees the networks and permissions still in a platform's app review, as an admin does.
    is_app_reviewer: bool = False
    has_password: bool = False
    has_connectors: bool = False
    status: str = "active"
    status_reason: Optional[str] = None
    plan: str = "free"
    plan_source: str = "system"
    # True while billing is paused because the account is blocked. Drives the
    # "subscription paused, resumes on reinstatement" note on the banned screen.
    subscription_paused: bool = False
    # Mirror of the payment provider's subscription status, carried here only so the app shell can decide
    # whether to render the "payment failed" banner without an extra request on
    # every page load. The banner's *detail* (pay link, deadline, decline advice)
    # costs a live payment-provider call and lives behind GET /billing/payment-issue, which
    # is only called when this says past_due.
    subscription_status: Optional[str] = None
    past_due_since: Optional[datetime] = None
    plan_started_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    onboarding_checklist: Optional[dict] = None
    onboarding_completed_at: Optional[datetime] = None

    # ── Access / trial state ──────────────────────────────────────────────
    # Derived from billing state, never stored (see app/services/access.py).
    # Carried on /api/auth/me so the FE AuthContext can gate read-only mode
    # without a second request on every page load. Also on SubscriptionResponse
    # and UsageResponse.
    #: "active" | "trialing" | "lapsed". Always "active" while the free tier is
    #: on — see services/access.py.
    access_state: str = "active"
    #: A new account whose app opens with its first trial or plan
    #: (``signup_welcome.awaits_first_plan``): until then it has /welcome alone.
    awaits_first_plan: bool = False

    @model_validator(mode="wrap")
    @classmethod
    def compute_has_password(cls, data, handler):
        result = handler(data)
        if hasattr(data, "password_hash"):
            result.has_password = data.password_hash is not None
        # Access state is a function of several billing columns, so it can only be
        # computed once the whole User row is in hand — not by field aliasing.
        #
        # Gated on the ORM row itself, because this model is also re-validated
        # from an already-built UserResponse — FastAPI does exactly that when it
        # serialises a handler that returns one — and from plain dicts. Neither
        # shape carries the billing columns. Duck-typing the guard on a single
        # column is not enough: ``subscription_status`` is a field here too, so
        # it waved the re-validation through and then died reaching for
        # ``plan_expires_at``, 500ing GET /api/auth/me for exactly the accounts
        # whose plan_source is "manual" (every other account returns from
        # access_state before that line). On a re-validation the already-computed
        # value simply carries over from the field.
        from app.models.user import User as UserModel

        if isinstance(data, UserModel):
            from app.services.access import access_state
            from app.services.signup_welcome import awaits_first_plan
            from app.services.user_avatar import own_avatar_key

            result.avatar_uploaded = own_avatar_key(data) is not None
            result.access_state = access_state(data).value
            result.awaits_first_plan = awaits_first_plan(data)
            from app.services.llm.local_ai_access import open_to, preferences
            from app.services.llm.local_ai_contracts import PROVIDERS
            result.local_ai_available = open_to(data)
            result.local_subscriptions = LocalSubscriptions(**preferences(data.agent_preferences))
            from app.services import model_choice
            result.ai_models = AiModels(**model_choice.stored(data.agent_preferences))
            from app.services.llm.local_ai_access import provider_available
            result.local_ai_providers = [
                LocalAiProvider(key=key, name=spec.name, description=spec.description,
                                capabilities=list(spec.capabilities), transport=spec.transport)
                for key, spec in PROVIDERS.items() if provider_available(key)
            ] if result.local_ai_available else []
        return result


class LoginRequest(BaseModel):
    """Schema for login request."""

    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    """Schema for authentication token response."""

    access_token: str
    token_type: str = "bearer"
    is_new_user: bool = False
    requires_welcome: bool = False
    #: The opened verification link left the account with no way to sign in again (``verify_email``
    #: dropped the password): the page asks for a new one.
    needs_password: bool = False


class BrowserHandoffCreateRequest(BaseModel):
    """Allowlisted destination for a system-browser session handoff."""

    surface: Literal["welcome", "accounts"]
    platform: Literal["x", "threads", "bluesky", "linkedin", "instagram", "facebook", "youtube", "pinterest", "tiktok"]


class BrowserHandoffCreateResponse(BaseModel):
    handoff_token: str
    expires_in: int
    destination: str


class BrowserHandoffExchangeRequest(BaseModel):
    ticket: str = Field(min_length=32, max_length=128)
    #: The user confirmed signing this browser in as the link's account (asked whenever
    #: the browser is not already signed in as it).
    confirm_switch: bool = False


class BrowserHandoffExchangeResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    destination: str


class WelcomeSkipRequest(BaseModel):
    """Where an unsubscribed user deliberately left the signup wizard."""

    stage: Literal["connect", "processing", "writing_voice", "plan"]


class XAuthUrlResponse(BaseModel):
    """Authorization URL for "Continue with X"."""

    auth_url: str
    state: str


class XLoginCallbackRequest(BaseModel):
    """The OAuth 2.0 callback parameters X redirects back with."""

    code: str
    state: str


class XCompleteSignupRequest(BaseModel):
    """Finish a signup X could not hand us an email address for."""

    ticket: str
    email: EmailStr

    @field_validator("email")
    @classmethod
    def validate_email_domain(cls, v: str) -> str:
        if v.lower().split("@")[-1] in BLOCKED_EMAIL_DOMAINS:
            raise ValueError("Registration with this email domain is not allowed")
        return v


class ChangeUnverifiedEmailRequest(BaseModel):
    """The corrected address of an X sign-up that has not verified one."""

    email: EmailStr


class XLoginResponse(BaseModel):
    """Outcome of an X sign-in.

    ``status="authenticated"`` carries the session token. ``status="email_required"``
    means X had no address to give: no account exists yet, and the caller must
    post ``ticket`` back with one to ``/auth/x/complete-signup``.
    """

    status: Literal["authenticated", "email_required"]
    access_token: Optional[str] = None
    token_type: str = "bearer"
    is_new_user: bool = False
    requires_welcome: bool = False
    # A typed address is not vouched for by X. The session may read `/auth/me`,
    # but active-user APIs stay closed until the verification link is clicked.
    requires_email_verification: bool = False
    # Where the funnel wanted the user to land (?next= on /login).
    next: Optional[str] = None
    # email_required only — opaque handle on the held signup, plus enough of the
    # X profile to show the user whose account they are finishing.
    ticket: Optional[str] = None
    x_username: Optional[str] = None
    x_display_name: Optional[str] = None
    x_avatar_url: Optional[str] = None


class GoogleAuthRequest(BaseModel):
    """Schema for Google OAuth authentication request."""

    token: str
    # See UserCreate.visitor_id — Google signups are a signup funnel too.
    visitor_id: Optional[str] = Field(default=None, max_length=64)
    # Preserve feature-funnel continuation across the OAuth popup and welcome.
    next: Optional[str] = Field(default=None, max_length=512)
    # See UserCreate.promo_code — Google signups ride the same promo funnel.
    promo_code: Optional[str] = Field(default=None, max_length=64)
    # See UserCreate.source — the page's ?ref, written on a new account only. Clipped, never
    # refused: attribution must not fail a returning user's sign-in.
    source: Optional[str] = None

    @field_validator("source")
    @classmethod
    def clip_source(cls, v: Optional[str]) -> Optional[str]:
        return (v or "").strip()[:64] or None

    @field_validator("next")
    @classmethod
    def validate_next_path(cls, v: Optional[str]) -> Optional[str]:
        return normalize_auth_next_path(v)

    @field_validator("promo_code")
    @classmethod
    def normalize_promo_code(cls, v: Optional[str]) -> Optional[str]:
        return normalize_promo_code_value(v)


class ForgotPasswordRequest(BaseModel):
    """Schema for forgot password request."""

    email: EmailStr


class ResetPasswordRequest(BaseModel):
    """Schema for password reset request."""

    token: str
    password: str = Field(min_length=8)
    password_confirm: str = Field(min_length=8)

    @field_validator("password")
    @classmethod
    def validate_password_strength_field(cls, v: str) -> str:
        return validate_password_strength(v)

    @model_validator(mode="after")
    def passwords_match(self) -> "ResetPasswordRequest":
        """Validate that password and password_confirm match."""
        if self.password != self.password_confirm:
            raise ValueError("Passwords do not match")
        return self


class RegistrationStatusResponse(BaseModel):
    """Schema for registration status response."""

    registration_enabled: bool
    #: Nobody owns this installation yet: the first account needs the setup code of its server.
    owner_code_required: bool = False


class UpdateProfileRequest(BaseModel):
    """Schema for updating user profile: a field left out stays as it was."""

    name: Optional[str] = Field(None, max_length=255)
    locale: Optional[InterfaceLocale] = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: Optional[str]) -> Optional[str]:
        """Trimmed, and refused when nothing is left: a name of only spaces
        saved as the account's name and drew an empty avatar."""
        if v is None:
            return None
        if not v.strip():
            raise ValueError("Name cannot be empty")
        return v.strip()


class AvatarUploadRequest(BaseModel):
    """Schema for the user's photo: the image file's bytes in base64. The page sends it already small;
    the limit counts base64 characters (about 1.1 MB of file), under nginx's 2 MB."""

    model_config = ConfigDict(hide_input_in_errors=True)

    image: Base64Bytes = Field(max_length=1_500_000)


class ChangePasswordRequest(BaseModel):
    """Schema for changing password (user has existing password)."""

    current_password: str
    new_password: str = Field(min_length=8)
    new_password_confirm: str = Field(min_length=8)

    @field_validator("new_password")
    @classmethod
    def validate_password_strength_field(cls, v: str) -> str:
        return validate_password_strength(v)

    @model_validator(mode="after")
    def passwords_match(self) -> "ChangePasswordRequest":
        if self.new_password != self.new_password_confirm:
            raise ValueError("Passwords do not match")
        return self


class SetPasswordRequest(BaseModel):
    """Schema for setting password (social-only user with no password)."""

    new_password: str = Field(min_length=8)
    new_password_confirm: str = Field(min_length=8)

    @field_validator("new_password")
    @classmethod
    def validate_password_strength_field(cls, v: str) -> str:
        return validate_password_strength(v)

    @model_validator(mode="after")
    def passwords_match(self) -> "SetPasswordRequest":
        if self.new_password != self.new_password_confirm:
            raise ValueError("Passwords do not match")
        return self


class MessageResponse(BaseModel):
    """Schema for simple message responses."""

    message: str


class ChangePasswordResponse(MessageResponse):
    """Response to a successful password change.

    Carries a replacement token because changing a password revokes every token
    issued under the old one — the caller's included. The client must store this
    or its very next request 401s.
    """

    access_token: str
    token_type: str = "bearer"
