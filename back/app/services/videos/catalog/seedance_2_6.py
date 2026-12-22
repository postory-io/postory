"""Seedance 2.6 (``bytedance/seedance-2.6``): the main model — the best quality, up to 1080p and 30 s. In
Seedance 2.5's place: the same frames, references and sound, about 9% dearer, slower, and
no 480p, which stays Seedance 2.5 Draft's. Its 1080p comes as
10-bit HEVC and is stored as H.264 (``encode.playable``). It makes 4K too, which we do not offer."""

from decimal import Decimal

from app.services.videos.catalog.base import SeedanceTokenPricing, VideoModel
from app.services.videos.catalog.seedance import COMMON

CARD = VideoModel(
    id="bytedance/seedance-2.6",
    label="Seedance 2.6",
    summary="Best quality: ads, cinematic shots, complex motion, up to 30 s. No real people in photos.",
    chat_key="seedance-2.6",
    short_label="Seedance 2.6",
    roles=("main",),
    pick="anything realistic, several shots in one clip, Elements, sound or dialogue: the best quality, up to 1080p",
    badges=("end_frame", "sound", "long"),
    durations=tuple(range(4, 31)),
    resolutions=("720p", "1080p"),
    default_resolution="720p",
    pricing=SeedanceTokenPricing(
        rates={"720p": Decimal("0.0000117"), "1080p": Decimal("0.0000128")},
        reference_rates={"720p": Decimal("0.000007"), "1080p": Decimal("0.0000077")},
    ),
    published={"video_tokens": "0.0000117", "video_tokens_1080p": "0.0000128", "video_tokens_4k": "0.0000052",
               "video_tokens_without_audio": "0.0000117",
               "video_tokens_with_video_input": "0.000007",
               "video_tokens_1080p_with_video_input": "0.0000077",
               "video_tokens_4k_with_video_input": "0.0000032"},
    # Our runs of 12-22: 720p 4 s 202 s and 12 s 325 s, 1080p 4 s 148 s (no slower than 720p, so no factor).
    expected=(140.0, 15.5),
    # A long 1080p clip can run past the fitted 20 minutes; a clip given up on is still billed to us.
    timeout_s=3300,
    checked_at="2026-12-22",
    **{**COMMON, "resolution_factor": {"720p": 1.0, "1080p": 1.0}},
)
