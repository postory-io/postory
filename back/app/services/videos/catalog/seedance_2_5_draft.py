"""Seedance 2.5 Draft: our card over ``bytedance/seedance-2.5`` held to 480p — a cheap
take, the one they keep recreated at 1080p by an upscaler (video-draft-and-upscale.md: 480p $0.103/s + Flux $0.07/s
against a direct 1080p $0.569/s at 9:16)."""

from decimal import Decimal

from app.services.videos.catalog.base import SeedanceTokenPricing, VideoModel
from app.services.videos.catalog.seedance import COMMON

CARD = VideoModel(
    id="bytedance/seedance-2.5-draft",
    api_id="bytedance/seedance-2.5",
    label="Seedance 2.5 Draft",
    summary="Seedance 2.5 as a cheap 480p draft: keep the take you like, then recreate it in 1080p and save most of "
            "the price.",
    chat_key="seedance-2.5-draft",
    short_label="Seedance Draft",
    roles=("draft",),
    pick="a cheap 480p take of a Seedance 2.5 scene; the take they keep is recreated in 1080p",
    badges=("end_frame", "sound", "long"),
    durations=tuple(range(4, 31)),
    resolutions=("480p",),
    default_resolution="480p",
    pricing=SeedanceTokenPricing(rates={"480p": Decimal("0.0000107")}, reference_rates={"480p": Decimal("0.0000064")}),
    published={"video_tokens": "0.0000107", "video_tokens_with_video_input": "0.0000064"},
    expected=(67.5, 6.75),
    checked_at="2026-12-06",
    **COMMON,
)
