"""Grok Imagine Video 1.5 Lite (``x-ai/grok-imagine-video-1.5-lite``): the model for real people — Seedance refuses
any real person's photo — and the cheapest quick clip (cheaper, longer and squarer than Veo 3.1 Lite,
which it replaced)."""

from decimal import Decimal

from app.services.videos.catalog.base import (
    ASPECTS, CONTINUE_BY_FRAME, FIRST_FRAME, PerSecondPricing, VideoModel,
)

CARD = VideoModel(
    id="x-ai/grok-imagine-video-1.5-lite",
    label="Grok Imagine Lite",
    summary="Real people from their photo, and the cheapest quick clip: up to 15 s.",
    chat_key="grok-imagine-lite",
    short_label="Grok Lite",
    maker="x-ai",
    family="Grok Imagine",
    roles=("people", "cheap"),
    pick="a real person from their photo as the start frame (them talking to camera), or the cheapest quick shot or "
         "one picture brought to life",
    badges=("people", "sound"),
    people_ok=True,
    frames=(FIRST_FRAME,),
    aspects=ASPECTS,
    durations=tuple(range(1, 16)),
    resolutions=("480p", "720p", "1080p"),
    sound="optional",
    default_duration=4,
    default_resolution="720p",
    prompt_format="paragraph",
    notes=(
        ("2026-12-02", "Takes a real person's photo as the start frame. It makes its own voice: describe the voice in words."),
        ("2026-12-09", "Continuing a clip it starts on the clip's last frame, at its own look and voice."),
        ("2026-12-09", "Parts of one video go at 720p: at 480p a clip that starts on a frame comes out smaller than one "
                       "from text, and the two cannot be joined."),
    ),
    continues_by=CONTINUE_BY_FRAME,
    pricing=PerSecondPricing(
        # Silent costs the same (a 2 s 480p clip with sound off billed $0.04).
        rates={(r, s): Decimal(usd) for r, usd in (("480p", "0.02"), ("720p", "0.03"), ("1080p", "0.14"))
               for s in (True, False)},
        per_image=Decimal("0.01"),
    ),
    published={"cents_per_image_input": "1", "cents_per_video_output_second_480p": "2",
               "cents_per_video_output_second_720p": "3",
               "cents_per_video_output_second_1080p": "14"},
    # Made 12-03 (480p 9:16 is 480 x 848, not 854); the rest unmeasured, so shown with no size.
    output_sizes={("480p", "9:16"): (480, 848), ("480p", "1:1"): (480, 480), ("720p", "9:16"): (720, 1280)},
    # 480p/720p 1-4 s 37-42 s (n=16).
    expected=(35.0, 1.0),
    checked_at="2026-12-02",
)
