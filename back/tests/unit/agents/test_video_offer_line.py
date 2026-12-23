"""A started video's reply line: a local subscription's clip (0 credits) reads free, never "up to 0 credits";
an API clip at 0 credits (this server's own key pays) names no price and never reads free
(a copy whose cloud charged 9 credits said "free")."""
from app.agents.graph.pipeline.video_offer_card import offer_line
from app.services.llm.local_ai_contracts import SUBSCRIPTION_VIDEO_MODELS


def test_a_paid_clip_names_its_most():
    assert offer_line({"video": {"price_credits": 9, "model": "x-ai/grok-imagine-video"}}).startswith(
        "Making video · up to 9 credits · about ")


def test_the_time_is_this_clips_own():
    # MEDIA-14: "1–5 min" stood over a clip of 40 s and one of half an hour.
    def line(model, seconds, resolution):
        return offer_line({"video": {"price_credits": 9, "model": model, "duration_s": seconds, "resolution": resolution}})

    assert line("x-ai/grok-imagine-video-1.5-lite", 4, "480p").endswith("about 40 s")
    assert line("alibaba/happywan", 45, "1080p").endswith("about 27 min")


def test_a_subscription_clip_reads_free():
    model = next(iter(SUBSCRIPTION_VIDEO_MODELS))
    assert offer_line({"video": {"price_credits": 0, "model": model}}).startswith("Making video · free (subscription) · about ")


def test_an_api_clip_at_no_price_never_reads_free():
    line = offer_line({"video": {"price_credits": 0, "model": "x-ai/grok-imagine-video"}})
    assert line.startswith("Making video · about ") and "free" not in line and "credits" not in line
