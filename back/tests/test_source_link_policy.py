"""Source material is not an automatic promotional destination.

Exercise real normalization, brief assembly, writer parsing and saved output with
scripted structured model decisions; no production content or model calls.
"""
import asyncio
import json

import pytest

from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.post_runs import _saved_output, _validate, run_one_post
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from app.agents.graph.pipeline.writers import parse_writer_output
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit
SOURCE = "https://example.com/watch-or-article"
DESTINATION = "https://example.com/product"


def normalized(message=SOURCE, platform="x", **plan):
    state = {"_turn_message": message, "mode": {"slug": "auto", "name": "Auto"},
             "social_connection_platform": platform, "posts": [],
             "_parsed_url": SOURCE, "_parsed_content": "A useful lesson, with a product mentioned."}
    return state, normalize_plan(state, PostPlan(brief="Adapt the useful ideas.", sub_mode="FROM_LINK", **plan))


@pytest.mark.parametrize("platform", ["x", "threads", "bluesky", None, "linkedin"])
@pytest.mark.parametrize("purpose", ["none", None, "source", [], {}])
def test_source_or_unknown_purpose_never_adds_the_link_reply(platform, purpose):
    _, norm = normalized(platform=platform)
    output = parse_writer_output({"text": "A standalone useful insight.", "link_reply": SOURCE,
                                  "link_purpose": purpose})
    assert output is not None
    assert _saved_output(norm, output) == ("A standalone useful insight.", None)


@pytest.mark.parametrize("payload", [dict, json.dumps])
def test_both_writer_parsers_keep_the_structured_purpose(payload):
    output = parse_writer_output(payload({"text": "Useful product.", "parts": None,
                                         "link_reply": DESTINATION, "link_purpose": "promotional"}))
    _, norm = normalized()
    assert output.link_purpose == "promotional"
    assert _saved_output(norm, output)[1] == ["Useful product.", DESTINATION]


def test_requested_purpose_alone_cannot_authorize_an_unsolicited_source_link():
    _, norm = normalized()
    assert _saved_output(norm, WriterOutput(text="Idea", link_reply=SOURCE, link_purpose="requested")) == ("Idea", None)


@pytest.mark.parametrize("platform", ["x", "threads", "bluesky", "linkedin"])
def test_explicit_citation_is_honored(platform):
    _, norm = normalized("Adapt this and cite the source", platform,
                         link_request="include", link_request_quote="cite the source")
    output = WriterOutput(text="Idea", link_reply=SOURCE, link_purpose="requested")
    expected = ("Idea\n\n" + SOURCE, None) if platform == "linkedin" else ("Idea", ["Idea", SOURCE])
    assert _saved_output(norm, output) == expected


def test_explicit_omit_overrides_promotion_and_in_body_request():
    _, norm = normalized("keep the link in the post, actually no links", link_request="omit",
                         link_request_quote="no links", link_in_post=True,
                         link_in_post_quote="keep the link in the post")
    assert not norm.link_reply and not norm.link_in_post
    assert _saved_output(norm, WriterOutput(text="Idea", link_reply=DESTINATION,
                                            link_purpose="promotional")) == ("Idea", None)


def test_unquoted_citation_is_not_a_user_instruction():
    _, norm = normalized(link_request="include", link_request_quote="cite the source")
    assert norm.link_request == "auto"
    assert _saved_output(norm, WriterOutput(text="Idea", link_reply=SOURCE)) == ("Idea", None)


def test_in_body_placement_is_an_explicit_link_request():
    state, norm = normalized("keep the link in the post", link_in_post=True,
                             link_in_post_quote="keep the link in the post")
    assert norm.link_request == "include" and norm.link_in_post and not norm.link_reply
    assert _saved_output(norm, WriterOutput(text="Idea", link_reply=SOURCE)) == ("Idea\n\n" + SOURCE, None)
    assert "goes inside `text`" in build_brief(state, norm, 0, 1, "English", "", "", "", "")


def test_source_only_output_is_not_retried_as_a_promotional_link_placement_error():
    _, norm = normalized()
    # Intent is the structured model decision, not a keyword read out of the body.
    assert _validate(norm, WriterOutput(text="Idea", link_reply=SOURCE), 1) == (None, "")


def test_source_adaptation_brief_has_no_attribution_and_promotion_distinction():
    state, norm = normalized()
    brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
    # The standing link policy is the create writer's system instruction, said once.
    from app.agents.graph.pipeline.writers import writer_instruction

    policy = " ".join(writer_instruction("create", brief.rules).split())
    assert "a standalone post from its ideas" in policy and "with no source URL, credit or framing" in policy
    assert "a product mentioned in an informational video or article does not make that source's URL promotional" in policy
    assert "Never invent the creator's life" in policy
    assert "## Extracted source content" in brief


def test_scripted_source_reply_is_discarded_before_the_real_post_is_saved(monkeypatch):
    from app.agents.graph.pipeline import post_runs
    state, norm = normalized()

    async def attempt(*args):
        return WriterOutput(text="A standalone useful insight.", link_reply=SOURCE)

    monkeypatch.setattr(post_runs, "run_writer_attempt", attempt)
    result = asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", norm, 0))
    saved = next(value for key, value in state.items() if key.startswith("_pending_post:"))
    assert result["success"] and saved["post"] == "A standalone useful insight."
    assert not saved["is_thread"] and not saved.get("parts")


@pytest.mark.parametrize("link_request", ["auto", "omit"])
def test_unsolicited_inline_source_link_is_retried_and_never_soft_accepted(monkeypatch, link_request):
    from app.agents.graph.pipeline import post_runs
    state, norm = normalized("Adapt this with no links", link_request=link_request,
                             link_request_quote="no links" if link_request == "omit" else "")
    calls = []

    async def attempt(*args):
        calls.append(args)
        return WriterOutput(text="Idea " + SOURCE, link_purpose="promotional" if link_request == "omit" else "none")

    monkeypatch.setattr(post_runs, "run_writer_attempt", attempt)
    result = asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", norm, 0))
    assert not result["success"] and len(calls) == post_runs.MAX_ATTEMPTS
    assert not any(key.startswith("_pending_post:") for key in state)


@pytest.mark.parametrize("kind", ["format", "recreate", "details"])
def test_preserved_user_text_keeps_existing_links_without_adding_a_new_reply(kind):
    _, norm = normalized()
    if kind == "format":
        norm.plan.sub_mode = "FORMAT"
    elif kind == "recreate":
        norm.recreate_source_text = "Original " + SOURCE
    else:
        norm.details_rewrite_ids = ["existing"]
    output = WriterOutput(text="Original " + SOURCE, link_reply=DESTINATION, link_purpose="promotional")
    assert _validate(norm, output, 1) == (None, "")
    assert _saved_output(norm, output) == ("Original " + SOURCE, None)


def test_an_unrelated_useful_url_is_not_mistaken_for_the_parsed_source():
    _, norm = normalized()
    assert _validate(norm, WriterOutput(text="A technical example: " + DESTINATION), 1) == (None, "")


@pytest.mark.parametrize("link_request", ["auto", "omit"])
def test_unwanted_link_wins_over_soft_thread_count_exhaustion(monkeypatch, link_request):
    from app.agents.graph.pipeline import post_runs
    state, norm = normalized("Two parts with no links", is_thread=True, thread_parts=2,
                             link_request=link_request,
                             link_request_quote="no links" if link_request == "omit" else "")
    output = WriterOutput(text="First idea", parts=["First idea", "Second idea", SOURCE])
    assert _validate(norm, output, 1)[1] == "unwanted_link"

    async def attempt(*args):
        return output

    monkeypatch.setattr(post_runs, "run_writer_attempt", attempt)
    result = asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", norm, 0))
    assert not result["success"]
    assert not any(key.startswith("_pending_post:") for key in state)


@pytest.mark.parametrize("link_request", ["auto", "omit"])
def test_closest_length_fallback_cannot_choose_a_later_source_link_thread(monkeypatch, link_request):
    from app.agents.graph.pipeline import post_runs
    state, norm = normalized("Two parts about 50 characters with no links", is_thread=True,
                             thread_parts=2, link_request=link_request,
                             link_request_quote="no links" if link_request == "omit" else "")
    norm.char_target = 50
    safe_parts = ["A" * 100, "B" * 100]
    safe = WriterOutput(text=safe_parts[0], parts=safe_parts)
    unsafe = WriterOutput(text="First idea", parts=["First idea", "Second idea", SOURCE])
    outputs = iter([safe] + [unsafe] * (post_runs.MAX_ATTEMPTS - 1))

    async def attempt(*args):
        return next(outputs)

    monkeypatch.setattr(post_runs, "run_writer_attempt", attempt)
    result = asyncio.run(run_one_post(FakeCtx(state), "m", "BRIEF", norm, 0))
    saved = next(value for key, value in state.items() if key.startswith("_pending_post:"))
    assert result["success"] and saved["parts"] == safe_parts
    assert SOURCE not in "\n".join(saved["parts"])
