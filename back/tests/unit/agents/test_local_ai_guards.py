"""The production guarantees: nothing of the local subscription mode takes part outside a
developer machine, and with it off the catalogue, the references, the models and the calls are as
before it existed (relayed in the brief: "on production nothing about this may take part or
change anything that works now")."""

from __future__ import annotations

import re

import pytest

from app.edition import source_files
from app.services.llm import local_ai
from tests.factories.config_settings import BLANK_LOCAL, settings_from, validator_messages
from tests.support.local_ai_bridge import URL, reset, turn_on
from tests.support.repo import REPO_ROOT

BACK = REPO_ROOT / "back"


# --------------------------------------------------------------------------- #
# The three conditions and the boot refusal
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("url", "environment", "importable"), [
    ("", "development", True),  # the URL unset
    (URL, "production", True),
    (URL, "staging", True),
    (URL, "e2e", True),
    (URL, "development", False),  # the adapter is not in the image
])
async def test_the_mode_is_off_unless_all_three_hold(monkeypatch, url, environment, importable):
    from app.config import settings

    monkeypatch.setattr(settings, "local_ai_bridge_url", url)
    monkeypatch.setattr(settings, "environment", environment)
    reset(monkeypatch)
    if not importable:
        monkeypatch.setattr(__import__("app.services.llm.local_ai_loader", fromlist=["_import_adapter"]), "_import_adapter", lambda: None)

    assert local_ai.provider() is None and not local_ai.enabled()
    assert local_ai.virtual_rows() == [] and local_ai.model_configs() == {} and local_ai.sections() == []
    assert local_ai.status() == {} and not local_ai.uses_subscription()
    with local_ai.turn():
        assert await local_ai.engine_for_call() is None
        with pytest.raises((local_ai.SourceValidationError, local_ai.SubscriptionError)):
            local_ai.rebind({"models": {"slug": "claude-subscription"}})
            await local_ai.engine_for_call("claude")


# --------------------------------------------------------------------------- #
# Off: the references, the catalogue and the models as before
# --------------------------------------------------------------------------- #
_CACHED = {
    "ai_models": [{"id": 1, "name": "Claude Sonnet", "slug": "sonnet", "description": None, "version": None,
                   "is_disabled": False, "provider": "anthropic", "api_name": "claude-sonnet-5.6", "order": 1}],
    "modes": [], "post_types": [], "social_media_platforms": [], "translations": [],
}


def _references(monkeypatch) -> dict:
    from app.schemas.reference import AllReferencesResponse
    from app.services import reference

    monkeypatch.setattr(reference, "_cached_references", lambda db: _CACHED)
    monkeypatch.setattr("app.services.llm.direct_routes.claude_available", lambda: True)
    return AllReferencesResponse(**reference.references_with_default(None)).model_dump(exclude_unset=True)


def test_off_the_references_answer_exactly_as_before(monkeypatch):
    from app.config import settings
    from app.services import reference

    monkeypatch.setattr(settings, "local_ai_bridge_url", "")
    reset(monkeypatch)
    body = _references(monkeypatch)
    assert set(body) == {"ai_models", "modes", "post_types", "social_media_platforms", "translations",
                         "default_model_slug"}
    assert body["default_model_slug"] == "sonnet"
    assert set(body["ai_models"][0]) == {"id", "name", "slug", "description", "order", "version", "is_disabled"}
    assert reference.get_all_references(None) is _CACHED  # no copy, no overlay


def test_on_the_references_add_the_subscriptions_and_keep_the_cache_whole(monkeypatch, _no_unmocked_http):
    from app.services.llm.local_ai_contracts import BRIDGE_PROVIDERS, PROVIDERS as ALL

    PROVIDERS = {key: ALL[key] for key in BRIDGE_PROVIDERS}  # Ollama's rows are its server's (test_local_ai_ollama)

    bridge = turn_on(monkeypatch, _no_unmocked_http)
    first = next(iter(PROVIDERS))
    bridge.states[first] = "logged_out"
    body = _references(monkeypatch)

    chat = [(slug, key) for key, spec in PROVIDERS.items() for slug in spec.chat_slugs]
    assert [m["slug"] for m in body["ai_models"]] == ["sonnet", *(slug for slug, _ in chat)], (
        "Each chat slug of local_ai_contracts.PROVIDERS needs its row in back/local_ai/catalogue.ROWS, in the "
        "registry's order")
    assert [m.get("section") for m in body["ai_models"]] == [None, *(key for _, key in chat)]
    # Readiness apart from identity: the logged-out one is listed, the ready one is the default.
    assert body["default_model_slug"] == "sonnet"
    assert [(s["key"], s["state"]) for s in body["model_sections"]] == [
        (key, "logged_out" if key == first else "ready") for key in PROVIDERS]
    assert len(_CACHED["ai_models"]) == 1
    bridge.states.update(dict.fromkeys(PROVIDERS, "limited"))
    assert _references(monkeypatch)["default_model_slug"] == "sonnet"  # none ready: the API default


def test_off_a_model_built_for_a_slug_is_the_same_object_as_before(monkeypatch):
    from app.agents import model_config
    from app.config import settings

    monkeypatch.setattr(settings, "local_ai_bridge_url", "")
    reset(monkeypatch)
    monkeypatch.setattr(model_config, "_model_configs", {
        "sonnet": {"provider": "anthropic", "api_name": "claude-sonnet-5.6", "reasoning_effort": None}})
    monkeypatch.setattr(model_config, "_configs_loaded", True)
    model = model_config.get_model_for_agent("sonnet")
    assert model.engine is None and model.tier == "writing"
    assert model_config._build_litellm_model("anthropic", "claude-sonnet-5.6").removeprefix("openrouter/").startswith(
        "anthropic/")


def test_unpicked_models_follow_a_ready_subscription_and_picked_ones_stay(monkeypatch, _no_unmocked_http):
    from unittest.mock import MagicMock

    from app.schemas.session import ModelOption
    from app.services.sessions import modes

    db = MagicMock()
    db.query.return_value.filter.return_value.order_by.return_value.all.return_value = [("sonnet", "anthropic")]
    db.query.return_value.filter.return_value.scalar.return_value = "Claude Sonnet"
    monkeypatch.setattr(modes.direct_routes, "claude_available", lambda: True)

    def resolve(slug, picked):
        return modes._resolve_model_state(db, ModelOption(slug=slug, name=slug, picked=picked))

    assert resolve("sonnet", False)["slug"] == "sonnet"  # off: as before
    turn_on(monkeypatch, _no_unmocked_http)
    assert resolve("sonnet", False)["slug"] == "sonnet"
    assert resolve("sonnet", True)["slug"] == "sonnet"
    assert resolve("codex-subscription", False)["slug"] == "codex-subscription"  # its model kept
    assert resolve("codex-subscription-astra", False)["slug"] == "codex-subscription-astra"  # The rows too
    assert resolve("claude-subscription-sonnet", True)["slug"] == "claude-subscription-sonnet"
    assert resolve("gone", False)["slug"] == "sonnet"


# --------------------------------------------------------------------------- #
# AI images: off, the subscription's image model exists nowhere
# --------------------------------------------------------------------------- #
def test_off_no_video_surface_lists_or_takes_a_subscription_s_model(monkeypatch):
    """The same for subscription video — the stable schema recognises the ids, nothing offers or runs
    one while the installation cannot (``tests/integration/services/videos/test_videos_local_ai.py`` proves it on a
    fake model while the mapping is empty)."""
    from typing import get_args

    from pydantic import TypeAdapter

    from app.config import settings
    from app.mcp.tools_videos import VideoModelId
    from app.services.llm.local_ai_access import bridge_available
    from app.services.videos import models

    monkeypatch.setattr(settings, "local_ai_bridge_url", "")
    reset(monkeypatch)
    subs = list(models.SUBSCRIPTION_MODELS)
    assert subs == list(local_ai.SUBSCRIPTION_VIDEO_MODELS), (
        "Each video model of local_ai_contracts.PROVIDERS needs its VideoModel in "
        "services/videos/models.SUBSCRIPTION_MODELS (add its facts to _SUBSCRIPTION_VIDEO_FACTS)")
    model_literal, advertised = get_args(VideoModelId)
    # A retired id whose stand-in is a generator is still taken (and made on the stand-in).
    kept = {k for k, (_name, stand) in models.RETIRED.items() if stand in models.GENERATORS}
    assert set(get_args(model_literal)) == {*models.GENERATORS, *subs, *kept}
    assert not bridge_available()  # Ollama makes no video: its being on changes nothing here
    assert TypeAdapter(VideoModelId).json_schema()["enum"] == list(models.GENERATORS)
    assert list(models.VIDEO_MODELS) == list(models.GENERATORS)
    assert all(models.get_model(sub) is None and models.known_model(sub) is not None for sub in subs)
    for provider in set(local_ai.SUBSCRIPTION_VIDEO_MODELS.values()):
        with pytest.raises(local_ai.SourceValidationError):
            local_ai.start_video(provider, "a lime", "16:9", 6, [], 60)  # never reaches a bridge


def test_a_celery_task_without_the_back_root_on_sys_path_still_loads_the_adapter():
    """Celery puts its working directory on sys.path only while it loads the app: the adapter is loaded from its
    file then (the image task), and is the one package its own modules import by name."""
    import subprocess
    import sys

    code = (
        "import sys; root = sys.argv[1]; sys.path.insert(0, root)\n"
        "from app.services.llm import local_ai\n"
        "sys.path.remove(root); sys.modules.pop('local_ai', None)\n"
        "from app.services.llm.local_ai_loader import _import_adapter\n"
        "adapter = _import_adapter()\n"
        "import local_ai.bridge as b\n"
        "print(adapter is sys.modules['local_ai'], b.image.__module__)\n"
    )
    out = subprocess.run([sys.executable, "-c", code, str(BACK)], cwd="/", capture_output=True, text=True,
                         timeout=60)
    assert out.stdout.split() == ["True", "local_ai.bridge"], out.stderr[-2000:]
