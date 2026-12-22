"""Seedance 2.5 (``bytedance/seedance-2.5``): off the list since 2.6 took its place (the
registry's ``RETIRED``). The card stays for its prices: a self-hosted copy on an older version still makes its 720p and
1080p clips through our gateway (``copies/ai_models.py``), and its 480p is Seedance 2.5 Draft's."""

from decimal import Decimal

from app.services.videos.catalog.base import SeedanceTokenPricing, VideoModel
from app.services.videos.catalog.seedance import COMMON

CARD = VideoModel(
    id="bytedance/seedance-2.5",
    label="Seedance 2.5",
    summary="Best quality: ads, cinematic shots, complex motion, up to 30 s. No real people in photos.",
    chat_key="seedance-2.5",
    short_label="Seedance 2.5",
    roles=(),
    pick="anything realistic, several shots in one clip, Elements, sound or dialogue: the best quality, up to 1080p",
    badges=("end_frame", "sound", "long"),
    durations=tuple(range(4, 31)),
    resolutions=("480p", "720p", "1080p"),
    default_resolution="720p",
    pricing=SeedanceTokenPricing(
        rates={"480p": Decimal("0.0000107"), "720p": Decimal("0.0000107"), "1080p": Decimal("0.0000117")},
        reference_rates={"480p": Decimal("0.0000064"), "720p": Decimal("0.0000064"), "1080p": Decimal("0.000007")},
    ),
    published={"video_tokens": "0.0000107", "video_tokens_1080p": "0.0000117",
               "video_tokens_without_audio": "0.0000107",
               "video_tokens_with_video_input": "0.0000064",
               "video_tokens_1080p_with_video_input": "0.000007"},
    # No runs measured yet: the lighter 2.5 model's x 1.5 (the same tokens).
    expected=(67.5, 6.75),
    checked_at="2026-12-02",
    **COMMON,
)
