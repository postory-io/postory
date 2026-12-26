"""Graph pipeline plumbing: tolerant plan coercion, nullish-error scrubbing, and
the progress-chip round trip.

Three small modules that every branch of the posts pipeline depends on:

* ``pipeline/plans.coerce_plan`` decides which malformed planner outputs are
  recoverable. Tighten it and turns that work today start failing; loosen it and
  a garbage plan reaches the destructive apply nodes.
* ``schemas._clean_error_value`` scrubs the literal tokens gemini-flash puts in
  an optional string field. Every branch gates on ``if plan.error``, so a stray
  ``"null"`` aborts a perfectly good plan and shows the user the word "null".
* ``progress.progress_event`` / ``parse_progress_marker`` are an encode/decode
  pair split across two call sites (the runner and the sessions API). If they
  ever stop round-tripping, the sentinel leaks into chat as a message bubble.
"""

import logging
import re
import typing
from pathlib import Path

import pytest
from pydantic import BaseModel

import app.agents.graph as graph_pkg
from app.agents.graph.pipeline.plans import coerce_plan
from app.agents.graph.pipeline.manage_schemas import ManagePlan
from app.agents.graph.pipeline.schemas import (
    EditPlan,
    PostPlan,
    _clean_error_value,
)
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.progress import parse_progress_marker, progress_event

PLANS_LOGGER = "app.agents.graph.pipeline.plans"


def _marker_text(event) -> str:
    """The sentinel text a progress event carries (what the runner reads)."""
    return event.content.parts[0].text


# --------------------------------------------------------------------------- #
# coerce_plan
# --------------------------------------------------------------------------- #
class _CompatiblePlan(BaseModel):
    """A different BaseModel whose fields happen to fit PostPlan.

    ADK hands back whatever the node produced; when a planner is wrapped or its
    schema is swapped, the payload arrives as some *other* model. Dumping and
    re-validating is what keeps that from being a hard turn failure.
    """

    sub_mode: str = "FROM_TEXT"
    brief: str = "polish this"
    count: int = 2


def test_a_matching_instance_passes_straight_through():
    """The common (structured-output) path must not pay a re-validation, and must
    not get a *copy* — downstream code mutates nothing but identity is the
    cheapest proof no round-trip happened."""
    plan = PostPlan(brief="write it")
    assert coerce_plan(plan, PostPlan) is plan


def test_another_basemodel_is_dumped_and_revalidated():
    got = coerce_plan(_CompatiblePlan(), PostPlan)
    assert isinstance(got, PostPlan)
    assert (got.sub_mode, got.brief, got.count) == ("FROM_TEXT", "polish this", 2)


def test_a_dict_is_built():
    got = coerce_plan({"brief": "write it", "count": 3, "count_explicit": True}, PostPlan)
    assert got == PostPlan(brief="write it", count=3, count_explicit=True)


def test_a_json_string_is_parsed_then_built():
    """gemini-flash stringifies its structured output often enough that a JSON
    string must be a first-class input, not a failure."""
    got = coerce_plan('{"brief": "from a string", "is_thread": true}', PostPlan)
    assert got is not None
    assert got.brief == "from a string"
    assert got.is_thread is True


@pytest.mark.parametrize(
    "raw, why",
    [
        ("{not json at all", "unparseable string"),
        ("[1, 2]", "valid JSON that is not an object"),
        (42, "scalar"),
        (None, "no output"),
    ],
)
def test_unusable_payloads_return_none_without_logging(raw, why, caplog):
    """These never reached the model's schema, so there is nothing to report —
    and they must NOT raise, or a flaky planner reply kills the whole turn."""
    with caplog.at_level(logging.ERROR, logger=PLANS_LOGGER):
        assert coerce_plan(raw, PostPlan) is None, why
    assert PLANS_LOGGER not in caplog.text


@pytest.mark.parametrize(
    "raw, why",
    [
        ({"brief": "x", "archive_first": "EVERYTHING"}, "dict straight from the node"),
        ('{"brief": "x", "archive_first": "EVERYTHING"}', "the stringified variant"),
    ],
)
def test_a_payload_that_violates_the_schema_is_reported_and_dropped(raw, why, caplog):
    """A well-formed payload the model *filled in wrong* is the case worth an
    exception log: the planner is misbehaving and the turn silently degrades to
    'I couldn't plan this request'. Losing the log loses the only signal.

    ``exc_info`` is asserted, not just the message: a downgrade to
    ``logger.error`` would keep the line but drop the ValidationError, and the
    validation error is the whole diagnostic — the message alone doesn't say
    WHICH field the planner got wrong. Product analytics' error tracking keys off the
    exception too, so without it this stops being an alert at all."""
    with caplog.at_level(logging.ERROR, logger=PLANS_LOGGER):
        got = coerce_plan(raw, PostPlan)

    assert got is None, why
    records = [r for r in caplog.records if r.name == PLANS_LOGGER]
    assert len(records) == 1
    assert "coerce PostPlan: invalid plan payload" in records[0].getMessage()
    assert records[0].exc_info is not None


@pytest.mark.parametrize(
    "model_cls, minimal",
    [
        (PostPlan, '{"brief": "b"}'),
        (EditPlan, "{}"),
        (ThreadEditPlan, "{}"),
        (ManagePlan, "{}"),
    ],
)
def test_every_branch_schema_shares_the_same_parser(model_cls, minimal):
    """coerce_plan replaced four near-identical per-branch parsers; each branch
    must keep behaving identically or the 'one place to fix tolerant-parse bugs'
    property is gone."""
    assert coerce_plan(minimal, model_cls).__class__ is model_cls
    assert coerce_plan("nonsense", model_cls) is None


# --------------------------------------------------------------------------- #
# nullish error tokens
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw", ["", "null", "None", " n/a ", "NA", " NIL ", "undefined", None])
def test_nullish_error_tokens_scrub_to_empty(raw):
    """Every branch gates on ``if plan.error``. A literal "null" here aborts a
    valid plan and surfaces the word "null" to the user as the failure reason."""
    assert _clean_error_value(raw) == ""


@pytest.mark.parametrize("raw", ["No posts to edit.", "null pointer in your request", "  spaced  "])
def test_a_real_error_message_survives(raw):
    assert _clean_error_value(raw) == raw


@pytest.mark.parametrize("model_cls", [EditPlan, ThreadEditPlan, ManagePlan])
def test_the_scrub_is_wired_into_every_plan_that_gates_on_error(model_cls):
    """The validator, not the helper, is what production actually runs — pin the
    wiring so a schema rewrite can't drop the ``mode="before"`` validator."""
    assert model_cls(error="null").error == ""
    assert model_cls(error="Cannot do that.").error == "Cannot do that."


# --------------------------------------------------------------------------- #
# progress chips
# --------------------------------------------------------------------------- #
# The chips the graph emits today. Each is a name the FE already has a label and
# a rich bubble for; a chip whose name does not round-trip renders as a raw
# "[progress:...]" chat message instead.
GRAPH_CHIPS = ("intent_router", "web_search", "get_my_posts", "extract_link_content")


@pytest.mark.parametrize("name", GRAPH_CHIPS)
def test_progress_marker_round_trips(name):
    assert parse_progress_marker(_marker_text(progress_event(name))) == name


_PROGRESS_CALL_RE = re.compile(r"progress_event\(\s*\"([^\"]+)\"\s*\)")


def _chip_names_emitted_by_the_graph() -> set[str]:
    """Every literal chip name any graph module emits, read from the source."""
    root = Path(graph_pkg.__file__).parent
    names: set[str] = set()
    for path in root.rglob("*.py"):
        names |= set(_PROGRESS_CALL_RE.findall(path.read_text(encoding="utf-8")))
    # The history read names its chip per mode (``history.progress_tool``):
    # dispatch emits progress_event(progress_tool(...)), no literal for the regex.
    from app.agents.graph.pipeline.history import progress_tool
    from app.agents.graph.pipeline.schemas import HistoryRequest

    modes = typing.get_args(HistoryRequest.model_fields["mode"].annotation)
    names |= {progress_tool(HistoryRequest(mode=mode)) for mode in modes}
    return names


def test_every_chip_the_graph_emits_can_be_decoded():
    """Loud guard against a new chip whose name the decoder regex rejects
    (uppercase, a dash, a space). ``progress_event`` accepts anything; only
    ``parse_progress_marker`` is strict, so the mismatch is silent at the emit
    site and shows up as a raw sentinel in the user's chat."""
    emitted = _chip_names_emitted_by_the_graph()
    assert set(GRAPH_CHIPS) <= emitted, (
        f"pinned chips are no longer emitted by the graph: {set(GRAPH_CHIPS) - emitted}"
    )
    for name in sorted(emitted):
        assert parse_progress_marker(_marker_text(progress_event(name))) == name, (
            f"chip {name!r} does not survive parse_progress_marker — it would "
            "render as a chat message instead of a tool chip"
        )


@pytest.mark.parametrize(
    "text, expected, why",
    [
        ("  [progress:web_search]  ", "web_search", "surrounding whitespace is stripped"),
        ("[progress:Web_Search]", None, "uppercase is not a chip"),
        ("[progress:]", None, "empty name is not a chip"),
        ("hello", None, "plain text"),
        ("", None, "empty text"),
        ("Created!", None, "a real finalize message must stay a message"),
    ],
)
def test_parse_progress_marker_boundaries(text, expected, why):
    """The decoder is the only thing separating a tool chip from a chat bubble;
    'Created!' misclassified as a chip would silently drop the final reply."""
    assert parse_progress_marker(text) == expected, why
