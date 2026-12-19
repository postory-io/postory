"""Doubles for the ADK graph engine's Context and session events.

The graph nodes under ``app/agents/graph/`` only ever touch four things on the
ADK ``Context`` they are handed: ``ctx.state`` (a plain dict), ``ctx.session.events``
(the append-only event log), ``ctx.invocation_id`` (the current turn's id) and
``await ctx.run_node(...)`` (running a child node / LLM). Faking those four is
enough to run entry routers, summary builders, dispatch loops and edit loops as
pure units — no Runner, no session service, no LLM.

Import the names directly, as with ``tests/support/fakes/http.py``::

    from tests.support.fakes.graph import FakeCtx, text_event

    def test_auto_mode_routes_to_posts():
        ctx = FakeCtx({"mode": {"slug": "auto"}}, [text_event("user", "hi")])
        assert domain_entry_node(ctx, None).actions.route == "POSTS"

``run_node`` is scripted, never live::

    ctx = FakeCtx(state, responses=['{"text": "rewritten"}', RuntimeError("boom")])
    await ctx.run_node(node, node_input, run_id="p0-try1")   # -> the JSON string
    await ctx.run_node(node, node_input)                      # raises RuntimeError

Responses are returned in call order; once the script is exhausted the LAST entry
repeats (so exhaustion/retry-limit tests do not have to pad the list). An
``Exception`` instance is raised instead of returned. With no script at all, a
call is a test failure — that is the "this node must never run a writer" assertion.
Every call is recorded on ``ctx.run_calls`` so tests can pin the run_id /
isolation-scope contract.

A creation fan-out additionally goes through ``dispatch.BatchGuard``, which
re-rolls an option that reads like an already-accepted sibling. Two helpers keep
that off the road for tests whose subject is something else::

    ctx = FakeCtx(state, run_node=slot_run_node())   # one distinct post per slot
    stub_batch_guard_embeddings(monkeypatch)         # no paid embedding call

Neither disables the guard — the first makes the fixture look like a real batch,
the second swaps the embedding provider for a deterministic local one.
"""

from __future__ import annotations

import inspect
import json
import re
import zlib
from types import SimpleNamespace
from typing import Any, Callable, Iterable, Optional

from google.genai import types

__all__ = [
    "DRAWN_LINE",
    "FakeCtx",
    "WRITER_SLOT_POSTS",
    "fake_embed_post",
    "fake_image_draw",
    "slot_run_node",
    "stub_batch_guard_embeddings",
    "text_event",
    "writer_slot",
]

_EMBED_DIM = 64

# One genuinely different post per writer slot. ``dispatch.BatchGuard`` compares
# every finished option against the siblings already accepted in the batch and
# sends a reprint back for one re-roll, so a fixture that answers every parallel
# writer with the SAME canned text spends extra writer runs — the call count
# stops matching the post count for a reason that has nothing to do with the
# subject of the test using it. A real batch is distinct; the fixture must be too.
WRITER_SLOT_POSTS: tuple[str, ...] = (
    "Pricing pages convert better when the plan names describe outcomes.",
    "Cold email dies the moment your opening line talks about yourself.",
    "Onboarding checklists measure clicks and never the first real win.",
    "Churn interviews are worthless three weeks after somebody leaves.",
    "Nobody reads changelogs, only the one line that unblocks them today.",
    "Hiring a second engineer before a second customer is a spending choice.",
)


async def fake_embed_post(candidate: str) -> list[float]:
    """Deterministic, offline stand-in for ``pipeline.angles.embed_post``.

    ``BatchGuard`` embeds every finished candidate to catch "the same post, said
    differently". Left real, that is a paid OpenRouter call per option inside a
    unit test: seconds of latency, and a re-roll whenever two canned fixture
    strings happen to land above the 0.78 cosine threshold.

    This is a word-count vector instead, so the semantic half of the guard is
    still genuinely exercised — identical candidates score cosine 1.0 and DO
    clash — while candidates sharing no words score 0.0. ``zlib.crc32`` and not
    ``hash()``: the builtin is salted per process, and a bucket collision that
    moves with PYTHONHASHSEED is exactly the kind of order-dependent flake this
    suite has been bitten by before.
    """
    vector = [0.0] * _EMBED_DIM
    for word in re.findall(r"\w+", (candidate or "").lower()):
        vector[zlib.crc32(word.encode()) % _EMBED_DIM] += 1.0
    return vector


def stub_batch_guard_embeddings(monkeypatch) -> None:
    """Point ``BatchGuard`` at :func:`fake_embed_post` for the whole test."""
    # BatchGuard lives in post_runs and calls embed_post from that module's
    # globals — patching the dispatch re-export would not be seen.
    from app.agents.graph.pipeline import post_runs

    monkeypatch.setattr(post_runs, "embed_post", fake_embed_post)


#: What :func:`fake_image_draw` says for each image it "drew".
DRAWN_LINE = "Drew the image."


def fake_image_draw(monkeypatch) -> list[dict]:
    """Stand in for ``image_draw.draw`` (the in-turn drawer: DB rows, a provider, R2):
    record what a branch asked to draw and say :data:`DRAWN_LINE` per image. Returns the
    list the cards land in."""
    from google.adk.events import Event

    from app.agents.graph.pipeline import image_draw
    from app.agents.graph.progress import progress_event

    drawn: list[dict] = []

    async def draw(state, cards):
        drawn.extend(cards)
        yield progress_event("draw_image")
        # The product's ``draw`` yields ``run``'s ``(the drawn cards, lines)``.
        yield Event(output=([{**card, "placed": True} for card in cards], [DRAWN_LINE for _ in cards]))

    monkeypatch.setattr(image_draw, "draw", draw)
    return drawn


def writer_slot(run_id: str) -> int:
    """The post index out of a writer ``run_id`` (``post<i>-try<n>``)."""
    return int(run_id.split("-", 1)[0][len("post"):])


def slot_run_node(overrides: Optional[dict[int, Any]] = None) -> Callable[..., Any]:
    """A ``FakeCtx(run_node=...)`` stub answering per writer SLOT.

    Keyed on ``run_id`` rather than on call order, so the mapping holds however
    the parallel runs interleave. Each slot gets its own post from
    ``WRITER_SLOT_POSTS``; ``overrides`` replaces the raw reply for one slot,
    which is how a single writer is made to fail while its siblings succeed.
    """

    def _run(_node: Any = None, _brief: Any = None, *, run_id: str = "post0-try1", **_kw: Any):
        slot = writer_slot(run_id)
        if overrides and slot in overrides:
            return overrides[slot]
        text = WRITER_SLOT_POSTS[slot % len(WRITER_SLOT_POSTS)]
        return json.dumps({"text": text, "parts": None})

    return _run


def text_event(
    author: str,
    text: str,
    *,
    isolation_scope: Optional[str] = None,
    invocation_id: str = "inv-1",
) -> SimpleNamespace:
    """One text event in a session log, as the Runner would have appended it.

    ``author`` picks the content role the way ADK does: ``"user"`` for the real
    user, ``"model"`` for anything an agent/workflow authored (``consultant``,
    ``posts_wf``, ``intent_router``, ...).

    ``invocation_id=""`` models a crafted single_turn node input: ADK appends
    those as bare user-role events that the Runner never stamps, and every
    consumer must skip them. ``isolation_scope`` is set only when the node that
    crafted the input runs scoped.
    """
    return SimpleNamespace(
        author=author,
        isolation_scope=isolation_scope,
        invocation_id=invocation_id,
        content=types.Content(
            role="user" if author == "user" else "model",
            parts=[types.Part(text=text)],
        ),
        timestamp=None,
    )


class FakeCtx:
    """Minimal ADK ``Context`` double: state dict, session events, scripted run_node.

    Args:
        state: the mutable session-state dict nodes read and write. Defaults to ``{}``.
        events: session event log, oldest first — build entries with ``text_event``.
        invocation_id: the CURRENT turn's id. Tail builders exclude it, so it must
            match the ``invocation_id`` of this turn's events for exclusion tests.
        responses: scripted ``run_node`` return values, in call order. The last
            entry repeats once exhausted; an ``Exception`` instance is raised.
        run_node: replaces the script entirely with your own callable (sync or
            async), receiving the same arguments. Use it when the point of the
            test is *how* the child run behaves — raising a domain-specific
            failure, or an ``AssertionError`` naming the node that must never
            have run.
    """

    def __init__(
        self,
        state: Optional[dict] = None,
        events: Optional[Iterable[Any]] = None,
        invocation_id: str = "inv-1",
        responses: Optional[Iterable[Any]] = None,
        run_node: Optional[Callable[..., Any]] = None,
    ):
        self.state: dict = state if state is not None else {}
        self.session = SimpleNamespace(id="session", events=list(events or []))
        self.invocation_id = invocation_id
        self._responses: list[Any] = list(responses or [])
        self._run_node_override = run_node
        self.run_calls: list[dict] = []

    async def run_node(
        self,
        node: Any = None,
        node_input: Any = None,
        *,
        run_id: Optional[str] = None,
        override_isolation_scope: Optional[str] = None,
        **kwargs: Any,
    ) -> Any:
        self.run_calls.append(
            {
                "node": node,
                "node_input": node_input,
                "run_id": run_id,
                "scope": override_isolation_scope,
                **kwargs,
            }
        )
        if self._run_node_override is not None:
            result = self._run_node_override(
                node,
                node_input,
                run_id=run_id,
                override_isolation_scope=override_isolation_scope,
                **kwargs,
            )
            return await result if inspect.isawaitable(result) else result
        if not self._responses:
            raise AssertionError(
                "FakeCtx.run_node was called but no responses were scripted — "
                "this node was expected to run no child nodes."
            )
        idx = len(self.run_calls) - 1
        response = (
            self._responses[idx] if idx < len(self._responses) else self._responses[-1]
        )
        if isinstance(response, Exception):
            raise response
        return response
