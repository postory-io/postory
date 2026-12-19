"""A new X post's eligible link belongs in its first self-reply."""

import asyncio

import pytest

from app.agents.graph.pipeline import post_runs
from app.agents.graph.pipeline.briefs import build_brief
from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan, WriterOutput
from tests.support.fakes.graph import FakeCtx

pytestmark = pytest.mark.unit
URL = "https://example.com/product"


def planned(platform="x", *, fixed=False, main=False):
    message = "Write a thread and include the link"
    if main:
        message += ", keep the link in the post"
    state = {"_turn_message": message, "mode": {"slug": "auto", "name": "Auto"},
             "social_connection_platform": platform, "posts": []}
    norm = normalize_plan(state, PostPlan(
        brief="Introduce the product.", is_thread=True, thread_parts=3 if fixed else None,
        link_request="include", link_request_quote="include the link",
        link_in_post=main, link_in_post_quote="keep the link in the post" if main else "",
    ))
    return state, norm


@pytest.mark.parametrize("fixed", [False, True])
def test_x_saved_thread_puts_requested_link_in_second_part(monkeypatch, fixed):
    state, norm = planned(fixed=fixed)

    async def writer(*args):
        return WriterOutput(text="Root", parts=["Root", "Details", "Conclusion"],
                            link_reply=URL, link_purpose="requested")

    monkeypatch.setattr(post_runs, "run_writer_attempt", writer)
    result = asyncio.run(post_runs.run_one_post(FakeCtx(state), "m", "BRIEF", norm, 0))
    saved = next(value for key, value in state.items() if key.startswith("_pending_post:"))
    assert result["success"]
    assert saved["post"] == "Root"
    assert saved["parts"] == (["Root", "Details\n\n" + URL, "Conclusion"] if fixed
                              else ["Root", URL, "Details", "Conclusion"])


@pytest.mark.parametrize("fixed", [False, True])
def test_explicit_main_link_keeps_x_url_in_root(fixed):
    state, norm = planned(fixed=fixed, main=True)
    out = WriterOutput(text="Root", parts=["Root", "Details", "Conclusion"], link_reply=URL)
    assert post_runs._saved_output(norm, out) == (
        "Root\n\n" + URL, ["Root\n\n" + URL, "Details", "Conclusion"])
    assert "first/root part" in build_brief(state, norm, 0, 1, "English", "", "", "", "")


@pytest.mark.parametrize("platform", ["threads", "bluesky"])
@pytest.mark.parametrize("fixed", [False, True])
def test_other_thread_networks_keep_existing_link_placement(platform, fixed):
    _, norm = planned(platform, fixed=fixed)
    out = WriterOutput(text="Root", parts=["Root", "Details", "Conclusion"], link_reply=URL)
    expected = (["Root", "Details", "Conclusion\n\n" + URL] if fixed
                else ["Root", "Details", "Conclusion", URL])
    assert post_runs._saved_output(norm, out) == ("Root", expected)


def test_fixed_x_count_checks_link_length_in_second_part():
    _, norm = planned(fixed=True)
    # The helper merges the link into the first reply; its resulting length is validated there.
    norm.char_limit, norm.char_limit_is_network = 280, True
    out = WriterOutput(text="Root", parts=["Root", "D" * 270, "Conclusion"], link_reply=URL)
    feedback, category = post_runs._validate(norm, out, 1)
    assert category == "char_limit" and feedback.startswith("Part 2:")


def test_fixed_x_brief_keeps_count_and_names_first_reply():
    state, norm = planned(fixed=True)
    brief = build_brief(state, norm, 0, 1, "English", "", "", "", "")
    assert "keeps its 3 parts" in brief and "first reply (second part)" in brief


@pytest.mark.parametrize("destination", ["postory.io", "example.pl", "example.ru", "www.example.com"])
def test_default_x_requested_bare_root_link_is_retried(destination):
    _, norm = planned(fixed=True)
    out = WriterOutput(text="Try " + destination, parts=["Try " + destination, "Details", "Conclusion"])
    feedback, category = post_runs._validate(norm, out, 1)
    assert category == "link_in_post" and destination in feedback


@pytest.mark.parametrize("platform,main", [("x", True), ("threads", False), ("bluesky", False)])
def test_bare_domain_check_keeps_explicit_main_and_other_network_policy(platform, main):
    _, norm = planned(platform, fixed=True, main=main)
    out = WriterOutput(text="Try postory.io", parts=["Try postory.io", "Details", "Conclusion"])
    assert post_runs._validate(norm, out, 1) == (None, "")


@pytest.mark.parametrize("root,reply", [("Ask hello@example.com", "Details"),
                                       ("Root", "Try postory.io")])
def test_bare_domain_check_does_not_reject_email_or_reply_only_link(root, reply):
    _, norm = planned(fixed=True)
    out = WriterOutput(text=root, parts=[root, reply, "Conclusion"])
    assert post_runs._validate(norm, out, 1) == (None, "")
