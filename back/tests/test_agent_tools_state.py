"""Web-search tool wrapper and the state keys it owns.


Two things are pinned here, and both are invisible to the type system.

**Money.** This tool spends on every call — Exa (~$0.005/search +
$0.001/result) and a Gemini summarization pass. The only thing standing in front of that spend is a plain ``if`` in
the wrapper (``_enrichment_allowed``, "no results -> don't summarize", "no API
key -> don't call Exa"). Asserting the *absence* of the call is the
only way a deleted guard shows up as a failing test rather than a bill.

**The ``_kb_sources`` producer contract.** ``_web_search_result``,
``_web_search_sources``, ``external_apis``, ``_kb_sources`` and ``_kb_sources_ts``
(historical names) are bare strings shared with the graph nodes, ``agent_runner``
(the API credit surcharge) and ``routes/sessions.py`` (the per-message Sources
pill, via ``_to_kb_refs`` — which silently drops any entry with a falsy
``source_id``). Rename or drop one and nothing raises: the pill just empties.

Everything here is a pure unit — Exa and the LLM client are faked at the module
seam. The rest of the 3.4 table is in
``back/tests/test_agent_tools_history.py`` and
``back/tests/test_agent_tools_voice_playbook.py``; they were split off for
the 500-line-per-file cap.
"""

from __future__ import annotations

import importlib
import json

import httpx
import pytest


# Explicit `import_module` because `from app.agents.tools import web_search` is
# ambiguous: the package has both a submodule and (historically) a re-exported
# function of that name. This always yields the module whose attributes we patch.
ws_mod = importlib.import_module("app.agents.tools.web_search")

from app.config import settings as app_settings  # what `ai_access.exa` reads
from tests.support.fakes.llm import FakeOpenRouterClient

EXA_SEARCH_URL = "https://api.exa.ai/search"


class _Ctx:
    """Minimal ADK ``ToolContext`` stand-in — the wrappers only touch ``.state``."""

    def __init__(self, state=None):
        self.state = {} if state is None else state


# --------------------------------------------------------------------------- #
# web_search fakes
# --------------------------------------------------------------------------- #
def _exa_result(url="https://a.test/1", title="Alpha", text="body text"):
    return {"url": url, "title": title, "text": text}


@pytest.fixture()
def exa(mock_http, monkeypatch):
    """``exa(*results)`` or ``exa(fails=…)`` answers Exa's search; the route it gives back counts the paid calls.
    With none installed a call to Exa reaches no route, and ``mock_http.calls`` shows it."""
    def install(*results, fails=None):
        monkeypatch.setattr(app_settings, "exa_ai_api_key", "exa-test-key")
        route = mock_http.post(EXA_SEARCH_URL)
        if fails is not None:
            return route.mock(side_effect=fails)
        return route.respond(200, json={"results": list(results)})

    return install


def _install_litellm(monkeypatch, *, content="summary [1]", raises=None):
    """The summarizing LLM call answers ``content`` (or raises); returns its calls."""
    llm = FakeOpenRouterClient(content, raises=raises)
    monkeypatch.setattr(ws_mod, "get_llm_client", lambda: llm)
    return llm.calls


def _forbid_litellm(monkeypatch):
    """Any LLM call is paid spend: the empty fake raises FakeLLMExhausted, which no
    ``except Exception`` in the tool can swallow."""
    llm = FakeOpenRouterClient()
    monkeypatch.setattr(ws_mod, "get_llm_client", lambda: llm)


# --------------------------------------------------------------------------- #
# the ADK wrapper: the enrichment gate and the state writes
# --------------------------------------------------------------------------- #
async def test_wrapper_skips_every_paid_call_when_enrichment_is_disabled(monkeypatch, mock_http):
    """``_enrichment_allowed=False`` is the out-of-credits kill switch. It has to
    stop the spend, not just discard the answer, and it must leave state pristine
    so the run is not billed an external-API surcharge for a search that never ran."""
    monkeypatch.setattr(app_settings, "exa_ai_api_key", "exa-test-key")
    _forbid_litellm(monkeypatch)
    ctx = _Ctx({"_enrichment_allowed": False})

    result = await ws_mod.web_search("anything", ctx)

    assert result["success"] is False
    assert "your own knowledge" in result["error"]
    assert ctx.state == {"_enrichment_allowed": False}
    assert not mock_http.calls


async def test_wrapper_searches_when_the_enrichment_flag_is_absent(monkeypatch, exa):
    """The flag is seeded True pre-dispatch but old sessions predate it — the
    default must be "allowed", or every resumed chat silently loses web search."""
    route = exa(_exa_result())
    _install_litellm(monkeypatch)
    ctx = _Ctx({})

    result = await ws_mod.web_search("q", ctx)

    assert result["success"] is True
    assert route.call_count == 1


async def test_successful_search_writes_the_full_state_contract(monkeypatch, exa):
    """Five separate consumers read these keys and none of them would raise if a
    key were renamed: the result bubble (``_web_search_result``), the inline [n]
    linkifier (``_web_search_sources``), the credits metadata (``external_apis``)
    and the Sources pill (``_kb_sources`` + ``_kb_sources_ts``)."""
    exa(_exa_result(), _exa_result(url="https://b.test/2", title="Beta"))
    _install_litellm(monkeypatch, content="the answer [1][2]")
    ctx = _Ctx({})

    result = await ws_mod.web_search("q", ctx)

    assert result["success"] is True
    assert ctx.state["_web_search_result"] == "the answer [1][2]"
    assert ctx.state["_web_search_sources"] == ["https://a.test/1", "https://b.test/2"]
    assert ctx.state["external_apis"] == ["web_search"]
    assert [s["source_id"] for s in ctx.state["_kb_sources"]] == [
        "https://a.test/1",
        "https://b.test/2",
    ]
    assert ctx.state["_kb_sources"][0]["tags"] == ["web"]
    assert isinstance(ctx.state["_kb_sources_ts"], float)


@pytest.mark.parametrize("failure", ["exa_down", "no_results"])
async def test_failed_search_writes_nothing_into_state(monkeypatch, exa, failure):
    """A failed search must not bill an external API or push an empty Sources pill.

    The real ``web_search_impl`` runs here — stubbing it out would leave the wrapper's
    ``if result.get("success")`` guard as the only thing under test.
    """
    exa(fails=httpx.ConnectError("upstream down") if failure == "exa_down" else None)
    _forbid_litellm(monkeypatch)
    ctx = _Ctx({})

    result = await ws_mod.web_search("q", ctx)

    assert result["success"] is False
    assert ctx.state == {}


# --------------------------------------------------------------------------- #
# web_search_impl
# --------------------------------------------------------------------------- #
async def test_impl_refuses_before_any_call_without_an_api_key(monkeypatch, mock_http):
    """No key means no account to bill: Exa would only answer 401."""
    monkeypatch.setattr(app_settings, "exa_ai_api_key", "")
    _forbid_litellm(monkeypatch)

    assert await ws_mod.web_search_impl("q") == {
        "success": False,
        "error": "Web search not configured.",
    }
    assert not mock_http.calls


async def test_impl_does_not_summarize_when_exa_returns_nothing(monkeypatch, exa):
    """Summarizing an empty result set costs a full LLM call to produce "I found
    nothing". The empty check has to sit before the model call, not after it."""
    exa()
    _forbid_litellm(monkeypatch)

    assert await ws_mod.web_search_impl("q") == {
        "success": False,
        "error": "No search results found.",
    }


async def test_impl_reports_an_empty_summary_rather_than_returning_blank_content(monkeypatch, exa):
    """A whitespace-only completion would otherwise be handed to the writer as
    "research", producing a post grounded in nothing."""
    exa(_exa_result())
    _install_litellm(monkeypatch, content="   \n  ")

    assert await ws_mod.web_search_impl("q") == {
        "success": False,
        "error": "Web search summary was empty.",
    }


async def test_impl_keeps_sources_and_source_items_index_aligned(monkeypatch, exa):
    """``sources`` (URL-only) drives the inline [n] linkifier and ``source_items``
    drives the pill. A result without a URL must drop out of BOTH or the numbering
    the model cited shifts against the links the user clicks."""
    exa(
        _exa_result(url="https://a.test/1", title="Alpha"),
        _exa_result(url=None, title="No URL"),
        _exa_result(url="https://c.test/3", title="Gamma"),
    )
    _install_litellm(monkeypatch)

    result = await ws_mod.web_search_impl("q")

    assert result["sources"] == ["https://a.test/1", "https://c.test/3"]
    assert [i["url"] for i in result["source_items"]] == result["sources"]
    assert [i["title"] for i in result["source_items"]] == ["Alpha", "Gamma"]


async def test_impl_tolerates_results_missing_title_and_text(monkeypatch, exa):
    """Exa's result shape is not ours. A field we stopped receiving must degrade to
    an empty block, not a KeyError inside the tool (tools never raise)."""
    exa({"url": "https://a.test/1"}, {"title": "t", "text": "b"})
    calls = _install_litellm(monkeypatch)

    result = await ws_mod.web_search_impl("q")

    assert result["success"] is True
    assert result["sources"] == ["https://a.test/1"]
    # Both results are still numbered for the LLM, even the one we cannot link.
    prompt = calls[0].prompt
    assert "[1]" in prompt and "[2]" in prompt


@pytest.mark.parametrize("where", ["exa", "llm"])
async def test_impl_converts_provider_failures_into_an_error_dict(monkeypatch, exa, where):
    """The graph relays whatever comes back straight to the user. An exception
    escaping here is a 500 mid-chat instead of "web search failed"."""
    if where == "exa":
        exa(fails=httpx.ConnectError("upstream down"))
        _forbid_litellm(monkeypatch)
    else:
        exa(_exa_result())
        _install_litellm(monkeypatch, raises=RuntimeError("upstream down"))

    result = await ws_mod.web_search_impl("q")

    assert result["success"] is False
    assert result["error"] == "Web search failed: upstream down"


async def test_a_search_exa_leaves_unanswered_ends_in_time_and_costs_nothing(monkeypatch, exa):
    """Exa's own client waited with no limit: the chat stood at "searching" until the whole turn failed."""
    route = exa(fails=httpx.ReadTimeout("no answer"))
    _forbid_litellm(monkeypatch)
    ended = []
    hold = type("Hold", (), {"release": lambda self: ended.append("released"),
                             "settle": lambda self, *a: ended.append("charged")})()

    async def reserve(charges):
        return hold

    monkeypatch.setattr(ws_mod.turn_credits, "reserve", reserve)

    result = await ws_mod.charged_web_search({}, "q")

    assert result["success"] is False and ended == ["released"]
    assert route.calls.last.request.extensions["timeout"]["read"] == 25.0


async def test_an_error_status_is_a_failure_and_the_request_is_the_one_exas_client_sent(monkeypatch, exa):
    route = exa()
    route.respond(502, text="bad gateway")
    _forbid_litellm(monkeypatch)

    result = await ws_mod.web_search_impl("cats")

    assert result == {"success": False, "error": "Web search failed: Exa answered HTTP 502: bad gateway"}
    request = route.calls.last.request
    assert request.headers["x-api-key"] == "exa-test-key"
    assert json.loads(request.content) == {
        "query": "cats", "numResults": 5, "type": "auto", "excludeDomains": ["youtube.com", "youtu.be"],
        "contents": {"text": {"maxCharacters": 2000}},
    }


def test_web_sources_do_not_duplicate_a_url_already_recorded_this_turn():
    """A second search in one turn commonly returns a URL the first one did; the
    list is keyed on ``source_id`` (the URL), or the pill shows the same link twice."""
    state = {
        "_kb_sources": [
            {"source_id": "https://a.test/1", "title": "First copy", "url": "https://a.test/1", "tags": ["web"]}
        ]
    }

    ws_mod.record_web_sources(state, [{"url": "https://a.test/1", "title": "Web copy"}])

    assert len(state["_kb_sources"]) == 1
    assert state["_kb_sources"][0]["title"] == "First copy"


