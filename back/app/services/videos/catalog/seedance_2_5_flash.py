"""Seedance 2.5 Flash (``bytedance/seedance-2.5-flash``): Seedance 2.5 for about a third less and faster, up to 720p.
Taken off the list: this card is the record of its facts alone; nothing reads it, and the registry's
``RETIRED`` names what stands in for it."""

from decimal import Decimal

from app.services.videos.catalog.base import SeedanceTokenPricing, VideoModel
from app.services.videos.catalog.seedance import COMMON

CARD = VideoModel(
    id="bytedance/seedance-2.5-flash",
    label="Seedance 2.5 Flash",
    summary="Seedance for less and faster: products, food, places, a photo brought to life. No real people in photos.",
    chat_key="seedance-2.5-flash",
    short_label="Seedance Flash",
    roles=(),
    pick="what Seedance 2.5 makes, for less and faster, up to 720p: simpler scenes",
    badges=("end_frame", "sound", "long"),
    durations=tuple(range(4, 31)),
    resolutions=("480p", "720p"),
    default_resolution="480p",
    pricing=SeedanceTokenPricing(
        rates={"480p": Decimal("0.000007"), "720p": Decimal("0.000007")},
        reference_rates={"480p": Decimal("0.0000043"), "720p": Decimal("0.0000043")},
    ),
    published={"video_tokens": "0.000007", "video_tokens_without_audio": "0.000007",
               "video_tokens_with_video_input": "0.0000043"},
    # 480p 4 s 63 s on average (52-83, n=12).
    expected=(45.0, 4.5),
    checked_at="2026-12-02",
    **COMMON,
)
