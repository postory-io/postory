"""The product facts follow whom the turn acts for.

A network in preview (Google Business Profile; Instagram and Facebook until Meta approved
them, TikTok until its review) is a publishing network for an admin or app reviewer and writing-only for
everyone else. A sheet built once with no user would tell a reviewer with a
Facebook Page "Facebook is a writing destination only" and refuse their Page's
comments. Two variants, never one per user (prompt cache).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agents.shared import product_facts
from app.services.networks.registry import PROVIDERS, acting_for

#: The chat's graph runs on a catalogue row.
pytestmark = pytest.mark.usefixtures("model_rows")

REVIEWER = SimpleNamespace(is_admin=False, is_app_reviewer=True)
ADMIN = SimpleNamespace(is_admin=True, is_app_reviewer=False)
PLAIN = SimpleNamespace(is_admin=False, is_app_reviewer=False)
PREVIEW = [p for p in PROVIDERS.values() if p.release == "preview" and not p.paused]


def _media(provider) -> str:
    return provider.media_rule_line().removeprefix(f"{provider.network_name}: ").rstrip(".")


@pytest.mark.parametrize("viewer", [REVIEWER, ADMIN], ids=["reviewer", "admin"])
def test_a_reviewer_or_admin_reads_the_preview_networks_as_publishing(viewer):
    assert {p.platform for p in PREVIEW} == {"google_business", "snapchat"}
    with acting_for(viewer):
        networks = product_facts.network_facts()
        facts = product_facts.turn_product_facts()
    assert facts == product_facts.PREVIEW_PRODUCT_FACTS
    assert networks in facts
    assert ("Publishing and connected accounts: X (Twitter), Threads, Bluesky, LinkedIn, "
            "Instagram, Facebook, TikTok, YouTube, Pinterest, Snapchat, Google Business Profile, Mastodon, "
            "Telegram and Discord.") in networks
    for provider in PREVIEW:
        line = next(l for l in networks.splitlines() if l.startswith(f"- {provider.network_name}: "))
        assert line.startswith(
            f"- {provider.network_name}: one post up to {provider.text.limit:,} characters; {_media(provider)}.")
    assert "writing destination" not in facts
    assert "answer received\n  replies on X, Threads, Bluesky, Instagram and Facebook." in facts


def test_a_plain_users_facts_are_the_sheet_every_static_prompt_holds():
    with acting_for(PLAIN):
        plain = product_facts.turn_product_facts()
        rebuilt = product_facts.build_product_facts()
    assert plain is product_facts.POSTORY_PRODUCT_FACTS
    assert rebuilt == product_facts.POSTORY_PRODUCT_FACTS == product_facts.build_product_facts()
    assert product_facts.turn_product_facts() is product_facts.POSTORY_PRODUCT_FACTS
    facts = product_facts.POSTORY_PRODUCT_FACTS
    assert ("Publishing and connected accounts: X (Twitter), Threads, Bluesky, LinkedIn, "
            "Instagram, Facebook, TikTok, YouTube, Pinterest, Mastodon, Telegram and Discord.") in facts
    assert "- YouTube: one post up to 5,000 characters; one video" in facts
    assert "- Pinterest: one post up to 500 characters; 1–5 images or one video per Pin" in facts
    assert "- Google Business Profile: " not in facts
    # Public since Meta's approval.
    assert "writing destination" not in facts
    assert "- Facebook: " in facts and "- Instagram: " in facts
    assert "Facebook is Pages only (no personal profiles)." in facts
    assert "Instagram is professional accounts only (Business or Creator)." in facts
    assert "answer received\n  replies on X, Threads, Bluesky, Instagram and Facebook." in facts


class _Request:
    def __init__(self, system):
        self.config = SimpleNamespace(system_instruction=system)


@pytest.mark.parametrize("viewer, swapped", [(REVIEWER, True), (ADMIN, True), (PLAIN, False), (None, False)])
def test_the_callback_gives_only_a_preview_turn_the_preview_sheet(viewer, swapped):
    system = f"You are the assistant.\n\n{product_facts.POSTORY_PRODUCT_FACTS}\n\n## Rules"
    request = _Request(system)
    with acting_for(viewer):
        assert product_facts.preview_facts_callback(None, request) is None
    want = system.replace(product_facts.POSTORY_PRODUCT_FACTS, product_facts.PREVIEW_PRODUCT_FACTS)
    assert request.config.system_instruction == (want if swapped else system)


def test_the_consultant_swaps_its_static_sheet_in_a_preview_turn():
    from app.agents.graph.consultant import CONSULTANT_STATIC_INSTRUCTION, create_consultant_agent

    agent = create_consultant_agent(None)
    assert agent.static_instruction == CONSULTANT_STATIC_INSTRUCTION
    assert product_facts.POSTORY_PRODUCT_FACTS in agent.static_instruction
    assert product_facts.preview_facts_callback in agent.canonical_before_model_callbacks


def test_the_studio_reply_swaps_its_static_sheet_in_a_preview_turn():
    from app.agents.graph.studio_reply import STUDIO_REPLY_STATIC_INSTRUCTION, create_studio_reply_agent

    agent = create_studio_reply_agent()
    assert agent.static_instruction == STUDIO_REPLY_STATIC_INSTRUCTION
    assert product_facts.POSTORY_PRODUCT_FACTS in STUDIO_REPLY_STATIC_INSTRUCTION
    assert product_facts.preview_facts_callback in agent.canonical_before_model_callbacks


@pytest.mark.db
def test_a_reviewers_facebook_page_is_a_channel_to_answer_comments_on(db, meta_preview):
    """Facebook put back in preview (public since 2026-12-11)."""
    from app.agents.tools.reply_tools import _channels
    from tests.factories import make_user
    from tests.factories.connections import make_connection

    reviewer = make_user(db, is_app_reviewer=True)
    page = make_connection(db, reviewer, platform="facebook", platform_username="Reviewer Page")
    plain = make_user(db)
    plain_page = make_connection(db, plain, platform="facebook")
    db.commit()

    with acting_for(REVIEWER):
        assert [c["id"] for c in _channels(str(reviewer.id), [str(page.id)], "")] == [str(page.id)]
        assert [c["id"] for c in _channels(str(reviewer.id), [], str(page.id))] == [str(page.id)]
    with acting_for(PLAIN):
        assert _channels(str(plain.id), [str(plain_page.id)], "") == []


