"""A started video's reply line: a local subscription's clip (0 credits) reads free, never "up to 0 credits";
an API clip at 0 credits (this server's own key pays) names no price and never reads free
(a copy whose cloud charged 9 credits said "free")."""
from app.agents.graph.pipeline.video_offer_card import offer_line
from app.services.llm.local_ai_contracts import SUBSCRIPTION_VIDEO_MODELS


def test_a_paid_clip_names_its_most():
    assert offer_line({"video": {"price_credits": 9, "model": "x-ai/grok-imagine-video"}}) == \
        "Making video · up to 9 credits · 1–5 min"


def test_a_subscription_clip_reads_free():
    model = next(iter(SUBSCRIPTION_VIDEO_MODELS))
    assert offer_line({"video": {"price_credits": 0, "model": model}}) == "Making video · free (subscription) · 1–5 min"


def test_an_api_clip_at_no_price_never_reads_free():
    assert offer_line({"video": {"price_credits": 0, "model": "x-ai/grok-imagine-video"}}) == "Making video · 1–5 min"
