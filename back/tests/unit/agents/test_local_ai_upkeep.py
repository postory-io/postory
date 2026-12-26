"""Focused subscription drift contracts: AI execution doors, common purpose roles, paid AI
turn parts, and the independently deployed bridge's writers and transport limits.

Ordinary tools use the SDK declaration directly (test_subscription_architecture); unrelated
settings, ledger entries and non-AI product prices need no subscription-specific inventory.
No models or external services are called.
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path
from typing import Iterator, Optional

import pytest

from app import edition
from app.edition import source_files, source_path
import app
from tests.support.repo import REPO_ROOT

APP = Path(app.__file__).resolve().parent
CHECKLIST = 'local_ai/README.md, "You changed the chat: what the subscription needs"'
HERE = "back/tests/unit/agents/test_local_ai_upkeep.py"


def _message(title: str, found: list[str], means: str, change: str, declare: str) -> str:
    from app.services.llm.local_ai_contracts import PROVIDERS

    names = " or ".join(spec.name for spec in PROVIDERS.values())
    return "\n".join([
        "", f"SUBSCRIPTION MODE: {title}", *(f"  - {line}" for line in found), "",
        f"What it means for a developer running Postory on their {names} subscription: {means}",
        f"What to change: {change}",
        f"If it is intended: {declare}",
        f"Checklist: {CHECKLIST}.",
    ])


# --------------------------------------------------------------------------- #
# The code, read once
# --------------------------------------------------------------------------- #
def _sources() -> Iterator[tuple[str, ast.Module]]:
    for path in source_files():
        if "__pycache__" not in path.parts:
            yield str(source_path(path)), ast.parse(path.read_text(), str(path))


#: Every app file's tree, held only while this file runs: some 1,900 trees kept for the whole run slow every
#: garbage collection of the tests after it.
SOURCES: dict[str, ast.Module] = {}


@pytest.fixture(scope="module", autouse=True)
def _read_sources():
    SOURCES.update(_sources())
    yield
    SOURCES.clear()


def _module(rel: str) -> str:
    return rel.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def _aliases(rel: str, tree: ast.Module) -> dict[str, str]:
    """Each name a file uses for something → its full dotted name: its own top-level defs and every import
    (a lazy one inside a function too)."""
    out = {n.name: f"{_module(rel)}.{n.name}" for n in tree.body
           if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                out[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _dotted(node: ast.AST, aliases: dict[str, str]) -> Optional[str]:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([aliases.get(node.id, node.id), *reversed(parts)])


def _walk(tree: ast.Module) -> Iterator[tuple[str, ast.AST]]:
    """Every node with the qualified name of the def or class it is in ("<module>" at the top); docstrings left out."""
    def visit(node: ast.AST, scope: list[str]) -> Iterator[tuple[str, ast.AST]]:
        body = getattr(node, "body", None)
        doc = body[0] if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
            and isinstance(body[0].value, ast.Constant) else None
        for child in ast.iter_child_nodes(node):
            if child is doc:
                continue
            yield ".".join(scope) or "<module>", child
            named = isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            yield from visit(child, [*scope, child.name] if named else scope)
    yield from visit(tree, [])


def _function(rel: str, name: str) -> ast.AST:
    for node in ast.walk(SOURCES[rel]):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{rel} has no function {name}: update {HERE}, which names it")


# --------------------------------------------------------------------------- #
# 1. Every model or paid AI call goes through the two doors
# --------------------------------------------------------------------------- #
#: What calls a model or a paid AI service directly: SDK clients, litellm's call functions, ADK's own models,
#: and our own direct clients (OpenRouter's HTTP client, the dev OpenAI key, the embeddings call, whose key a call
#: goes out on).
AI_CALLABLES = {
    "anthropic.Anthropic", "anthropic.AsyncAnthropic", "openai.OpenAI", "openai.AsyncOpenAI",
    "google.genai.Client", "google.generativeai.GenerativeModel", "exa_py.Exa", "exa_py.AsyncExa",
    "google.adk.models.lite_llm.LiteLlm", "google.adk.models.google_llm.Gemini",
    *(f"litellm.{f}" for f in (
        "completion", "acompletion", "embedding", "aembedding", "image_generation", "aimage_generation",
        "image_edit", "aimage_edit", "responses", "aresponses", "text_completion", "atext_completion",
        "transcription", "atranscription", "speech", "aspeech", "rerank", "arerank")),
    "app.services.llm.openrouter.OpenRouterClient", "app.services.llm.openrouter_standin.openai_key",
    "app.services.llm.openrouter_limit.aembedding",
    "app.services.ai_access.openrouter", "app.services.ai_access.openrouter_media", "app.services.ai_access.fal",
    "app.services.ai_access.exa",
}
#: A model class of our own: it must be RetryingLiteLlm or live inside it.
AI_BASES = {"google.adk.models.lite_llm.LiteLlm", "google.adk.models.google_llm.Gemini",
            "google.adk.models.base_llm.BaseLlm"}
#: ADK agents: given a model by its name (a string), ADK builds its own model, around both doors.
ADK_AGENTS = {"google.adk.agents.LlmAgent", "google.adk.agents.Agent", "google.adk.agents.llm_agent.LlmAgent"}
#: Settings an AI provider's call needs (its key, address or model): reading one is calling that provider.
AI_SETTINGS = {
    "openrouter_api_key", "openrouter_base_url",
    "gemini_api_key", "gemini_base_url", "exa_ai_api_key", "litellm_api_key", "google_api_key",
    "post_embedding_model",
}
#: The same, read from the environment.
AI_ENV = {"OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY",
          "EXA_API_KEY", "XAI_API_KEY"}
#: AI providers' API hosts written into the code.
AI_HOSTS = ("openrouter.ai", "api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com",
            "api.exa.ai", "api.x.ai", "api.groq.com", "api.mistral.ai", "api.deepseek.com", "api.perplexity.ai",
            "api.together.xyz", "fal.run", "api.replicate.com", "api.elevenlabs.io")

_DOOR = "the {} door's own API path, taken only after local_ai.engine_for_call answered None"
#: Every place allowed to call a model or paid AI service directly, ``(file, def)`` → why.
DIRECT_AI_CALLS = {
    # The ADK door (agents/retrying_llm.py) and the routes it owns.
    ("app/agents/retrying_llm.py", "RetryingLiteLlm"): "the ADK door itself",
    ("app/agents/retrying_llm.py", "RetryingLiteLlm.routes"): _DOOR.format("ADK"),
    ("app/agents/llm_routes.py", "_dev_route"): "a RetryingLiteLlm route: " + _DOOR.format("ADK"),
    ("app/agents/gemini_direct.py", "DirectGemini.__init__"): "RetryingLiteLlm's direct Gemini route: "
                                                              + _DOOR.format("ADK"),
    ("app/agents/gemini_direct.py", "direct_gemini"): "RetryingLiteLlm's direct Gemini route: " + _DOOR.format("ADK"),
    # The single-call door (services/llm/client.py) and the client it owns.
    ("app/services/llm/client.py", "LLMClient._openrouter_call"): _DOOR.format("single-call"),
    ("app/services/llm/client.py", "LLMClient._openrouter_client"): _DOOR.format("single-call"),
    # Outside the doors, decided.
    ("app/agents/tools/web_search.py", "web_search_impl"): "Exa web search, after local_ai.engine_for_call answered "
        "None; on a subscription it searches with the subscription's own tool (_local_search)",
    ("app/agents/tools/link_tools/page_reader.py", "read_with_exa"): "Exa page contents, skipped on a subscription "
        "(local_ai.uses_subscription): the page is fetched directly",
    ("app/services/llm/gemini_media.py", "client"): "Gemini watches a YouTube video or an uploaded one: no "
        "subscription can, so a video stays priced on a subscription too (local_ai.policy.ELIGIBLE_PARTS leaves "
        "youtube out; an uploaded one is its own charge, videos.notes)",
    ("app/services/videos/read.py", "read_video"): "as gemini_media.client",
    ("app/services/videos/notes.py", "start"): "says an own server has no key for it, before anything is claimed",
    ("app/agents/tools/link_tools/youtube.py", "read_youtube_video"): "as gemini_media.client",
    ("app/agents/tools/link_tools/youtube.py", "readable_seconds"): "as gemini_media.client",
    ("app/services/images/generate.py", "call_provider"): "API image models on OpenRouter; the subscription's "
        "picture model (model.subscription) returns before them, to _call_subscription",
    ("app/services/post_embeddings.py", "_aembed"): "post embeddings (search, duplicates): no subscription makes "
        "embeddings; a fraction of a cent of Postory's, never the user's credits",
    ("app/services/llm/openrouter_limit.py", "aembedding"): "as post_embeddings._aembed",
    ("app/services/ai_access.py", "<module>"): "Exa's and fal's addresses; calls nothing",
    ("app/services/ai_access.py", "openrouter"): "whose key a call above goes out on; calls nothing",
    ("app/services/ai_access.py", "openrouter_media"): "as openrouter, for a picture or a video (a dev stand-in's "
        "address where there is one); calls nothing",
    ("app/services/ai_access.py", "own_openrouter"): "whether the server has its own key (Settings); calls nothing",
    ("app/services/ai_access.py", "exa"): "whose key a call above goes out on; calls nothing",
    ("app/services/ai_access.py", "through_cloud"): "reads whose key fal or OpenRouter would go out on; calls nothing",
    ("app/config.py", "Settings"): "OpenRouter's default address (a setting)",
    ("app/services/images/models.py", "<module>"): "OpenRouter's price-check URL for the image catalogue (a "
        "maintainer's check, no model call)",
    ("app/services/tool_connectors/catalog.py", "<module>"): "ElevenLabs' MCP address in the tool-connector "
        "catalogue: a connector the user links with their own account and the broker calls on their act (their "
        "credits), never a model call of Postory's; the same on a subscription",
    ("app/services/videos/generate.py", "_base"): "API video models on OpenRouter; a subscription video model "
        "(model.subscription) goes to services/videos/subscription instead (VIDEO_PROVIDER_CALLS below), and "
        "request_body and submit refuse its id",
    ("app/services/videos/generate.py", "_headers"): "as videos.generate._base",
    ("app/services/videos/catalog/base.py", "<module>"): "OpenRouter's price-check URL for the video cards (a "
        "maintainer's check, no model call)",
    # Recreate in 1080p: no subscription upscales video, so the ByteDance upscaler is always fal's paid
    # queue, priced and held like any AI video (a subscription row never reaches it: its model is an upscaler's id).
    ("app/services/videos/fal.py", "_access"): "fal's queue for the ByteDance upscaler: no "
        "subscription upscales video",
}


#: The cloud's own routes before OpenRouter (`services/llm/direct_routes`: Claude on its Anthropic keys) and its
#: dev stand-in for an OpenRouter key over its limit (`services/llm/openrouter_standin`).
CLOUD_DIRECT_AI_CALLS = {
    ("app/agents/anthropic_routes.py", "anthropic_model"): "builds a RetryingLiteLlm (the ADK door) on Anthropic",
    ("app/agents/anthropic_routes.py", "structured_route.held_to"): "a RetryingLiteLlm route: " + _DOOR.format("ADK"),
    ("app/services/llm/direct_routes.py", "ClaudeRoutes._anthropic_client"): _DOOR.format("single-call"),
    ("app/services/llm/direct_routes.py", "ClaudeRoutes._claude"): _DOOR.format("single-call"),
    ("app/services/llm/direct_routes.py", "warm_up"): "builds an Anthropic client on a dummy key to warm its "
        "imports; opens no connection",
    ("app/services/llm/openrouter_standin.py", "_openai_direct_route"): "a RetryingLiteLlm route: "
        + _DOOR.format("ADK"),
    ("app/services/llm/openrouter_standin.py", "<module>"): "OpenAI's base URL for the dev stand-in's calls, each "
        "reached only through a door (chat, images, embeddings)",
    ("app/services/llm/openrouter_standin.py", "openai_key"): "reads the dev OpenAI key; calls nothing",
    ("app/services/llm/openrouter_standin.py", "enabled"): "whether the dev OpenAI key is set; calls nothing",
    ("app/services/llm/openrouter_standin.py", "_openai_chat"): "OpenRouterClient's dev OpenAI stand-in, used only by "
        + _DOOR.format("single-call"),
    ("app/services/llm/openrouter_standin.py", "_openai_embedding"): "as post_embeddings._aembed",
    ("app/services/llm/openrouter_standin.py", "_call_openai"): "API image models on OpenAI in dev while the "
        "OpenRouter key is over its limit; reached only from generate.call_provider, after the subscription's model "
        "returned",
    ("app/services/llm/openrouter_standin.py", "probe_remaining"): "the OpenRouter key's remaining limit (GET /key): "
        "no model call",
}
if edition.CLOUD:  # and the cloud's Anthropic key pool, its settings and its own places
    from tests.unit.agents.test_local_ai_upkeep_cloud import KEY_POOL_AI_CALLS, KEY_POOL_AI_SETTINGS

    AI_SETTINGS.update(KEY_POOL_AI_SETTINGS)
    DIRECT_AI_CALLS.update(CLOUD_DIRECT_AI_CALLS)
    DIRECT_AI_CALLS.update(KEY_POOL_AI_CALLS)


#: Postory Cloud's AI for people's own copies: it serves another installation's calls, charged to that account.
#: Nobody's chat here runs through it, so no subscription could.
GATEWAY = "app/services/copies/"


def _ai_sites() -> dict[tuple[str, str], list[str]]:
    """``{(file, def): ["file:line what", …]}``: every place that calls a model or paid AI service directly."""
    found: dict[tuple[str, str], list[str]] = {}
    for rel, tree in SOURCES.items():
        if rel.startswith(GATEWAY):
            continue
        aliases = _aliases(rel, tree)
        for scope, node in _walk(tree):
            what = None
            if isinstance(node, ast.Call):
                name = _dotted(node.func, aliases)
                if name in AI_CALLABLES:
                    what = f"calls {name}"
                elif name in ADK_AGENTS and any(k.arg == "model" and isinstance(k.value, ast.Constant)
                                                for k in node.keywords):
                    what = f"builds {name} on a model named by a string"
                elif name in ("os.environ.get", "os.getenv") and node.args and \
                        isinstance(node.args[0], ast.Constant) and node.args[0].value in AI_ENV:
                    what = f"reads ${node.args[0].value}"
            elif isinstance(node, ast.ClassDef):
                bases = [b for b in (_dotted(b, aliases) for b in node.bases) if b in AI_BASES]
                if bases:
                    what, scope = f"subclasses {bases[0]}", f"{scope}.{node.name}".removeprefix("<module>.")
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and \
                    node.value.id == "settings" and node.attr in AI_SETTINGS:
                what = f"reads settings.{node.attr}"
            elif isinstance(node, ast.Subscript) and _dotted(node.value, aliases) == "os.environ" and \
                    isinstance(node.slice, ast.Constant) and node.slice.value in AI_ENV:
                what = f"reads ${node.slice.value}"
            elif isinstance(node, ast.Constant) and isinstance(node.value, str) and \
                    any(h in node.value for h in AI_HOSTS):
                what = f"names an AI provider's address ({node.value[:60]})"
            if what:
                found.setdefault((rel, scope), []).append(f"{rel}:{node.lineno} {what}")
    return found


def test_every_model_or_paid_ai_call_goes_through_the_two_doors():
    found = _ai_sites()
    new = [line for key in sorted(set(found) - set(DIRECT_AI_CALLS)) for line in found[key]]
    assert not new, _message(
        "a model or paid AI service is called outside the two doors",
        new,
        "this call goes to the paid API (and its key) even while the chat runs on their subscription: it costs "
        "money, fails without a key, and the subscription never sees it.",
        "call the model through a door instead: an ADK agent's model from agents/model_config.py "
        "(get_model_for_agent, fast_model, chat_agent_model: a RetryingLiteLlm with its tier), a single call "
        "through services/llm/client.get_llm_client().complete(..., purpose=...) with its role in "
        "services/llm/purpose.py. A service a subscription cannot do (a video, embeddings) asks "
        "local_ai.engine_for_call() or local_ai.uses_subscription() first, as tools/web_search.web_search_impl does.",
        f"add its (file, def) with a one-line reason to DIRECT_AI_CALLS in {HERE}.",
    )
    stale = sorted(f"{f} {d}" for f, d in set(DIRECT_AI_CALLS) - set(found))
    assert not stale, _message(
        "DIRECT_AI_CALLS lists places that no longer call a model directly", stale,
        "nothing; the list is out of date.",
        f"remove these entries from DIRECT_AI_CALLS in {HERE}.", "-",
    )


#: Video's paid provider calls (OpenRouter), ``(file, def)`` → the subscription branch that comes before each.
VIDEO_PAID_CALLS = {f"app.services.videos.generate.{f}" for f in ("submit", "status", "download", "request_body")}
VIDEO_PROVIDER_CALLS = {
    ("app/services/videos/pipeline.py", "_submit"): "model.subscription → subscription.start",
    ("app/services/videos/pipeline.py", "job_status"): "subscription.provider_of → subscription.status",
    ("app/services/videos/pipeline.py", "finalize"): "subscription.provider_of → subscription.download, then ack",
    # An upscale row's model is an upscaler's id, never a subscription model's: Flux on OpenRouter.
    ("app/services/videos/upscale.py", "submit"): "upscaler_of(row.model) → Flux on OpenRouter, ByteDance on fal; "
        "no subscription upscales video",
    ("app/services/videos/upscale.py", "job_status"): "an upscaler's job alone: Flux on OpenRouter, ByteDance on fal",
    ("app/services/videos/upscale.py", "download_parts"): "an upscaler's parts alone (a long video)",
    # A change inside a video: the row's model is a changer's id, never a subscription model's.
    ("app/services/videos/change.py", "submit"): "changer_of(row.model) → FLUX Video Edit on OpenRouter, Kling on "
        "fal; no subscription changes video",
}


def test_every_paid_video_call_has_its_subscription_branch_first():
    """A subscription video row never reaches OpenRouter. Each place that submits, polls or downloads
    an API video job is declared, and dispatches by the row's model to ``services/videos/subscription`` first."""
    found: dict[tuple[str, str], list[str]] = {}
    for rel, tree in SOURCES.items():
        if rel == "app/services/videos/generate.py":
            continue
        aliases = _aliases(rel, tree)
        for scope, node in _walk(tree):
            if isinstance(node, ast.Call) and _dotted(node.func, aliases) in VIDEO_PAID_CALLS:
                # A helper inside a def ("submit.send") goes by the def: its branch is made there.
                found.setdefault((rel, scope.split(".")[0]), []).append(
                    f"{rel}:{node.lineno} calls {_dotted(node.func, aliases)}")
    new = [line for key in sorted(set(found) - set(VIDEO_PROVIDER_CALLS)) for line in found[key]]
    assert not new, _message(
        "a new path submits, polls or downloads a paid (OpenRouter) video with no subscription policy", new,
        "a video their subscription should make at 0 credits goes to OpenRouter instead (paid, and it fails "
        "without a key), or a subscription row's job id is polled on the wrong provider.",
        "dispatch by the row's model first, as pipeline.job_status does: subscription.provider_of(model_id) → "
        "services/videos/subscription (start, status, download, ack), else videos.generate.",
        f"add its (file, def) with the branch it takes to VIDEO_PROVIDER_CALLS in {HERE}.",
    )
    stale = sorted(f"{f} {d}" for f, d in set(VIDEO_PROVIDER_CALLS) - set(found))
    assert not stale, f"VIDEO_PROVIDER_CALLS lists places that no longer call videos.generate: remove them in {HERE}"
    unbranched = []
    for rel, name in VIDEO_PROVIDER_CALLS:
        fn = _function(rel, name)
        names = {_dotted(n, _aliases(rel, SOURCES[rel])) for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
        if not names & {"model.subscription", "app.services.videos.subscription.provider_of"}:
            unbranched.append(f"{rel} {name}")
    assert not unbranched, _message(
        "a declared paid video call lost its subscription branch", unbranched,
        "a subscription row would be sent to OpenRouter.",
        "branch on model.subscription or subscription.provider_of(model_id) before videos.generate, as declared.",
        f"if the place no longer calls videos.generate, remove it from VIDEO_PROVIDER_CALLS in {HERE}.",
    )


# --------------------------------------------------------------------------- #
# Single calls: each purpose has its tier
# --------------------------------------------------------------------------- #
#: The single-call door's methods and the helpers that hand a purpose straight to them.
PURPOSE_CALLS = {"complete", "complete_result", "condense_source", "clean_with_llm"}


def _purposes() -> dict[str, list[str]]:
    """``{purpose: ["file:line", …]}`` for every single call; dynamic purposes use the common default."""
    found: dict[str, list[str]] = {}
    for rel, tree in SOURCES.items():
        constants = {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
                     and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
                     for t in n.targets if isinstance(t, ast.Name)}
        for scope, node in _walk(tree):
            if not (isinstance(node, ast.Call) and (getattr(node.func, "attr", None)
                                                    or getattr(node.func, "id", None)) in PURPOSE_CALLS):
                continue
            for k in node.keywords:
                if k.arg != "purpose" or (isinstance(k.value, ast.Name) and k.value.id == "purpose"):
                    continue  # a pass-through: its caller names it
                if isinstance(k.value, ast.Constant) and isinstance(k.value.value, str):
                    purpose = k.value.value
                elif isinstance(k.value, ast.Name) and k.value.id in constants:
                    purpose = constants[k.value.id]
                else:
                    continue  # Dynamic caller purposes use common tuning_for's explicit default role.
                found.setdefault(purpose, []).append(f"{rel}:{node.lineno} purpose={purpose}")
    return found


def test_every_single_call_purpose_has_a_common_execution_role():
    from app.services.llm.purpose import PURPOSE_EFFORT, tuning_for

    found = _purposes()
    new = [line for p in sorted(set(found) - set(PURPOSE_EFFORT)) for line in found[p]]
    assert not new, _message(
        "added a model-call purpose without common execution metadata", new,
        "the API and subscription need the same writing/chat/fast classification.",
        "add the purpose's PurposeTuning(role=...) in app/services/llm/purpose.py; "
        "the subscription reads that metadata automatically.",
        "use the same common metadata for an intentional chat/default role; no subscription registry.",
    )
    assert all(tuning_for(p).role in {"writing", "chat", "fast"} for p in found)


# --------------------------------------------------------------------------- #
# 2. Every paid action has a decided price on the subscription
# --------------------------------------------------------------------------- #
FREE, CHARGED = "free on the subscription", "charged on the subscription too"

#: plans.turn_price's parts (one chat turn's bill) → decision, why.
TURN_PARTS = {
    "chat": (FREE, "the message itself: turn_credits._chat_sub"),
    "posts": (FREE, "local_ai.policy.ELIGIBLE_PARTS"),
    "links": (FREE, "local_ai.policy.ELIGIBLE_PARTS (the page is fetched, no Exa)"),
    "web_search": (FREE, "local_ai.policy.ELIGIBLE_PARTS (the subscription's own search)"),
    "photos": (FREE, "local_ai.policy.ELIGIBLE_PARTS (the subscription reads the photo)"),
    "network_versions": (FREE, "TurnMeter.free_versions"),
    "youtube": (CHARGED, "Gemini watches the video; no subscription can"),
}


def _dict_keys(rel: str, function: str, assigned: Optional[str] = None) -> set[str]:
    """The string keys of the dict a function returns (or assigns to ``assigned``)."""
    for node in ast.walk(_function(rel, function)):
        target = node.value if isinstance(node, ast.Return) else node.value if (
            isinstance(node, ast.Assign) and any(getattr(t, "id", None) == assigned for t in node.targets)) else None
        if isinstance(target, ast.Dict) and (assigned or isinstance(node, ast.Return)):
            return {k.value for k in target.keys if isinstance(k, ast.Constant)}
    raise AssertionError(f"{rel} {function} builds no dict: update {HERE}")


# --------------------------------------------------------------------------- #
# 3. The bridge (local_ai/bridge) and the backend agree
# --------------------------------------------------------------------------- #
def _bridge():
    path = REPO_ROOT / "local_ai" / "bridge" / "common.py"
    spec = importlib.util.spec_from_file_location("local_ai_bridge_common", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_backend_registry_and_the_bridge_s_name_the_same_providers():
    """One provider registry each side: ``local_ai_contracts.PROVIDERS`` (backend, static data) and
    ``local_ai/bridge/providers.py`` (the bridge), with the same keys and capabilities. A provider of another
    transport (Ollama: its own server's API) is no bridge provider."""
    from app.services.llm.local_ai_contracts import BRIDGE_PROVIDERS, PROVIDERS

    bridge = _bridge()
    ours, theirs = list(BRIDGE_PROVIDERS), list(bridge.PROVIDERS)
    assert ours == theirs, _message(
        "the backend's and the bridge's subscription providers differ",
        [f"back/app/services/llm/local_ai_contracts.PROVIDERS: {ours}", f"local_ai/bridge (registry): {theirs}"],
        "a provider only the bridge knows can never be chosen; one only the backend knows fails every call "
        "(bad_request) and its status reads unavailable.",
        "add the provider to both, in the same order: a ProviderSpec row in "
        "back/app/services/llm/local_ai_contracts.PROVIDERS (key, name, capabilities, chat slugs, picture and video "
        "model ids) and its module in local_ai/bridge (providers.MODULES), then its chat rows in "
        "back/local_ai/catalogue.ROWS, each picture model's facts in "
        "back/app/services/images/models._SUBSCRIPTION_IMAGE_FACTS and each video model's in "
        "its card in back/app/services/videos/catalog/ (registry.SUBSCRIPTION_MODELS).", "-",
    )
    registry = getattr(bridge, "registry", None)
    if registry is not None:  # the bridge's registry (S1-bridge): each provider module's SPEC
        differ = [f"{key}: backend {sorted(PROVIDERS[key].capabilities)}, bridge {sorted(module.SPEC.capabilities)}"
                  for key, module in registry().items()
                  if key in PROVIDERS and set(PROVIDERS[key].capabilities) != set(module.SPEC.capabilities)]
        assert not differ, _message(
            "the backend and the bridge give a provider different capabilities", differ,
            "a capability only the backend names is offered and fails (bad_request); one only the bridge has is "
            "never offered.",
            "set the same capabilities in back/app/services/llm/local_ai_contracts.PROVIDERS and the provider's SPEC "
            "in local_ai/bridge/<provider>.py.", "-",
        )


def test_every_registry_chat_slug_has_a_menu_row_and_every_row_a_registry_slug():
    from app.services.llm.local_ai_contracts import BRIDGE_PROVIDERS, PROVIDERS
    from local_ai.catalogue import ROWS

    # A server provider's rows are its server's models (catalogue.ollama_rows); its one slug is the receipt's.
    registry = {(slug, key) for key, spec in PROVIDERS.items() if key in BRIDGE_PROVIDERS for slug in spec.chat_slugs}
    rows = {(r.slug, r.provider) for r in ROWS}
    assert registry == rows, _message(
        "the catalogue's subscription rows and the registry's chat slugs differ",
        [f"rows only in back/local_ai/catalogue.ROWS: {sorted(rows - registry)}",
         f"slugs only in local_ai_contracts.PROVIDERS: {sorted(registry - rows)}"],
        "a row without static provenance is not refused when its provider is off and its history reads as paid; a "
        "registry slug without a row is never offered.",
        "add the slug to its provider's chat_slugs in back/app/services/llm/local_ai_contracts.PROVIDERS and its "
        "row (slug, provider, writer, name, description) to back/local_ai/catalogue.ROWS.",
        "a retired row's slug stays readable for history: keep it in the registry and list it here as retired.",
    )


def test_the_bridge_knows_every_menu_row_s_writer_and_each_writer_has_a_row():
    from local_ai.catalogue import ROWS

    bridge = _bridge()
    rows = {(r.provider, r.writer) for r in ROWS if r.writer}
    served = {(p, w) for p, named in bridge.WRITERS.items() for w in named}
    assert rows == served, _message(
        "the menu's subscription rows and the bridge's writers differ",
        [f"rows in back/local_ai/catalogue.ROWS: {sorted(rows)}",
         f"writers in local_ai/bridge/common.py WRITERS: {sorted(served)}"],
        "a row the bridge does not know fails every post it writes (bad_request); a writer with no row is "
        "unreachable.",
        "add the row to back/local_ai/catalogue.ROWS (slug, provider, writer, name, description) and the writer's "
        "model to WRITERS in local_ai/bridge/common.py together, then rebuild the bridge "
        "(docker compose -f local_ai/compose.yml up -d --build).", "-",
    )


def test_the_bridge_s_limits_are_the_backend_s():
    from local_ai import bridge as client

    bridge = _bridge()
    pairs = [("IMAGE_PROMPT_MAX", bridge.IMAGE_PROMPT_MAX, client.IMAGE_PROMPT_MAX),
             ("max body", bridge.Settings({}).max_body, client.MAX_BODY_BYTES)]
    differ = [f"{n}: bridge {b}, back/local_ai/bridge.py {c}" for n, b, c in pairs if b != c]
    assert not differ, _message(
        "the bridge's /image limits and the backend's differ", differ,
        "a picture Postory sends whole may be refused by the bridge (the user sees no image).",
        "set the same number in local_ai/bridge/common.py and back/local_ai/bridge.py; the bridge's limit stays "
        "above Postory's longest picture prompt (test_images_local_ai.test_the_longest_picture_postory_sends_"
        "fits_the_bridge_s_limits).", "-",
    )


def test_answered_call_providers_are_explicit_even_when_models_share_an_opaque_name():
    """New subscription call paths must preserve engine facts, never decode a model's name."""
    from local_ai import runtime
    from app.services.turn_credits import parts_of
    from app.plans import SUBSCRIPTION_PART

    with runtime.turn():
        runtime._answered("claude", "same-opaque-model", "upkeep")
        runtime._answered("codex", "same-opaque-model", "upkeep")
        usage = runtime.turn_usage()
    parts = parts_of({}, calls=usage["calls"], call_providers=usage["call_providers"])
    record = parts[SUBSCRIPTION_PART]
    assert record["calls"] == {"same-opaque-model": 2}, "A restored API engine must not erase subscription calls"
    assert set(record["providers"]) == {"claude", "codex"}, "Each answered call must pass its actual engine"
    assert record["call_providers"] == {"claude": {"same-opaque-model": 1}, "codex": {"same-opaque-model": 1}}
