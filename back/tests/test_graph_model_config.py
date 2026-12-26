"""The model registry the whole graph engine resolves every agent through.

`model_config` decides *which* API a slug actually calls and *how* reasoning is
configured, and it does so from a mutable module-level cache fed by the `ai_models`
table. Three things here are silent by design and therefore need pinning:

* an unknown slug falls back to the default writer instead of raising — the post is then persisted
  labelled with a model that did not write it;
* a DB failure is swallowed, so a Celery worker keeps running with an empty registry;
* provider → reasoning routing is a bare `in`-set lookup with no schema behind it.

Every test seeds `_model_configs` directly (via `seed_model_configs`), so nothing in
this file reads the live `ai_models` table — the autouse `_db_access_policy` guard makes
any accidental session a loud failure rather than a silent dev-DB read.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from google.adk.models.lite_llm import LiteLlm

import app.agents.model_config as model_config
from app import edition
from app.agents.shared.constants import FAST_MODEL, FAST_MODEL_EFFORT
from app.agents.slug_compat import _SLUG_MAP, normalize_model_slug


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def seed_model_configs(monkeypatch, configs: dict[str, tuple]) -> None:
    """Write the slug -> (provider, api_name[, reasoning_effort]) registry straight
    into the module cache.

    `_configs_loaded=True` is the flag that stops `_get_config` from reaching for the
    DB, so seeding both is what keeps this domain off the `ai_models` table entirely.
    monkeypatch restores the real module globals afterwards.
    """
    monkeypatch.setattr(
        model_config,
        "_model_configs",
        {
            slug: {
                "provider": row[0],
                "api_name": row[1],
                "reasoning_effort": row[2] if len(row) > 2 else None,
            }
            for slug, row in configs.items()
        },
    )
    monkeypatch.setattr(model_config, "_configs_loaded", True)


def extra_body(model) -> dict | None:
    """LiteLlm stores constructor kwargs it does not declare in `_additional_args`."""
    return getattr(model, "_additional_args", {}).get("extra_body")


class FakeDb:
    """Session double for the two raw-SQL readers in this module.

    `rows` is what `execute(...).fetchall()` returns; `raises` makes `execute` blow up
    the way a dropped connection would. `closed` proves the `finally: db.close()`.
    """

    def __init__(self, rows=(), raises: Exception | None = None):
        self.rows = list(rows)
        self.raises = raises
        self.closed = False
        self.queries: list[str] = []

    def execute(self, statement, *args, **kwargs):
        self.queries.append(str(statement))
        if self.raises is not None:
            raise self.raises
        return SimpleNamespace(fetchall=lambda: self.rows)

    def close(self):
        self.closed = True


def install_session(monkeypatch, *sessions: FakeDb) -> list[FakeDb]:
    """Point `app.database.SessionLocal` at scripted sessions; return the call log.

    Both readers do `from app.database import SessionLocal` *inside* the function, so
    patching the module attribute is enough — and the returned list doubles as the
    "how many times did we hit the DB" spy for the cache tests.
    """
    import app.database as database

    handed_out: list[FakeDb] = []
    queue = list(sessions)

    def _factory():
        db = queue.pop(0) if queue else FakeDb()
        handed_out.append(db)
        return db

    monkeypatch.setattr(database, "SessionLocal", _factory)
    return handed_out


# --------------------------------------------------------------------------- #
# _build_litellm_model
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "provider,api_name,expected",
    [
        # Google is on OpenRouter like everything else since 2026-09-06.
        ("google", "gemini-3-flash", "openrouter/google/gemini-3-flash"),
        # "openrouter" means the vendor path already lives in api_name — prefixing the
        # provider again would produce "openrouter/openrouter/google/...".
        ("openrouter", "google/gemini-3.5-flash", "openrouter/google/gemini-3.5-flash"),
        # Claude runs on the cloud's official Anthropic API, its version dots dashes; with no
        # route before OpenRouter, through OpenRouter.
        ("anthropic", "claude-sonnet-5.6",
         "anthropic/claude-sonnet-5-6" if edition.CLOUD else "openrouter/anthropic/claude-sonnet-5.6"),
    ],
)
def test_build_litellm_model_routes_by_provider(provider, api_name, expected):
    """The string built here IS the upstream endpoint — a wrong prefix is a 404
    at generation time, per writer attempt, with no local symptom."""
    assert model_config._build_litellm_model(provider, api_name) == expected


# --------------------------------------------------------------------------- #
# get_model_for_agent provider routing
# --------------------------------------------------------------------------- #
def test_get_model_for_agent_google_runs_on_openrouter_at_low_effort(monkeypatch):
    """Google is a LiteLlm/OpenRouter row like every other provider — the
    native path is gone, so a bare string here would be an unroutable model. The
    `low` effort is the OpenRouter spelling of the `thinking_level="LOW"` the
    native path used to pass; Gemini 3 cannot think less than that."""
    seed_model_configs(monkeypatch, {"gemini": ("google", "gemini-3-flash")})

    model = model_config.get_model_for_agent("gemini")

    assert isinstance(model, LiteLlm)
    assert model.model == "openrouter/google/gemini-3-flash"
    assert extra_body(model) == {"reasoning": {"effort": "low"}}


@pytest.mark.parametrize("provider", ["openai", "moonshotai"])
def test_get_model_for_agent_disables_reasoning(monkeypatch, provider):
    """These providers bill reasoning tokens by default on OpenRouter. Losing the
    `effort: none` body silently multiplies the cost of every writer/planner call."""
    seed_model_configs(monkeypatch, {"m": (provider, "some-model")})

    model = model_config.get_model_for_agent("m")

    assert isinstance(model, LiteLlm)
    assert extra_body(model) == {"reasoning": {"effort": "none"}}


def test_get_model_for_agent_x_ai_uses_minimal_reasoning(monkeypatch):
    """Grok is the fast assistant default — 'minimal', not 'none', is deliberate
    (fully off degrades its answers), so the two sets must not be conflated."""
    seed_model_configs(monkeypatch, {"grok": ("x-ai", "grok-4")})

    model = model_config.get_model_for_agent("grok")

    assert extra_body(model) == {"reasoning": {"effort": "minimal"}}


def test_get_model_for_agent_default_provider_sends_no_extra_body(monkeypatch):
    """Anthropic is in none of the three reasoning sets, so with no column value
    the request carries no effort at all (the model's own default) — and never
    OpenRouter's `extra_body.reasoning`, which the Anthropic API does not take."""
    seed_model_configs(monkeypatch, {"sonnet": ("anthropic", "claude-sonnet-4")})

    model = model_config.get_model_for_agent("sonnet")

    assert isinstance(model, LiteLlm)
    assert extra_body(model) is None
    assert "reasoning_effort" not in model._additional_args
    assert model.model == ("anthropic/claude-sonnet-4" if edition.CLOUD else "openrouter/anthropic/claude-sonnet-4")


# --------------------------------------------------------------------------- #
# per-model reasoning_effort overrides the provider default
# --------------------------------------------------------------------------- #
def test_db_reasoning_effort_beats_the_provider_default(monkeypatch):
    """A per-model `ai_models.reasoning_effort` must win over the provider set —
    it exists precisely so Luna can run at 'medium' while openai stays 'none'."""
    seed_model_configs(monkeypatch, {"chatgpt": ("openai", "gpt-5.6-luna", "medium")})

    model = model_config.get_model_for_agent("chatgpt")

    assert extra_body(model) == {"reasoning": {"effort": "medium"}}


def test_db_reasoning_effort_applies_to_providers_with_no_default(monkeypatch):
    """A provider outside all three sets (anthropic) normally sends no reasoning
    body; an explicit column value must still be honored there — as litellm's
    `reasoning_effort` on the Anthropic API (thinking adaptive + output_config.effort),
    as OpenRouter's reasoning body on the OpenRouter twin."""
    seed_model_configs(monkeypatch, {"sonnet": ("anthropic", "claude-sonnet-5", "low")})

    model = model_config.get_model_for_agent("sonnet")

    if not edition.CLOUD:  # one OpenRouter route, its reasoning body
        assert model.model == "openrouter/anthropic/claude-sonnet-5"
        assert extra_body(model) == {"reasoning": {"effort": "low"}}
        return
    assert extra_body(model) is None
    assert model._additional_args["reasoning_effort"] == "low"
    twin_model, twin_args = model._openrouter_twin
    assert twin_model == "openrouter/anthropic/claude-sonnet-5"
    assert twin_args["extra_body"] == {"reasoning": {"effort": "low"}}


def test_invalid_reasoning_effort_falls_back_to_provider_default(monkeypatch, caplog):
    """An unrecognized column value must degrade to the provider default with a
    warning — sending it upstream would 400 every writer call for that model."""
    seed_model_configs(monkeypatch, {"chatgpt": ("openai", "gpt-5.6-luna", "maximum")})

    model = model_config.get_model_for_agent("chatgpt")

    assert extra_body(model) == {"reasoning": {"effort": "none"}}
    assert "invalid reasoning_effort" in caplog.text


def test_null_reasoning_effort_keeps_the_lowest_provider_default(monkeypatch):
    """NULL is the documented 'lowest by default': x-ai stays at its 'minimal'
    floor, exactly the pre-column behavior."""
    seed_model_configs(monkeypatch, {"grok": ("x-ai", "grok-4.5", None)})

    model = model_config.get_model_for_agent("grok")

    assert extra_body(model) == {"reasoning": {"effort": "minimal"}}


def test_db_reasoning_effort_beats_the_google_low_floor(monkeypatch):
    """The `google` -> `low` default is a provider floor, not a ceiling: an
    explicit column value must still win, exactly as it does for every other
    provider."""
    seed_model_configs(monkeypatch, {"gemini": ("google", "gemini-3-flash", "medium")})

    assert extra_body(model_config.get_model_for_agent("gemini")) == {
        "reasoning": {"effort": "medium"}
    }


# --------------------------------------------------------------------------- #
# _get_config fallback
# --------------------------------------------------------------------------- #
def test_unknown_slug_silently_falls_back_to_the_default_writer(monkeypatch):
    """Pinning a *silent* fallback. `persist_new_post` records the REQUESTED slug,
    so a retired slug produces posts labelled with a model that never ran. Changing this
    to raise (or to log) must be a deliberate edit, not a drive-by. Seeded via the
    chat default's slug so a default-writer retune doesn't break the pin."""
    from app.services.llm import chat_default, direct_routes

    monkeypatch.setattr(direct_routes, "claude_available", lambda: True)
    seed_model_configs(
        monkeypatch,
        {
            chat_default.CLAUDE_DEFAULT_SLUG: ("openai", "gpt-5.6-luna"),
            "gemini": ("google", "gemini-3-flash"),
        },
    )

    assert model_config._get_config("no-such-slug") == {
        "provider": "openai",
        "api_name": "gpt-5.6-luna",
        "reasoning_effort": None,
    }


def test_unknown_slug_follows_anthropic_availability(monkeypatch):
    """The fallback is the chat default: Sonnet while a key is
    left, Gemini 4 Hydrogen while none is, the first enabled row when neither is enabled."""
    from app.services.llm import direct_routes

    seed_model_configs(
        monkeypatch,
        {
            "gemini": ("google", "gemini-3-flash"),
            "sonnet": ("anthropic", "claude-sonnet-5.6"),
            "chatgpt": ("openai", "gpt-6.3-astra"),
            "gemini-helium": ("google", "gemini-helium"),
            "gemini-hydrogen": ("google", "gemini-4-hydrogen"),
            "luna": ("openai", "gpt-6-luna"),
        },
    )
    monkeypatch.setattr(direct_routes, "claude_available", lambda: True)
    assert model_config._get_config("no-such-slug")["api_name"] == "claude-sonnet-5.6"
    monkeypatch.setattr(direct_routes, "claude_available", lambda: False)
    assert model_config._get_config("no-such-slug")["api_name"] == "gemini-4-hydrogen"

    seed_model_configs(monkeypatch, {"gemini": ("google", "gemini-3-flash")})
    assert model_config._get_config("opus")["api_name"] == "gemini-3-flash"


def test_unknown_slug_with_an_empty_catalogue_raises_naming_it(monkeypatch):
    """With no enabled row the fallback has nothing to fall back to. The message
    names the requested slug — it surfaces in a Celery worker with no request context
    to identify the model from."""
    seed_model_configs(monkeypatch, {})

    with pytest.raises(RuntimeError) as excinfo:
        model_config._get_config("opus")

    assert "opus" in str(excinfo.value)


# --------------------------------------------------------------------------- #
# fast_model
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(edition.CLOUD, reason="the cloud runs Claude on its keys first")
def test_fast_model_is_haiku_through_openrouter_at_low_effort():
    """With no direct route, every planner's Claude Haiku is Claude through OpenRouter at
    `FAST_MODEL_EFFORT` — never another model."""
    model = model_config.fast_model()

    assert isinstance(model, LiteLlm)
    assert FAST_MODEL == "anthropic/claude-haiku-5-5"
    assert model.model == "openrouter/anthropic/claude-haiku-5.5"
    assert extra_body(model) == {"reasoning": {"effort": FAST_MODEL_EFFORT}}
    assert model._openrouter_twin is None
    assert [r.model for r in model.routes()] == ["openrouter/anthropic/claude-haiku-5.5"]
    assert model._additional_args["timeout"] == model_config.FAST_TIMEOUT_S
    assert model._additional_args["cache_control_injection_points"]


@pytest.mark.skipif(not edition.CLOUD, reason="the Anthropic key route is the cloud's")
def test_fast_model_is_haiku_on_the_anthropic_api_at_low_effort():
    """Every planner is built from this. `FAST_MODEL` reaches the ADK as a
    LiteLlm on the Anthropic API, at `FAST_MODEL_EFFORT`, with
    no OpenRouter reasoning body on the key route. A system-chosen model: its
    OpenRouter twin is GPT-6 Luna at the same effort, never Claude."""
    model = model_config.fast_model()

    assert isinstance(model, LiteLlm)
    assert model.model == FAST_MODEL == "anthropic/claude-haiku-5-5"
    assert model._additional_args["reasoning_effort"] == FAST_MODEL_EFFORT == "low"
    assert extra_body(model) is None
    twin_model, twin_args = model._openrouter_twin
    assert twin_model == "openrouter/openai/gpt-6-luna"
    assert twin_args["extra_body"] == {"reasoning": {"effort": "low"}}
    # OpenAI caches on its own: no prefix-cache mark on the twin.
    assert "cache_control_injection_points" not in twin_args


@pytest.mark.parametrize("keys_left", [True, False])
def test_the_chat_agent_model_is_helium_at_medium_with_no_fallback(monkeypatch, keys_left):
    """The chat's background work (the router, the memory summary) runs on one Gemini
    at medium "…" — one OpenRouter route whether or not an
    Anthropic key is live, no twin and no failover row."""
    from app.services.llm import direct_routes

    monkeypatch.setattr(direct_routes, "keys", lambda: [SimpleNamespace(id="k2", value="s")] if keys_left else [])
    model = model_config.chat_agent_model()
    assert [r.model for r in model.routes()] == ["openrouter/google/gemini-helium"]
    assert model._additional_args["extra_body"] == {"reasoning": {"effort": "medium"}}
    assert model._failover_enabled is False


def test_the_session_model_is_stored_with_whether_the_user_picked_it(monkeypatch):
    """`picked` travels from the client's model option into session state; a slug
    coerced to the fallback, and a client that sends no flag, are the system's."""
    from app.schemas.session import ModelOption
    from app.services.llm import direct_routes
    from app.services.sessions import modes

    monkeypatch.setattr(modes, "_enabled_model_rows", lambda db: [("sonnet", "anthropic"), ("chatgpt", "openai")])
    monkeypatch.setattr(direct_routes, "claude_available", lambda: True)
    resolve = lambda option: modes._resolve_model_state(None, option)  # noqa: E731

    assert resolve(ModelOption(slug="sonnet", name="Sonnet", picked=True))["picked"] is True
    assert resolve(ModelOption(slug="sonnet", name="Sonnet"))["picked"] is False
    assert ModelOption.model_validate({"slug": "sonnet", "name": "Sonnet"}).picked is False


def _resolve_with(monkeypatch, *, available: bool):
    """`_resolve_model_state` over sonnet (Claude), chatgpt and luna, with the keys
    available or not; the default row's name read from a stub db."""
    from types import SimpleNamespace

    from app.services.llm import direct_routes
    from app.services.sessions import modes

    rows = [("sonnet", "anthropic"), ("chatgpt", "openai"), ("gemini-helium", "google"), ("gemini-hydrogen", "google"),
            ("luna", "openai")]
    names = {"sonnet": "Claude Sonnet 5.6", "chatgpt": "ChatGPT 6.3 Astra", "gemini-helium": "Gemini Helium",
             "gemini-hydrogen": "Gemini 4 Hydrogen", "luna": "GPT-6 Luna"}
    monkeypatch.setattr(modes, "_enabled_model_rows", lambda db: rows)
    monkeypatch.setattr(direct_routes, "claude_available", lambda: available)
    asked: list = []

    class _Db:
        def query(self, column):
            def _filter(clause):
                asked.append(clause.right.value)
                return SimpleNamespace(scalar=lambda: names[clause.right.value])
            return SimpleNamespace(filter=_filter)

    db = _Db()

    def resolve(option):
        return modes._resolve_model_state(db, option)

    resolve.db = db
    return resolve


def test_an_unpicked_claude_model_turns_to_hydrogen_while_no_key_is_left(monkeypatch):
    """The default is Gemini 4 Hydrogen while the keys are spent; the chip names it."""
    from app.schemas.session import ModelOption

    resolve = _resolve_with(monkeypatch, available=False)

    hydrogen = {"slug": "gemini-hydrogen", "name": "Gemini 4 Hydrogen", "picked": False}
    assert resolve(ModelOption(slug="sonnet", name="Claude Sonnet 5.6")) == hydrogen
    # A pick stays the user's: Claude through OpenRouter.
    assert resolve(ModelOption(slug="sonnet", name="Claude Sonnet 5.6", picked=True)) == {
        "slug": "sonnet", "name": "Claude Sonnet 5.6", "picked": True,
    }
    # The default itself stays; an unpicked Helium or ChatGPT (the defaults before it) or Luna (the
    # twin's row, the default) is the system's and turns to it; a picked one stays.
    assert resolve(ModelOption(slug="gemini-hydrogen", name="Gemini 4 Hydrogen")) == hydrogen
    assert resolve(ModelOption(slug="gemini-helium", name="Gemini Helium")) == hydrogen
    assert resolve(ModelOption(slug="gemini-helium", name="Gemini Helium", picked=True))["slug"] == "gemini-helium"
    assert resolve(ModelOption(slug="chatgpt", name="ChatGPT 6.3 Astra")) == hydrogen
    if edition.CLOUD:
        assert resolve(ModelOption(slug="luna", name="GPT-6 Luna")) == hydrogen
    assert resolve(ModelOption(slug="luna", name="GPT-6 Luna", picked=True))["slug"] == "luna"


def test_a_turn_sent_with_no_model_takes_the_default_unless_the_chat_has_a_pick(monkeypatch):
    """The API, an AI app and a feed send none: the gate, the agents and the bill then read one model."""
    from app.services.sessions import modes

    resolve = _resolve_with(monkeypatch, available=False)
    db = resolve.db
    hydrogen = {"slug": "gemini-hydrogen", "name": "Gemini 4 Hydrogen", "picked": False}
    assert modes.turn_model_state(db, None) == hydrogen
    assert modes.turn_model_state(db, {"slug": "sonnet", "name": "Claude Sonnet 5.6"}) == hydrogen
    assert modes.turn_model_state(db, hydrogen) is None
    assert modes.turn_model_state(db, {"slug": "sonnet", "name": "Claude Sonnet 5.6", "picked": True}) is None


def test_an_unpicked_system_row_turns_back_to_sonnet_once_a_key_is_back(monkeypatch):
    from app.schemas.session import ModelOption

    resolve = _resolve_with(monkeypatch, available=True)

    sonnet = {"slug": "sonnet", "name": "Claude Sonnet 5.6", "picked": False}
    assert resolve(ModelOption(slug="chatgpt", name="ChatGPT 6.3 Astra")) == sonnet
    if edition.CLOUD:
        assert resolve(ModelOption(slug="luna", name="GPT-6 Luna")) == sonnet
    assert resolve(ModelOption(slug="chatgpt", name="ChatGPT 6.3 Astra", picked=True))["slug"] == "chatgpt"
    assert resolve(ModelOption(slug="luna", name="GPT-6 Luna", picked=True))["slug"] == "luna"
    assert resolve(ModelOption(slug="sonnet", name="Claude Sonnet 5.6"))["slug"] == "sonnet"


def test_a_disabled_slug_falls_back_to_the_current_default(monkeypatch):
    from app.schemas.session import ModelOption

    assert _resolve_with(monkeypatch, available=False)(ModelOption(slug="opus", name="Opus"))["slug"] == "gemini-hydrogen"
    assert _resolve_with(monkeypatch, available=True)(ModelOption(slug="opus", name="Opus"))["slug"] == "sonnet"


def test_a_stored_model_reads_as_picked_only_with_the_flag():
    """Every session before the flag stored a bare slug: the system's choice."""
    from app.agents.slug_compat import picked_model_slug
    from app.services.sessions.state import get_model_option_from_state

    assert picked_model_slug({"models": {"slug": "sonnet", "name": "S"}}) is None
    assert picked_model_slug({"models": {"slug": "sonnet", "name": "S", "picked": True}}) == "sonnet"
    assert picked_model_slug({"models": None}) is None
    assert get_model_option_from_state({"models": {"slug": "sonnet", "name": "S"}}).picked is False
    assert get_model_option_from_state({"models": {"slug": "sonnet", "name": "S", "picked": True}}).picked is True


def test_fast_model_of_a_non_anthropic_string_runs_as_given():
    """The router keeps Gemini Flash on OpenRouter: no effort, no twin."""
    model = model_config.fast_model("openrouter/google/gemini-3.5-flash")

    assert model.model == "openrouter/google/gemini-3.5-flash"
    assert "reasoning_effort" not in model._additional_args
    assert model._openrouter_twin is None


# --------------------------------------------------------------------------- #
# Claude rows (the cloud's key route: test_graph_model_config_cloud)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("effort", ["none", "minimal"])
def test_an_effort_claude_cannot_take_is_not_sent(monkeypatch, effort):
    """Claude 5.5 cannot turn thinking off: 'none'/'minimal' would 400."""
    seed_model_configs(monkeypatch, {"sonnet": ("anthropic", "claude-sonnet-5.6", effort)})

    model = model_config.get_model_for_agent("sonnet")

    assert "reasoning_effort" not in model._additional_args


def test_failover_excludes_both_routes_of_the_primary_claude_model(monkeypatch):
    seed_model_configs(monkeypatch, {
        "sonnet": ("anthropic", "claude-sonnet-5.6"),
        "gemini-hydrogen": ("google", "gemini-4-hydrogen"),
    })
    monkeypatch.setattr(model_config.random, "shuffle", lambda slugs: None)

    primaries = ("anthropic/claude-sonnet-5-6",) if edition.CLOUD else ()
    for primary in (*primaries, "openrouter/anthropic/claude-sonnet-5.6"):
        assert [b.model for b in model_config.failover_models(primary)] == [
            "openrouter/google/gemini-4-hydrogen"
        ]


def test_failover_models_only_use_enabled_distinct_model_ids(monkeypatch):
    # The cache contains only enabled ai_models rows. A disabled sonnet row is
    # absent, and a second slug pointing at Gemini must not repeat that model.
    seed_model_configs(monkeypatch, {
        "gemini-hydrogen": ("google", "gemini-4-hydrogen"),
        "terra": ("google", "gemini-4-hydrogen"),
    })
    monkeypatch.setattr(model_config.random, "shuffle", lambda slugs: None)

    backups = model_config.failover_models("openrouter/x-ai/grok-4.7")

    assert [model.model for model in backups] == ["openrouter/google/gemini-4-hydrogen"]


# --------------------------------------------------------------------------- #
# cache lifecycle
# --------------------------------------------------------------------------- #
def test_configs_are_cached_until_reset(monkeypatch):
    """The cache is what keeps a per-post writer fan-out from issuing one DB query
    per attempt; `reset_model_configs` (called by the admin model editor) is what makes
    a newly enabled model visible without a redeploy. Both halves in one test."""
    monkeypatch.setattr(model_config, "_model_configs", {})
    monkeypatch.setattr(model_config, "_configs_loaded", False)
    rows = [("sonnet", "anthropic", "claude-sonnet-4", None, "Sonnet")]
    sessions = install_session(monkeypatch, FakeDb(rows), FakeDb(rows))

    model_config._get_config("sonnet")
    model_config._get_config("sonnet")
    assert len(sessions) == 1, "second lookup must be served from the cache"

    model_config.reset_model_configs()
    model_config._get_config("sonnet")

    assert len(sessions) == 2
    assert all(db.closed for db in sessions)


# --------------------------------------------------------------------------- #
# get_active_model_slugs
# --------------------------------------------------------------------------- #
def test_active_model_slugs_returns_db_order(monkeypatch):
    """U152 (happy path): the admin model picker and the multi-model generation fan-out
    both render this list, so the DB ordering must survive the read unchanged."""
    sessions = install_session(monkeypatch, FakeDb([("sonnet",), ("gemini",), ("grok",)]))

    assert model_config.get_active_model_slugs() == ["sonnet", "gemini", "grok"]
    assert sessions[0].closed


def test_active_model_slugs_swallows_db_failure(monkeypatch):
    """This runs inside request handlers and Celery tasks. Propagating would turn a
    transient DB blip into a 500 on the model picker; leaking the session would hold a
    pool connection for the life of the worker."""
    sessions = install_session(monkeypatch, FakeDb(raises=RuntimeError("connection lost")))

    assert model_config.get_active_model_slugs() == []
    assert sessions[0].closed is True


# --------------------------------------------------------------------------- #
# _load_configs_from_db failure leaves the cache retryable
# --------------------------------------------------------------------------- #
def test_failed_load_leaves_configs_unloaded_so_next_call_retries(monkeypatch):
    """`_configs_loaded` is the retry latch. If a failed load set it anyway, one
    startup-time DB blip would leave every agent resolving through the `sonnet`
    fallback — or raising RuntimeError — until the process was restarted."""
    monkeypatch.setattr(model_config, "_model_configs", {})
    monkeypatch.setattr(model_config, "_configs_loaded", False)
    sessions = install_session(
        monkeypatch,
        FakeDb(raises=RuntimeError("connection lost")),
        FakeDb([("sonnet", "anthropic", "claude-sonnet-4", None, "Sonnet")]),
    )

    model_config._load_configs_from_db()
    assert model_config._configs_loaded is False
    assert sessions[0].closed is True

    # The retry actually happens on the next resolution, and it populates the cache.
    assert model_config._get_config("sonnet")["api_name"] == "claude-sonnet-4"
    assert len(sessions) == 2
    assert model_config._configs_loaded is True


# --------------------------------------------------------------------------- #
# the registry read is the last gate on a deliberately disabled model
# --------------------------------------------------------------------------- #
def test_registry_load_excludes_disabled_models(monkeypatch):
    """`is_disabled` rows must never enter the cache.

    The slug driving `get_model_for_agent` can arrive from session state written
    before the route-level pin existed, or from a model an admin switched off
    afterwards — neither re-enters `_resolve_model_state`. Without this filter the
    withdrawn Opus tier stays fully reachable and bills at Opus rates for the same
    single chat credit.
    """
    monkeypatch.setattr(model_config, "_model_configs", {})
    monkeypatch.setattr(model_config, "_configs_loaded", False)
    sessions = install_session(
        monkeypatch, FakeDb([("sonnet", "anthropic", "claude-sonnet-5", None, "Sonnet")])
    )

    model_config._load_configs_from_db()

    sql = " ".join(sessions[0].queries[0].split()).lower()
    assert "is_disabled = false" in sql, sql


class FakeAiModelsDb(FakeDb):
    """A `FakeDb` that behaves like the real `ai_models` table.

    It holds a disabled row and only withholds it when the SQL actually asks it
    to — so the test below fails for the real reason (the query does not exclude
    disabled models) rather than because the fixture chose not to hand it over.
    """

    _TABLE = [
        # (slug, provider, api_name, reasoning_effort, is_disabled)
        ("chatgpt", "openai", "gpt-5.6-luna", None, False),
        ("sonnet", "anthropic", "claude-sonnet-5", None, False),  # the chat default
        ("opus", "anthropic", "claude-opus-4.6", None, True),  # withdrawn from the UI
    ]

    def __init__(self):
        super().__init__()

    def execute(self, statement, *args, **kwargs):
        sql = " ".join(str(statement).split()).lower()
        self.queries.append(str(statement))
        excludes_disabled = "is_disabled = false" in sql
        rows = [
            row[:4] + (row[0],)  # the name column
            for row in self._TABLE
            if not (excludes_disabled and row[4])
        ]
        return SimpleNamespace(fetchall=lambda: rows)


def test_disabled_slug_resolves_to_the_default_writer(monkeypatch):
    """A stale `opus` in session state degrades to the default writer, it
    does not run Opus.

    This is the path the route-level pin (`_resolve_model_state`) cannot reach:
    a session whose stored `models.slug` predates that pin, or a model an admin
    disabled afterwards, never re-enters validation — every later turn resolves
    the slug straight through this cache.
    """
    from app.services.llm import direct_routes

    monkeypatch.setattr(direct_routes, "claude_available", lambda: True)
    monkeypatch.setattr(model_config, "_model_configs", {})
    monkeypatch.setattr(model_config, "_configs_loaded", False)
    install_session(monkeypatch, FakeAiModelsDb())

    assert model_config._get_config("opus")["api_name"] == "claude-sonnet-5"
    assert "opus" not in model_config._model_configs


# --------------------------------------------------------------------------- #
# slug_compat
# --------------------------------------------------------------------------- #
#: The legacy slugs that live in already-persisted session state and `posts[].model`.
#: Hardcoded ON PURPOSE: parametrizing over `_SLUG_MAP` itself cannot detect a deleted
#: entry (the case disappears with the row), which is exactly the regression that
#: relabels every old post as `sonnet`. Adding a model may add a line here; removing
#: one must be a deliberate decision to break old sessions.
LEGACY_SLUG_CONTRACT = {
    "opus-4-5": "opus",
    "opus-4-6": "opus",
    "chatgpt-5-2": "chatgpt",
    "gpt-5.2-chat": "chatgpt",
    "chatgpt-5-4": "chatgpt",
    "gpt-5.4-chat": "chatgpt",
    "gpt-5.6-luna": "chatgpt",
    "gemini-3-pro": "gemini-pro",
    "kimi-k2": "kimi-k",
    "kimi-k2-5": "kimi-k",
    "grok-4-1": "grok",
    "grok-4": "grok",
    "grok-4-20-beta": "grok",
    "grok-4-3": "grok",
    "grok-4-5": "grok",
}


@pytest.mark.parametrize("legacy,family", sorted(LEGACY_SLUG_CONTRACT.items()))
def test_every_legacy_slug_maps_to_its_family(legacy, family):
    """Old sessions and old `posts[].model` values still carry versioned slugs.
    An entry dropped from the map makes `_get_config` fall back to sonnet, so the post
    is relabelled with a model that never wrote it — silently, on read."""
    assert normalize_model_slug(legacy) == family


@pytest.mark.parametrize("passthrough", ["opus", "sonnet", "unknown-model", ""])
def test_unmapped_slugs_pass_through_unchanged(passthrough):
    """Family slugs and anything unrecognised must survive untouched — this runs
    on every read boundary, including slugs that were never in the map."""
    assert normalize_model_slug(passthrough) == passthrough


def test_none_slug_stays_none():
    """`posts[].model` is nullable; a reader's `or 'unknown'` downstream only works
    if None is preserved rather than stringified."""
    assert normalize_model_slug(None) is None


@pytest.mark.parametrize("legacy", sorted(_SLUG_MAP))
def test_normalization_is_idempotent(legacy):
    """Normalization is applied at several read boundaries in sequence, so a map
    whose value is itself a key (a chained rename) would resolve differently depending
    on how many times it was applied."""
    once = normalize_model_slug(legacy)
    assert normalize_model_slug(once) == once
