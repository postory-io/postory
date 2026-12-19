"""Narrow optional execution seam. No live subscription state belongs to the product package."""
from contextlib import contextmanager, nullcontext
import importlib

from app.services.llm import local_ai_loader
from app.services.llm.local_ai_access import allowed_providers, current_ollama
from app.services.llm.local_ai_contracts import BRIDGE, OLLAMA, PROVIDERS as PROVIDERS_SPEC
from app.services.llm.local_ai_contracts import (
    API, AiSource, IMAGE_FAILURES, PROVIDER_OF, ROUTE_PREFIX, ROW_PROVIDER, SLUGS, SOURCES,
    SUBSCRIPTION_IMAGE_MODELS, SUBSCRIPTION_VIDEO_MODELS, VIDEO_FAILURES, engine_of, provider_of_image,
    provider_of_video, server_model_of, source_of,
)
from app.services.llm.local_ai_errors import (
    LIMITED, LOGGED_OUT, LOST, NAMES, PROVIDERS, READY, START_COMMAND, UNAVAILABLE, SubscriptionError, error_line,
)


class SourceValidationError(ValueError):
    code = "local_subscription_disabled"


def provider():
    return local_ai_loader.adapter()


def enabled():
    return provider() is not None


def require_provider(engine):
    validate_source(f"{engine}_subscription")
    if provider() is None:
        raise SubscriptionError(engine, UNAVAILABLE)


def _module(name):
    return importlib.import_module(f"local_ai.{name}")


def _call(module, operation, default, *args, **kwargs):
    return getattr(_module(module), operation)(*args, **kwargs) if provider() is not None else default


def off_line(engine):
    """The refusal of a subscription this user has not enabled, naming it."""
    return f"Enable your {NAMES.get(engine, engine)} subscription in Settings > General before using it."


def validate_source(ai_source: AiSource = API):
    if ai_source not in SOURCES:
        raise SourceValidationError("Unknown AI source.")
    engine = SOURCES[ai_source]
    if engine != API and engine not in allowed_providers():
        raise SourceValidationError(off_line(engine))
    return engine


def validate_model(slug):
    """The provider of a subscription model id (chat slug, picture or video model), None for any other; a provider
    this user has not enabled refuses with the typed error."""
    engine = PROVIDER_OF.get(slug or "")
    if engine and engine not in allowed_providers():
        raise SourceValidationError(off_line(engine))
    model = server_model_of(slug)
    if engine and model is None and PROVIDERS_SPEC[engine].transport != BRIDGE:
        # A server provider's bare id names no model: it would fall to the default, a paid API model.
        raise SourceValidationError("Pick one of your Ollama models.")
    if model is not None and model not in ((current_ollama() or {}).get("models") or ()):
        # A server's model the owner no longer offers (a stale choice, a queued turn): refused, never the default.
        raise SourceValidationError(f"{model} isn't turned on for Ollama. Turn it on under Settings → General, "
                                    "or pick another model.")
    return engine


@contextmanager
def source(ai_source: AiSource = API):
    engine = validate_source(ai_source)
    if engine != API:
        require_provider(engine)
    with _module("runtime").source(engine) if provider() is not None else nullcontext():
        yield


def turn():
    return _module("runtime").turn() if provider() is not None else nullcontext()


def rebind(state):
    from app.agents.slug_compat import base_model_slug
    if state is not None:
        validate_model(base_model_slug(state))
    return _call("runtime", "rebind", None, state)


def rebind_action(state):
    from app.agents.action_settings import action_model_slug
    from app.agents.generation_turn import field_of
    slug = (field_of(state, "model") or action_model_slug(state)) if action_model_slug(state) else None
    validate_model(slug)
    return _call("runtime", "rebind_action", None, slug)


async def engine_for_call(pinned=None):
    if pinned not in (None, API):
        validate_source(f"{pinned}_subscription")
        if provider() is None:
            raise SubscriptionError(pinned, UNAVAILABLE)
    if provider() is None:
        return None
    runtime = _module("runtime")
    chosen = pinned if pinned is not None else runtime.act_engine()
    if chosen not in (None, API):
        validate_source(f"{chosen}_subscription")
    return await runtime.engine_for_call(pinned)


async def resolve_engine():
    return await _module("runtime").resolve_engine() if provider() is not None else None


def act_engine(slug=None, *, picked=False):
    validate_model(slug)
    return _call("runtime", "act_engine", None, slug, picked=picked)


def call_writer(engine):
    return _call("runtime", "call_writer", None, engine)


def subscription_of(slug):
    engine = validate_model(slug)
    if engine and provider() is None:
        raise SubscriptionError(engine, UNAVAILABLE)
    return engine


def turn_subscription(state):
    from app.agents.slug_compat import turn_model_slug
    return subscription_of(turn_model_slug(state)) if state is not None else None


def uses_subscription():
    return _call("runtime", "uses_subscription", False)


def turn_usage():
    return _call("runtime", "turn_usage", {})


def failed(exc):
    return _call("runtime", "failed", exc, exc)


def forgive(exc):
    return _call("runtime", "forgive", None, exc)


def raise_if_failed():
    return _call("runtime", "raise_if_failed", None)


def message_provider():
    return _call("runtime", "message_provider", None)


async def bind_history(state, user_id, session_id):
    rebind(state)
    if provider() is not None:
        await _module("runtime").bind_history(state, user_id, session_id)


def note_paid_chat(paid):
    return _call("runtime", "note_paid_chat", None, paid)


async def persist_usage():
    if provider() is not None:
        await _module("runtime").persist_usage()


def current_history(state, user_id, session_id):
    return _call("runtime", "current_history", None, state, user_id, session_id)


def status():
    return _call("catalogue", "status", {})


def sections():
    return _call("catalogue", "sections", [])


def virtual_rows():
    return _call("catalogue", "virtual_rows", [])


def gone_rows():
    """Ollama rows whose model the server no longer has (blocking: a cached status read; never on the loop)."""
    return _call("catalogue", "gone_rows", set())


def model_configs():
    return _call("catalogue", "model_configs", {})


def name_of(slug):
    return _call("catalogue", "name_of", None, slug)


def writer_of(slug):
    return _call("catalogue", "writer_of", None, slug)


def ready(name):
    return (status().get(name) or {}).get("state") == READY


def call_timeout(timeout):
    return _call("runtime", "call_timeout", float(timeout or 0), timeout)


async def generate(llm_request, engine, tier, stream, effort=None, writer=None):
    require_provider(engine)
    async for response in _module("runtime").generate(llm_request, engine, tier, stream, effort, writer):
        yield response


async def complete(engine, **kwargs):
    require_provider(engine)
    return await _module("runtime").complete(engine, **kwargs)


async def search(engine, query):
    require_provider(engine)
    return await _module("runtime").search(engine, query)


def image_state(provider):
    """``provider``'s section (``sections``: its state, message, login command); None while it is not enabled."""
    return next((s for s in sections() if s["key"] == provider), None)


def media_failure_line(error_code, model_id):
    """What the user reads for a picture or a video ``model_id`` failed with ``error_code``: a subscription's own line
    (log in, its limit, start the service, a job lost in a restart) for a subscription picture or video model; None
    for any other failure or model."""
    provider = provider_of_image(model_id) or provider_of_video(model_id)
    failures = IMAGE_FAILURES if provider_of_image(model_id) else VIDEO_FAILURES
    state = next((state for state, code in failures.items() if code == error_code), None)
    if state is None or provider is None:
        return None
    return error_line(provider, state)


def told_media_failure(error_code, model_id):
    """A turn's reply says this picture's subscription refusal: the turn does not end by saying it again."""
    provider = provider_of_image(model_id)
    state = next((state for state, code in IMAGE_FAILURES.items() if code == error_code), None)
    if provider is not None and state is not None:
        _call("runtime", "told", None, provider, state)


# The app's sign-in to and logout from a subscription (``api/routes/local_ai``): the bridge runs the CLI's own.
def sign_in(provider, step="view", code=None):
    if PROVIDERS_SPEC[provider].transport != BRIDGE:
        raise SubscriptionError(provider, UNAVAILABLE, detail="no sign-in: its server is set in Settings")
    require_provider(provider)
    return _module("bridge").sign_in(provider, step, code)


def ollama_module():
    """The adapter's Ollama module for its settings (``api/routes/local_ai``), before the user turned Ollama on
    too; the typed refusal where Ollama cannot run here."""
    from app.services.llm.local_ai_access import ollama_available

    if not ollama_available() or local_ai_loader.load() is None:
        raise SubscriptionError(OLLAMA, UNAVAILABLE, detail="Ollama cannot run on this installation")
    return _module("ollama")


def accounts():
    """Each enabled subscription's state and account, read afresh from the bridge; {} when off."""
    return _call("bridge", "status", {})


def forget_status():
    """The next read asks the bridge again (a login just changed)."""
    _call("catalogue", "forget_status", None)


def draw_image(provider, prompt, aspect, images):
    require_provider(provider)
    return _module("bridge").image(provider, prompt, aspect, images)


# Video jobs on a subscription (``services/videos/subscription``): each needs the provider enabled for this user and
# the adapter present (``require_provider``), else the typed refusal; never an API fallback.
def start_video(provider, prompt, aspect, duration_s, images, timeout, start_frame=False):
    require_provider(provider)
    return _module("bridge").video_start(provider, prompt, aspect, duration_s, images, timeout, start_frame)


def video_status(provider, job_id):
    require_provider(provider)
    return _module("bridge").video_status(provider, job_id)


def video_result(provider, job_id):
    require_provider(provider)
    return _module("bridge").video_result(provider, job_id)


def ack_video(provider, job_id):
    require_provider(provider)
    return _module("bridge").video_ack(provider, job_id)


def subscription_error_in(exc):
    for _ in range(8):
        if exc is None or isinstance(exc, SubscriptionError):
            return exc
        exc = exc.__cause__ or exc.__context__
    return None


def price_provider(part, slug=None, *, picked=False):
    engine = act_engine(slug, picked=picked)
    if engine and part in _module("policy").ELIGIBLE_PARTS:
        return engine
    return None


def mark_acts(acts, engine):
    return _call("policy", "mark_acts", {str(k): dict(v) for k, v in acts.items()}, acts, engine)


__all__ = ["API", "AiSource", "IMAGE_FAILURES", "PROVIDER_OF", "ROUTE_PREFIX", "ROW_PROVIDER", "SLUGS",
           "SUBSCRIPTION_IMAGE_MODELS", "SUBSCRIPTION_VIDEO_MODELS", "VIDEO_FAILURES", "engine_of",
           "provider_of_image", "provider_of_video", "source_of", "LIMITED", "LOGGED_OUT", "LOST",
           "NAMES", "PROVIDERS", "READY", "START_COMMAND", "UNAVAILABLE", "SubscriptionError", "error_line"]


def reservation_engine(acts):
    return _call("policy", "reservation_engine", None, acts, act_engine())


def source_error_in(exc):
    for _ in range(8):
        if exc is None or isinstance(exc, SourceValidationError):
            return exc
        exc = exc.__cause__ or exc.__context__
    return None
