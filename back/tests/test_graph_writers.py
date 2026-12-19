"""Graph pipeline writers: naming, provider-shaped construction, the per-attempt
isolation contract, and tolerant output parsing.

``run_writer_attempt`` is the single seam every parallel writer run goes through.
Its ``run_id == override_isolation_scope`` contract is the *only* thing stopping
concurrent briefs from being visible to each other — a drift there produces
duplicate/blended posts with no exception, no log line, and no other failing
test. Those cases (U159, and the concurrent fan-out that a sequential test cannot
prove) are the point of this file.

``parse_writer_output`` is the other half: it decides which real-world model
misbehaviours (fenced JSON, JSON buried in prose, a bare prose reply) are
recoverable and which cost the user an attempt. Tightening it silently would
start failing turns that work today.
"""

import asyncio
import logging

import pytest
from google.adk.models.lite_llm import LiteLlm

from app.agents.graph.pipeline import writers
from app.agents.graph.pipeline.schemas import WriterOutput
from app.agents.graph.pipeline.writers import (
    WRITER_TIMEOUT_SECONDS,
    _writer_name,
    create_graph_writer,
    parse_writer_output,
    run_writer_attempt,
)
from app.agents.graph.workflow import is_internal_graph_author
from app import edition
from app.services.llm.openrouter import openrouter_claude_id
from tests.factories.graph_wiring import api_name_for, seed_model_configs
from tests.support.fakes.graph import FakeCtx

GOOGLE_SLUG = "gemini-3.5-flash"
OPENROUTER_SLUG = "sonnet"


@pytest.fixture
def pinned_models(monkeypatch):
    """One google-provider slug and one OpenRouter slug, with no DB behind them."""
    return seed_model_configs(
        monkeypatch, {GOOGLE_SLUG: "google", OPENROUTER_SLUG: "anthropic"}
    )


# --------------------------------------------------------------------------- #
# writer naming
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "slug, expected",
    [
        ("gemini-3.5-flash", "writer_gemini_3_5_flash"),
        ("sonnet", "writer_sonnet"),
    ],
)
def test_writer_name_is_slug_safe_and_classifies_as_internal(slug, expected):
    """The writer name is load-bearing twice over: product analytics resolves the model from
    it, and the FE event filter hides writer JSON from chat via the ``writer_``
    prefix. A naming change that keeps dots/dashes would surface raw writer JSON
    as a chat bubble."""
    assert _writer_name(slug) == expected
    assert is_internal_graph_author(expected)


# --------------------------------------------------------------------------- #
# construction, one path for every provider
# --------------------------------------------------------------------------- #
def test_google_writer_uses_the_same_json_contract_as_every_other(pinned_models):
    """A google slug is a LiteLlm/OpenRouter writer like any other since
    2026-09-06 — no ``output_schema``, no ``generate_content_config``, the JSON
    contract in the instruction. A writer that raised on a malformed reply
    (which is what ``output_schema`` does) would lose a post the tolerant parser
    can still rescue."""
    agent = create_graph_writer(GOOGLE_SLUG)

    assert agent.name == "writer_gemini_3_5_flash"
    assert isinstance(agent.model, LiteLlm)
    assert agent.model.model == f"openrouter/google/{api_name_for(GOOGLE_SLUG)}"
    assert agent.mode == "single_turn"
    assert agent.output_schema is None
    assert agent.generate_content_config is None
    assert agent.instruction is writers.WRITER_CORE
    assert agent.timeout == WRITER_TIMEOUT_SECONDS == 120.0


def test_openrouter_writer_uses_the_json_contract(pinned_models):
    """The same contract from the other provider, so the pair pins that
    there is ONE writer path — and the 120s bound must still apply, or a hung
    call rides out the whole Celery soft limit."""
    agent = create_graph_writer(OPENROUTER_SLUG)

    assert agent.name == "writer_sonnet"
    assert isinstance(agent.model, LiteLlm)
    # An anthropic row runs on a route before OpenRouter where the edition has one
    # (``direct_routes.claude_model``), else on OpenRouter.
    api_name = api_name_for(OPENROUTER_SLUG)
    assert agent.model.model == (
        "anthropic/" + api_name.replace(".", "-") if edition.CLOUD
        else "openrouter/" + openrouter_claude_id(api_name))
    assert agent.output_schema is None
    assert agent.generate_content_config is None
    assert agent.instruction is writers.WRITER_CORE
    assert agent.timeout == WRITER_TIMEOUT_SECONDS == 120.0


@pytest.mark.parametrize("slug", [GOOGLE_SLUG, OPENROUTER_SLUG])
def test_writers_have_no_tools_and_no_node_level_retry(slug, pinned_models):
    """Two omissions that are contracts, not oversights.

    A tool on a writer would let it call ``get_my_posts``/``web_search`` from
    inside a run that is deliberately scoped to one brief — the tool result would
    be appended under that attempt's isolation scope and the "one model, one run,
    one post" invariant is gone. And retry is owned by the fan-out loops, which
    count attempts, feed the failure reason back into the next brief, and cap
    spend; a ``retry_config`` here would silently double every attempt they
    budgeted for, with no feedback and no visible failure."""
    agent = create_graph_writer(slug)

    assert list(agent.tools or []) == []
    assert agent.retry_config is None


# --------------------------------------------------------------------------- #
# the per-attempt isolation contract
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_run_writer_attempt_scopes_the_run_to_its_own_run_id(pinned_models):
    """THE contract: ``run_id`` doubles as ``override_isolation_scope``.

    The scope is what makes each attempt's crafted brief invisible to every other
    attempt. If the two ever diverge, parallel writers read each other's briefs
    and the only symptom is duplicate-ish posts — timing dependent, unlogged, and
    invisible to every other test in the suite."""
    ctx = FakeCtx({}, responses=['{"text": "hello world", "parts": null}'])

    out = await run_writer_attempt(ctx, OPENROUTER_SLUG, "THE BRIEF", "post3-try2")

    assert out == WriterOutput(text="hello world", parts=None)
    assert len(ctx.run_calls) == 1
    call = ctx.run_calls[0]
    assert call["run_id"] == "post3-try2"
    assert call["scope"] == call["run_id"]
    assert call["node_input"] == "THE BRIEF"
    assert call["node"].name == "writer_sonnet"


@pytest.mark.asyncio
async def test_only_a_brief_only_attempt_strips_the_users_message(pinned_models):
    """Edit ops pass ``brief_only``; a create attempt with no
    turn message on its ctx keeps ADK's default request (with one, the message
    leads it: test_adk_multi_turn_contract)."""
    ctx = FakeCtx({}, responses=['{"text": "hello world", "parts": null}'])
    await run_writer_attempt(ctx, OPENROUTER_SLUG, "THE BRIEF", "post0-try1")
    await run_writer_attempt(ctx, OPENROUTER_SLUG, "THE BRIEF", "edit0-try1", brief_only=True)
    create, edit = (c["node"] for c in ctx.run_calls)
    assert create.before_model_callback is None
    assert edit.before_model_callback is not None


@pytest.mark.asyncio
async def test_concurrent_attempts_never_share_an_isolation_scope(pinned_models):
    """Three attempts running under one ``asyncio.gather`` (how the create/edit
    fan-outs actually run) each keep their own scope, and each brief stays paired
    with its own run_id. A sequential test cannot prove this — a shared or
    last-writer-wins scope only shows up once the runs interleave."""
    seen: list[tuple[str, str, str]] = []

    async def _record(node, node_input, *, run_id, override_isolation_scope, **_kw):
        await asyncio.sleep(0)  # force the three coroutines to interleave
        seen.append((node_input, run_id, override_isolation_scope))
        return '{"text": "%s", "parts": null}' % run_id

    ctx = FakeCtx({}, run_node=_record)
    outs = await asyncio.gather(
        *[
            run_writer_attempt(ctx, OPENROUTER_SLUG, f"brief-{i}", f"post{i}-try1")
            for i in range(3)
        ]
    )

    assert [o.text for o in outs] == ["post0-try1", "post1-try1", "post2-try1"]
    assert len({run_id for _, run_id, _ in seen}) == 3
    for brief, run_id, scope in seen:
        assert scope == run_id, f"{run_id} leaked scope {scope!r}"
        # brief-<i> must have travelled with post<i>-try1 and nothing else.
        assert run_id == f"post{brief.rsplit('-', 1)[1]}-try1"


@pytest.mark.asyncio
async def test_an_unparseable_reply_returns_none_rather_than_raising(pinned_models):
    """The parse seam has to live INSIDE this helper, not in each caller.

    Both fan-out loops treat ``None`` as "this attempt failed, retry with
    feedback" and treat an exception as "the provider died". If the raw node
    output leaked out unparsed, the create loop would persist the model's
    apology text as a post; if it raised instead, one malformed reply would
    abort a whole multi-post run."""
    # Truncated JSON — what a max-tokens cutoff actually looks like.
    ctx = FakeCtx({}, responses=['{"text": "half a po'])

    assert await run_writer_attempt(ctx, OPENROUTER_SLUG, "brief", "post0-try1") is None
    assert len(ctx.run_calls) == 1  # no internal retry: the caller owns that


@pytest.mark.asyncio
async def test_provider_exception_propagates_unchanged(pinned_models):
    """The fan-out loops own retry/exhaustion/feedback policy and each branch's
    policy differs, so this helper must not swallow, wrap, or translate a
    provider failure."""
    boom = RuntimeError("provider 503 upstream")
    ctx = FakeCtx({}, responses=[boom])

    with pytest.raises(RuntimeError) as exc:
        await run_writer_attempt(ctx, OPENROUTER_SLUG, "brief", "post0-try1")

    assert exc.value is boom


# --------------------------------------------------------------------------- #
# tolerant output parsing
# --------------------------------------------------------------------------- #
def test_parse_writer_output_passes_a_writer_output_through():
    """Google-provider runs already return the schema instance; re-validating it
    would be wasted work and a second chance to reject a valid post."""
    out = WriterOutput(text="already parsed", parts=None)
    assert parse_writer_output(out) is out


@pytest.mark.parametrize(
    "raw, why",
    [
        ({"parts": ["a", "b"]}, "dict missing the required text field"),
        ({"text": 5}, "text must be a string, not an int"),
        ("", "empty reply"),
        (123, "non-str/dict/None scalar"),
        (None, "no reply at all"),
    ],
)
def test_parse_writer_output_rejects_unusable_replies(raw, why):
    """Each of these must cost an attempt (None -> retry), not persist a post.
    A silent coercion here would publish a post the model never wrote."""
    assert parse_writer_output(raw) is None, why


def test_parse_writer_output_accepts_a_plain_dict():
    got = parse_writer_output({"text": "part 1", "parts": ["part 1", "part 2"]})
    assert got == WriterOutput(text="part 1", parts=["part 1", "part 2"])


def test_parse_writer_output_strips_markdown_fences():
    """Models that ignore 'no markdown fences' are common enough that a fenced
    reply must not cost the user a retry."""
    raw = '```json\n{"text": "fenced post", "parts": null}\n```'
    assert parse_writer_output(raw) == WriterOutput(text="fenced post", parts=None)


def test_parse_writer_output_digs_json_out_of_prose():
    raw = 'Sure! Here you go: {"text": "buried post", "parts": null} Hope that helps.'
    assert parse_writer_output(raw) == WriterOutput(text="buried post", parts=None)


def test_parse_writer_output_skips_earlier_prose_braces():
    raw = 'Plan: use {name} placeholders.\n{"text": "Real post", "parts": null}'
    assert parse_writer_output(raw) == WriterOutput(text="Real post", parts=None)


@pytest.mark.parametrize("raw", [
    'Перевірте: без звуку все зрозуміло?","parts":null}',
    'text": "Пост", "parts": null}',
    'A post body","parts":["a","b"]}',
    'Post body"}',
    'Post body\\"}',
])
def test_parse_writer_output_rejects_json_contract_fragments_in_prose(raw):
    assert parse_writer_output(raw) is None


def test_parse_writer_output_keeps_valid_json_with_literal_closing_quote_brace():
    raw = '{"text": "Post body\\\"}", "parts": null}'
    assert parse_writer_output(raw) == WriterOutput(text='Post body"}', parts=None)


@pytest.mark.parametrize("raw", [
    {"text": 'Post body","parts":null}', "parts": None},
    WriterOutput(text='Post body","parts":null}', parts=None),
    {"text": '{"text":"nested","parts":null}', "parts": None},
    {"text": '{"text": "Hello world', "parts": None},
])
def test_parse_writer_output_rejects_structured_contract_fragment(raw):
    assert parse_writer_output(raw) is None


def test_parse_writer_output_retries_malformed_outer_wrapper_with_inner_object():
    raw = '{"text": "Use {"text": "hi"} in your API", "parts": null}'
    assert parse_writer_output(raw) is None


def test_parse_writer_output_rejects_clipped_wrapper_around_complete_example():
    assert parse_writer_output('Use {"text": "hi"} in your API","parts":null}') is None


def test_parse_writer_output_keeps_plain_copy_with_embedded_api_example():
    raw = 'Our API takes {"text": "hi"} and returns an id.'
    assert parse_writer_output(raw) == WriterOutput(text=raw, parts=None)


def test_parse_writer_output_accepts_leading_contract_with_extra_chatter():
    raw = '{"text": "Post", "parts": null}\n\nLet me know if you want changes.'
    assert parse_writer_output(raw) == WriterOutput(text="Post", parts=None)


def test_parse_writer_output_accepts_inline_full_contract_as_answer():
    raw = 'Sure, here it is {"text": "Post", "parts": null} enjoy'
    assert parse_writer_output(raw) == WriterOutput(text="Post", parts=None)


@pytest.mark.parametrize("body", [
    'Use {"text": "hi"} as the API payload.',
    'The literal line is "parts": ["one", "two"].',
    'const user = {name: "Bob"}',
    'Post body"}',
    'Our API accepts {"text": "hi", "parts": null}',
    '{"text": "hi"} is the whole request body our API needs.',
])
def test_parse_writer_output_keeps_legitimate_structured_copy(body):
    assert parse_writer_output(WriterOutput(text=body, parts=None)) == WriterOutput(
        text=body, parts=None,
    )


@pytest.mark.parametrize("body", [
    'text": "Hello world',
    'Use {name}","parts": null',
])
def test_parse_writer_output_rejects_additional_clipped_wrapper_edges(body):
    assert parse_writer_output(WriterOutput(text=body, parts=None)) is None


@pytest.mark.parametrize("raw", [
    'Ship it {fast} and {right}.',
    'Знижка 20% {лише сьогодні}',
])
def test_parse_writer_output_keeps_plain_prose_with_braces(raw):
    assert parse_writer_output(raw) == WriterOutput(text=raw, parts=None)


@pytest.mark.parametrize("raw", [
    'const user = {name: "Bob"}',
    'Use the placeholder {"name"}',
])
def test_plain_prose_keeps_balanced_code_literal(raw):
    assert parse_writer_output(raw) == WriterOutput(text=raw, parts=None)


def test_plain_prose_reply_is_accepted_as_the_post_itself(caplog):
    """Some OpenRouter models ignore the JSON contract entirely. Treating that
    reply as the post is a deliberate rescue, and it logs — pin both, because
    silently dropping the rescue would fail turns that succeed today."""
    with caplog.at_level(logging.WARNING, logger="app.agents.graph.pipeline.writers"):
        got = parse_writer_output("  Just a normal sentence about shipping.  ")

    assert got == WriterOutput(text="Just a normal sentence about shipping.", parts=None)
    assert "non-JSON writer reply accepted as plain text post" in caplog.text


def test_prose_that_looks_like_json_but_is_broken_is_rejected():
    """A reply starting with '{' is a failed JSON attempt, not prose — accepting
    it as post text would publish a fragment of the model's own JSON."""
    assert parse_writer_output('{"text": "unterminated') is None


def test_a_bare_json_array_reply_is_not_published_as_post_text():
    """A JSON array reply is a failed JSON attempt, exactly like a bare '{'.

    Today it is accepted: ``parse_writer_output('["part 1", "part 2"]')``
    returns ``WriterOutput(text='["part 1", "part 2"]')``, which the create
    dispatch persists verbatim — the user gets a post whose body is raw JSON.
    Returning None would cost one attempt and retry, which is the behaviour the
    '{' case already gets."""
    assert parse_writer_output('["part 1", "part 2"]') is None


def test_an_empty_post_body_survives_the_parser_on_purpose():
    """The parser is NOT the empty-content gate — dispatch is.

    ``{"text": ""}`` is schema-valid, so it parses. ``dispatch._validate``
    strips and classifies it as the ``"empty"`` exhaustion reason, which is what
    produces the user-facing "kept returning empty content" message. Making the
    parser reject it here would collapse that reason into the generic
    invalid-JSON one and the user would be told the wrong story."""
    assert parse_writer_output('{"text": ""}') == WriterOutput(text="", parts=None)


def test_an_asked_for_image_is_no_shortfall():
    """"write a post … and make three images" put "this output can only provide the
    post text, so no images are included" in the reply — code draws the images."""
    from app.agents.graph.pipeline.writers import writer_instruction

    assert ("an image or video the user asked for (code makes and attaches those"
            in " ".join(writer_instruction("create").split()))
