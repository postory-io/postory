"""The app's view of the local subscriptions a development install runs on, and of signing one in."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class LocalSubscriptionAccount(BaseModel):
    """One enabled subscription now, as its CLI reads it."""

    key: str
    name: str
    state: Literal["ready", "logged_out", "limited", "unavailable"]
    #: When a spent limit resets (ISO 8601 UTC), while ``limited`` and known.
    resets_at: Optional[str] = None
    #: The signed-in account, where the CLI says it (Claude, Codex).
    email: Optional[str] = None
    #: Its plan's name, where the CLI says one for people (Claude).
    plan: Optional[str] = None


class LocalSubscriptionAccounts(BaseModel):
    accounts: list[LocalSubscriptionAccount]


class LocalSignIn(BaseModel):
    """Where one subscription's sign-in stands."""

    state: Literal["idle", "starting", "waiting", "checking", "done", "failed"]
    #: The provider's sign-in page, once the CLI printed it.
    url: Optional[str] = None
    #: The one-time code the person enters on that page (Codex, Grok).
    code: Optional[str] = None
    #: The page gives a code to paste back, and none was sent yet (Claude, Gemini).
    needs_code: bool = False
    #: Why it failed.
    reason: Optional[Literal["failed", "expired", "code_rejected", "unavailable"]] = None


class LocalSignInCode(BaseModel):
    code: str = Field(min_length=4, max_length=2048)


class OllamaModel(BaseModel):
    """One model an Ollama server has."""

    name: str
    #: Bytes on disk, where the server says.
    size: Optional[int] = None
    family: Optional[str] = None
    #: Its size in parameters as the server writes it ("14.8B").
    parameters: Optional[str] = None
    capabilities: list[str] = Field(default_factory=list)
    #: Whether it can call tools (the Postory Agent needs them); None where the server does not say.
    tools: Optional[bool] = None
    #: Whether it reads pictures.
    vision: bool = False
    context_length: Optional[int] = None
    #: Its name is short enough to be a model id everywhere (``ollama.MAX_SLUG``).
    fits: bool = True


class OllamaModels(BaseModel):
    models: list[OllamaModel]


class OllamaServerCheck(BaseModel):
    """A server to read the models of before it is saved; the saved address where none is given."""

    base_url: Optional[str] = Field(default=None, max_length=2048)


class OllamaSettingsUpdate(BaseModel):
    base_url: str = Field(max_length=2048)
    #: The models to offer in the model menus; each must be on the server and able to call tools.
    models: list[str] = Field(default_factory=list, max_length=50)


class OllamaSettings(BaseModel):
    """The owner's Ollama server, as saved."""

    base_url: str
    #: The installation's environment holds a key for this address (``OLLAMA_API_KEY`` with ``OLLAMA_URL`` naming
    #: it); the database never does.
    has_key: bool
    models: list[str]
    #: Turned-on models the server no longer has (each is off in the menus until it is back).
    missing: list[str] = Field(default_factory=list)
    #: The server now: ``ready``, ``logged_out`` (its key refused) or ``unavailable``; None while none is saved.
    state: Optional[Literal["ready", "logged_out", "unavailable"]] = None
    #: The address an Ollama on the same computer as Postory's containers has.
    default_base_url: str
