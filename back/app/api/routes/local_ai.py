"""The app's sign-in to and logout from the local subscriptions (development only: 404 where the mode is not available).

Browser-only by design, with no chat, MCP or API v1 half: it hands the person a provider's sign-in page and takes the
code that page gives them. Thin: the bridge runs the CLI's own login (``local_ai/bridge/login.py``), reached through
``services/llm/local_ai``, which refuses a subscription this user has not enabled. Ollama's server (its address, key
and the models the menus offer) is set here too, by the installation's owner alone: an install step like a sign-in,
with no chat, MCP or API half; what runs on it is reached on every surface like any model."""

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_current_active_user, get_db
from app.models.user import User
from app.schemas.local_ai import (
    LocalSignIn, LocalSignInCode, LocalSubscriptionAccount, LocalSubscriptionAccounts, OllamaModel, OllamaModels,
    OllamaServerCheck, OllamaSettings, OllamaSettingsUpdate,
)
from app.services.coded_http_error import CodedHTTPException
from app.services.llm import local_ai
from app.services.llm.local_ai_access import allowed_providers, available, may_opt_in, ollama_config


def _development_only(_: Annotated[User, Depends(get_current_active_user)]) -> None:
    if not available():
        raise HTTPException(status_code=404, detail="Not found")


router = APIRouter(prefix="/local-ai", tags=["Local AI"], dependencies=[Depends(_development_only)])


def _step(provider: str, step: str, code: Optional[str] = None) -> LocalSignIn:
    if provider not in local_ai.PROVIDERS or local_ai.PROVIDERS_SPEC[provider].transport != local_ai.BRIDGE:
        raise HTTPException(status_code=404, detail="Not found")
    try:
        view = local_ai.sign_in(provider, step, code)
    except local_ai.SubscriptionError as exc:
        if exc.code == local_ai.UNAVAILABLE:
            return LocalSignIn(state="failed", reason="unavailable")
        raise CodedHTTPException(409, "This sign-in is no longer waiting. Start it again.",
                                 code="local_sign_in_not_waiting") from exc
    if view.get("state") == "done" or step == "logout":
        local_ai.forget_status()
    return LocalSignIn.model_validate(view)


@router.get("/subscriptions", response_model=LocalSubscriptionAccounts)
def get_subscriptions() -> LocalSubscriptionAccounts:
    """Each enabled subscription's state and account, as its CLI reads it now."""
    rows = local_ai.accounts()
    accounts = []
    for key in allowed_providers():
        row = rows.get(key)
        if row is None:
            continue
        account = row.get("account") or {}
        accounts.append(LocalSubscriptionAccount(
            key=key, name=local_ai.NAMES[key], state=row["state"], resets_at=row.get("resets_at"),
            email=account.get("email"), plan=account.get("plan")))
    return LocalSubscriptionAccounts(accounts=accounts)


@router.post("/subscriptions/{provider}/login", response_model=LocalSignIn)
def start_login(provider: str) -> LocalSignIn:
    """Start signing in, replacing a sign-in already under way."""
    return _step(provider, "start")


@router.get("/subscriptions/{provider}/login", response_model=LocalSignIn)
def get_login(provider: str) -> LocalSignIn:
    return _step(provider, "view")


@router.delete("/subscriptions/{provider}/login", response_model=LocalSignIn)
def cancel_login(provider: str) -> LocalSignIn:
    """Stop the sign-in; the login there was before it stays."""
    return _step(provider, "cancel")


@router.post("/subscriptions/{provider}/logout", response_model=LocalSignIn)
def log_out(provider: str) -> LocalSignIn:
    """Sign this install out of the subscription: ``idle`` once it reads logged out, else ``failed``."""
    return _step(provider, "logout")


@router.post("/subscriptions/{provider}/login/code", response_model=LocalSignIn)
def send_login_code(provider: str, body: LocalSignInCode) -> LocalSignIn:
    """The code the provider's page gave (Claude, Gemini), typed into the waiting CLI."""
    return _step(provider, "code", body.code)


# --------------------------------------------------------------------------- #
# Ollama: the owner's own server. Its address is theirs to set, like the rest of this installation's
# settings: nobody else here may set, read or test one (``may_opt_in``), and no cloud production stack has it.
# --------------------------------------------------------------------------- #
def _ollama_owner(user: Annotated[User, Depends(get_current_active_user)]):
    try:
        module = local_ai.ollama_module()
    except local_ai.SubscriptionError:
        raise HTTPException(status_code=404, detail="Not found")
    if not may_opt_in(user):
        raise CodedHTTPException(403, "Only the owner of this installation can set its Ollama server.",
                                 code="local_ai_owner_only")
    return module


def _ollama_refusal(exc: local_ai.SubscriptionError) -> CodedHTTPException:
    """The server's refusal as the form shows it (its line, by its code)."""
    code = "ollama_key_refused" if exc.code == local_ai.LOGGED_OUT else "ollama_unavailable"
    return CodedHTTPException(409, exc.user_message, code=code)


def _base_url(module, raw: Optional[str]) -> str:
    try:
        return module.clean_base_url(raw)
    except ValueError as exc:
        raise CodedHTTPException(422, str(exc), code="ollama_bad_address") from exc


def _settings(module, stored: Optional[dict]) -> OllamaSettings:
    default = module.default_base_url()
    has_key = module.api_key((stored or {}).get("base_url") or default) is not None
    if stored is None:
        return OllamaSettings(base_url=default, has_key=has_key, models=[], state=None, default_base_url=default)
    now = module.status(stored)
    missing = [m for m in stored["models"] if now["state"] == "ready" and m not in now["models"]]
    return OllamaSettings(base_url=stored["base_url"], has_key=has_key, models=stored["models"], missing=missing,
                          state=now["state"], default_base_url=default)


@router.get("/ollama", response_model=OllamaSettings)
def get_ollama(user: Annotated[User, Depends(get_current_active_user)], module=Depends(_ollama_owner)) -> OllamaSettings:
    """The owner's Ollama server as saved, and whether it answers now."""
    return _settings(module, ollama_config(user.agent_preferences))


@router.post("/ollama/models", response_model=OllamaModels)
def check_ollama(body: OllamaServerCheck, user: Annotated[User, Depends(get_current_active_user)],
                 module=Depends(_ollama_owner)) -> OllamaModels:
    """The models a server has, read before it is saved (the saved address where the body names none)."""
    stored = ollama_config(user.agent_preferences) or {}
    base_url = _base_url(module, body.base_url or stored.get("base_url"))
    try:
        models = module.list_models(base_url)
    except local_ai.SubscriptionError as exc:
        raise _ollama_refusal(exc) from exc
    return OllamaModels(models=[OllamaModel(**m, fits=module.slug_fits(m["name"])) for m in models])


@router.put("/ollama", response_model=OllamaSettings)
def save_ollama(body: OllamaSettingsUpdate, user: Annotated[User, Depends(get_current_active_user)],
                db: Annotated[Session, Depends(get_db)], module=Depends(_ollama_owner)) -> OllamaSettings:
    """Save the server and the models the menus offer. Each model must be on it and able to call tools (the
    Postory Agent runs on tools), and its name short enough to be a model id everywhere."""
    from app.services.creator_settings import update_agent_preferences

    base_url = _base_url(module, body.base_url)
    models = list(dict.fromkeys(m.strip() for m in body.models if m.strip()))
    if models:
        try:
            found = {m["name"]: m for m in module.list_models(base_url)}
        except local_ai.SubscriptionError as exc:
            raise _ollama_refusal(exc) from exc
        for name in models:
            if name not in found:
                raise CodedHTTPException(422, f"{name} isn't on this Ollama server.", code="ollama_model_missing",
                                         fields={"model": name})
            if found[name]["tools"] is False:
                raise CodedHTTPException(422, f"{name} can't call tools, so it can't run the Postory Agent.",
                                         code="ollama_model_no_tools", fields={"model": name})
            if not module.slug_fits(name):
                raise CodedHTTPException(422, f"{name} has too long a name. Copy it under a shorter one "
                                         "(ollama cp) and turn that on.", code="ollama_model_name_too_long",
                                         fields={"model": name})
    saved = {"base_url": base_url, "models": models}
    update_agent_preferences(db, user, {"ollama": saved})
    module.forget_status()
    return _settings(module, ollama_config({"ollama": saved}))
