"""The Studio reads every channel fact from the network registry.

A thread for a network that takes none is refused by this turn's destination as
well as the selected account; with LinkedIn the main account and X beside it the
thread is X's version; a THREAD_EDIT adding parts on LinkedIn changes nothing; the
product facts, the destination list and the router's account platform follow the
registry, so a network added there shows up with no other code change. No test
calls a model.
"""

from __future__ import annotations

import pytest

from app.agents.graph.pipeline.planner import normalize_plan
from app.agents.graph.pipeline.schemas import PostPlan
from app.agents.graph.pipeline.link_reply import link_brief_section
from app.agents.graph.pipeline.network_rules import first_comment_note, no_thread_refusal
from app.agents.graph.pipeline.thread_schemas import ThreadEditPlan
from app.agents.graph.route_decision import parse_account_platform
from app.agents.shared import product_facts
from app.agents.tools.post_limits import validated_destination
from app.services.networks.base import Capabilities, MediaRules, NetworkProvider, TextRules
from app.services.networks.registry import PROVIDERS
from app.services.sessions.accounts import CONTEXTS_KEY

LI, XA = "linkedin-1", "x-1"
X_CONTEXT = {"platform": "x", "username": "xx", "verified_type": None, "thread_state": "available"}
LI_CONTEXT = {"platform": "linkedin", "username": "Li", "text_limit": 3000, "thread_state": "unsupported"}


def _state(**extra):
    state = {"mode": {"name": "Auto", "slug": "auto"}, "posts": []}
    state.update(extra)
    return state


# ─── The planner ─────────────────────────────────────────────────────────────

def test_a_thread_for_linkedin_is_refused_by_the_turns_destination():
    """No account selected, "a thread for LinkedIn": one post and the plain note."""
    state = _state(_turn_message="write a thread for LinkedIn about tea")
    plan = PostPlan(brief="tea", is_thread=True, thread_parts=4,
                    destination_platform="linkedin", destination_quote="for LinkedIn")
    norm = normalize_plan(state, plan)
    assert norm.is_thread is False and norm.thread_parts is None
    assert norm.total_posts == 1  # a thread is one piece: one post, not the default three
    assert norm.thread_refusal_note == "LinkedIn takes no threads, so each post stands alone."
    assert norm.version_thread is False


def test_a_thread_for_linkedin_with_an_x_account_is_still_refused():
    state = _state(_turn_message="write a thread for LinkedIn about tea", social_connection_platform="x")
    plan = PostPlan(brief="tea", is_thread=True, destination_platform="linkedin",
                    destination_quote="for LinkedIn")
    assert normalize_plan(state, plan).is_thread is False


def test_a_thread_on_x_with_no_destination_stays_a_thread():
    norm = normalize_plan(_state(social_connection_platform="x"), PostPlan(brief="tea", is_thread=True))
    assert norm.is_thread is True and norm.thread_refusal_note == ""


def test_linkedin_main_with_an_x_account_wants_the_thread_as_xs_version():
    state = _state(
        _turn_message="write a 4-part thread about tea",
        social_connection_id=LI, social_connection_platform="linkedin",
        _social_connection_data={"text_limit": 3000},
        social_connection_ids=[LI, XA], **{CONTEXTS_KEY: {XA: X_CONTEXT}},
    )
    norm = normalize_plan(state, PostPlan(brief="tea", is_thread=True, thread_parts=4))
    assert norm.is_thread is False and norm.total_posts == 1
    assert norm.version_thread is True and norm.version_thread_parts == 4
    assert norm.thread_refusal_note == "LinkedIn takes no threads, so its post stands alone."


def test_linkedin_main_alone_wants_no_version_thread():
    state = _state(social_connection_id=LI, social_connection_platform="linkedin",
                   social_connection_ids=[LI])
    norm = normalize_plan(state, PostPlan(brief="tea", is_thread=True))
    assert norm.version_thread is False
    assert norm.thread_refusal_note == "LinkedIn takes no threads, so each post stands alone."


def _fc_norm(platform, quote="add a first comment"):
    state = _state(_turn_message="a post about tea, add a first comment with my link",
                   social_connection_platform=platform)
    return normalize_plan(state, PostPlan(brief="tea", first_comment=True, first_comment_quote=quote))


LINK = "https://postory.io/planner"


def test_a_first_comment_on_linkedin_says_the_link_ends_the_post():
    """The link ended the post under a "First comment:" label and
    the note said "this post has none". The note now says where the link is."""
    norm = _fc_norm("linkedin")
    assert norm.first_comment and norm.first_comment_why == "LinkedIn doesn't allow a first comment"
    post = {"post": f"Tea is good.\n\n{LINK}", "parts": None}
    assert first_comment_note(norm, [post]) == (
        "LinkedIn doesn't allow a first comment, so the link is at the end of the post.")
    assert first_comment_note(norm, [{"post": "Tea is good.", "parts": None}]) == (
        "LinkedIn doesn't allow a first comment, so the post has none.")


def test_a_first_comment_on_linkedin_tells_the_writer_no_label():
    norm = _fc_norm("linkedin")
    brief = link_brief_section(norm)
    assert "goes inside `text`, at its end" in brief
    assert "LinkedIn doesn't allow a first comment." in brief and "Never label the link" in brief
    assert "Never label" not in link_brief_section(normalize_plan(_state(), PostPlan(brief="tea")))


def test_a_first_comment_on_x_says_the_link_is_in_the_reply_part():
    """The link went into part 2 and the note sent the user to the
    post editor's First comment — a second copy of the link."""
    norm = _fc_norm("x")
    assert norm.first_comment and norm.first_comment_why == ""
    post = {"post": "Tea is good.", "parts": ["Tea is good.", f"Read more:\n{LINK}"]}
    assert first_comment_note(norm, [post]) == (
        "The chat adds no first comment; the link is in part 2, a reply under the post.")
    assert "a part card's \"Add comment / post\"" in first_comment_note(norm, [{"post": "Tea.", "parts": None}])
    assert first_comment_note(norm, [{"post": f"Tea {LINK} is good.", "parts": None}]) == (
        "The chat adds no first comment; the link is in the post itself.")


def test_an_unquoted_first_comment_says_nothing():
    norm = _fc_norm("x", quote="a comment under it")
    assert not norm.first_comment
    assert first_comment_note(norm, [{"post": "Tea.", "parts": None}]) == ""


# ─── THREAD_EDIT on a network with no threads ────────────────────────────────

def _thread_plan(*ops):
    return ThreadEditPlan.model_validate({"operations": list(ops)})


def test_a_thread_edit_adding_parts_on_linkedin_is_refused():
    state = _state(social_connection_platform="linkedin",
                   posts=[{"id": "p1", "post": "One post.", "parts": None}])
    plan = _thread_plan({"post_id": "p1", "action": "add", "content": "Part two."})
    assert no_thread_refusal(state, plan) == "LinkedIn takes no threads, so the post stays one post."


def test_a_thread_edit_on_x_or_removing_parts_on_linkedin_goes_through():
    posts = [{"id": "p1", "post": "One.", "parts": ["One.", "Two."]}]
    add = _thread_plan({"post_id": "p1", "action": "add", "content": "Three."})
    assert no_thread_refusal(_state(social_connection_platform="x", posts=posts), add) == ""
    remove = _thread_plan({"post_id": "p1", "action": "remove", "index": 2})
    assert no_thread_refusal(_state(social_connection_platform="linkedin", posts=posts), remove) == ""


def test_a_thread_for_x_in_a_chat_whose_main_account_takes_none_is_xs_thread():
    """qa D1: "a thread for X" with Pinterest (here LinkedIn) the main account — the destination alone decides."""
    from app.agents.graph.pipeline.network_rules import no_thread_platform

    state = _state(_turn_message="write a thread for X about tea", social_connection_id=LI,
                   social_connection_platform="linkedin")
    plan = PostPlan(brief="tea", is_thread=True, thread_parts=4, destination_platform="x",
                    destination_quote="for X")
    norm = normalize_plan(state, plan)
    assert norm.is_thread is True and norm.thread_refusal_note == ""
    # No destination: the main account decides, as before.
    assert no_thread_platform(_state(social_connection_platform="linkedin")) == "linkedin"


def test_adding_parts_to_a_post_on_its_own_x_account_goes_through_in_a_linkedin_chat():
    """qa D1: a post whose own account is X becomes a thread there; one on the chat's LinkedIn account does not."""
    from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY

    accounts = [{"id": LI, "platform": "linkedin"}, {"id": XA, "platform": "x"}]
    on_x = {"id": "p1", "post": "One.", "social_connection_id": XA, "accounts_set": True}
    on_main = {"id": "p2", "post": "One."}
    state = _state(social_connection_id=LI, social_connection_platform="linkedin", posts=[on_x, on_main],
                   **{CONNECTED_ACCOUNTS_KEY: accounts})
    assert no_thread_refusal(state, _thread_plan({"post_id": "p1", "action": "add", "content": "Two."})) == ""
    assert no_thread_refusal(state, _thread_plan({"post_id": "p2", "action": "add", "content": "Two."})) == \
        "LinkedIn takes no threads, so the post stays one post."


def test_a_post_on_x_that_also_goes_to_pinterest_still_takes_parts():
    """Walk: an X post also marked for Pinterest was refused as "Pinterest takes no threads" — today the
    post's main account is judged; Pinterest's own version stays one post."""
    from app.agents.shared.connected_accounts import CONNECTED_ACCOUNTS_KEY

    pin = "33333333-3333-3333-3333-333333333333"
    accounts = [{"id": XA, "platform": "x"}, {"id": pin, "platform": "pinterest"}]
    both = {"id": "p1", "post": "One.", "accounts_set": True, "per_connection_settings": {pin: {"target": True}}}
    state = _state(social_connection_id=XA, social_connection_platform="x", posts=[both],
                   **{CONNECTED_ACCOUNTS_KEY: accounts})
    assert no_thread_refusal(state, _thread_plan({"post_id": "p1", "action": "add", "content": "Two."})) == ""


# ─── Network names ───────────────────────────────────────────────────────────

def test_a_preview_networks_name_is_its_own_not_title_cased():
    """A preview network (hidden from provider_of) still reads as the registry spells it."""
    from app.agents.shared.networks import network_name

    assert network_name("youtube") == "YouTube"
    assert network_name("google_business") == PROVIDERS["google_business"].network_name
    assert "_" not in network_name("google_business")
    assert network_name("twitter") == PROVIDERS["x"].network_name
    assert network_name("myspace") == "Myspace"
    assert network_name(None) == "This network"


# ─── Product facts ───────────────────────────────────────────────────────────

def test_product_facts_name_each_networks_limit_from_the_registry():
    facts = product_facts.build_product_facts()
    for provider in PROVIDERS.values():
        if not provider.paused and provider.release == "public":
            assert f"- {provider.network_name}: " in facts
            assert f"{provider.text.limit:,} characters" in facts
        elif provider.release == "preview":
            # TikTok and Google Business Profile until approved; none writing-only.
            assert f"- {provider.network_name}: " not in facts
    assert "writing destination" not in facts  # Instagram and Facebook public since 2026-12-11
    assert "(25,000 with X Premium)" in facts


def test_product_facts_say_what_linkedin_cannot_do():
    line = next(l for l in product_facts.network_facts().splitlines() if l.startswith("- LinkedIn:"))
    assert line.startswith("- LinkedIn: one post up to 3,000 characters; up to 20 images or one video per post, not mixed.")
    for noun in ("thread parts", "a first comment", "answering replies", "reading your posts back", "post stats"):
        assert noun in line
    facts = product_facts.POSTORY_PRODUCT_FACTS
    assert ("adds follow-up comments as thread parts on X, Threads, Bluesky, Instagram, Facebook, Mastodon, "
            "Telegram and Discord") in facts
    assert "1–120 minutes after the previous part on X, Threads, Bluesky, Mastodon, Telegram and Discord" in facts
    assert "channel data for X, Threads, Bluesky, Instagram, Facebook, TikTok and Pinterest" in facts
    assert "answer received\n  replies on X, Threads, Bluesky, Instagram and Facebook" in facts
    assert "LinkedIn is personal profiles only (no company pages)." in facts


# ─── A network added to the registry needs no other code change ──────────────

class _FakeProvider(NetworkProvider):
    platform = "pixelfed"
    label = "Pixelfed"
    order = 95
    text = TextRules(counting="code_points", limit=500)
    media = MediaRules(max_items_per_part=4, max_images=4, max_videos=1, max_gifs=0, mix_images_and_video=False)
    capabilities = Capabilities()

    def media_rule_line(self) -> str:
        return "Pixelfed: up to 4 images or 1 video per post."


@pytest.fixture
def fake_network(monkeypatch):
    monkeypatch.setitem(PROVIDERS, "pixelfed", _FakeProvider())


def test_a_new_network_appears_in_the_facts_destinations_and_account_check(fake_network):
    facts = product_facts.build_product_facts()
    accounts = next(l for l in facts.splitlines() if l.startswith("Publishing and connected accounts:"))
    assert "Pixelfed" in accounts
    line = next(l for l in facts.splitlines() if l.startswith("- Pixelfed:"))
    assert line.startswith("- Pixelfed: one post up to 500 characters; up to 4 images or 1 video per post.")
    assert "Pixelfed doesn't allow thread parts, a first comment" in line
    state = _state(_turn_message="write a post for Pixelfed")
    assert validated_destination(state, "pixelfed", "for Pixelfed") == "pixelfed"
    assert parse_account_platform({"account_platform": "Pixelfed"}) == "pixelfed"


def test_an_unknown_network_is_no_destination_or_account_platform():
    state = _state(_turn_message="write a post for Myspace")
    assert validated_destination(state, "myspace", "for Myspace") is None
    assert parse_account_platform({"account_platform": "myspace"}) == ""
    assert parse_account_platform({"account_platform": "twitter"}) == "x"


# ─── account_check ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("uk", [False, True])
def test_no_analytics_reads_as_its_own_line_never_under_what_postory_can_do(uk, monkeypatch):
    """The LinkedIn no-analytics line sat under "What Postory can do:"."""
    from app.agents.graph.pipeline import account_check

    monkeypatch.setattr(account_check, "is_ukrainian", lambda state: uk)
    li = account_check.build_account_check_reply(_state(social_connection_platform="linkedin"))
    x = account_check.build_account_check_reply(_state(social_connection_platform="x"))
    header = "Що є в Postory:" if uk else "What Postory can do:"
    assert header not in li and "\n\nPostory" in li and "LinkedIn" in li
    assert header in x and "/analytics" in x
