"""Seedance 2.6 Flash (``bytedance/seedance-2.6-flash``): Seedance 2.6 for less than half the price and
several times faster, up to 1080p. In Seedance 2.5 Draft's place: 720p for what the draft's
480p cost. Seen worse than 2.6: small print, a label turning to garble for a moment (n=1)."""

from decimal import Decimal

from app.services.videos.catalog.base import SeedanceTokenPricing, VideoModel
from app.services.videos.catalog.seedance import COMMON

CARD = VideoModel(
    id="bytedance/seedance-2.6-flash",
    label="Seedance 2.6 Flash",
    summary="Seedance 2.6 for less than half the price and faster, up to 30 s; small print can blur. No real people in "
            "photos.",
    chat_key="seedance-2.6-flash",
    short_label="Seedance Flash",
    roles=("fast",),
    pick="what Seedance 2.6 makes, for less than half the price and faster, up to 1080p; small print can blur",
    badges=("end_frame", "sound", "long"),
    durations=tuple(range(4, 31)),
    resolutions=("720p", "1080p"),
    default_resolution="720p",
    pricing=SeedanceTokenPricing(
        rates={"720p": Decimal("0.0000047"), "1080p": Decimal("0.0000042")},
        reference_rates={"720p": Decimal("0.0000028"), "1080p": Decimal("0.0000025")},
    ),
    published={"video_tokens": "0.0000047", "video_tokens_1080p": "0.0000042",
               "video_tokens_without_audio": "0.0000047",
               "video_tokens_with_video_input": "0.0000028",
               "video_tokens_1080p_with_video_input": "0.0000025"},
    # Our runs of 12-25: 720p 12 s 68 s; 1080p 4 s, a continued clip, 132 s.
    expected=(40.0, 2.4),
    checked_at="2026-12-25",
    **{**COMMON, "notes": (*COMMON["notes"], ("2026-12-25", "Flash alone: small print and labels can turn to garble for a moment.")), "resolution_factor": {"720p": 1.0, "1080p": 2.6}},
)
