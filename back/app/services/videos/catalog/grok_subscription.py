"""Grok Imagine Video on the user's own SuperGrok plan: on a local run made through the bridge's
``/video`` job (``videos.subscription``) at 0 credits, never OpenRouter; listed only while its provider is enabled for
the user (the registry's ``VIDEO_MODELS``). 12-05 on SuperGrok: 6 or 10 s at 720p, sound on or off, up to 3 photos; a
6 s 16:9 clip took ~40 s to draw and ~2 min from the request to the stored clip."""

from decimal import Decimal

from app.services.videos.catalog.base import ASPECTS, FIRST_FRAME, PerSecondPricing, VideoModel

#: The bridge's ``/video`` deadline (s) when a card names none, and the longest one may name: its poll budget leaves
#: the store minutes inside ``pipeline.POLL_DEADLINE`` (60 min from the submit).
TIMEOUT_S = 840
MAX_TIMEOUT_S = 840
#: The most images (start frame, then reference photos) the bridge's ``/video`` takes (``local_ai/README.md``).
MAX_IMAGES = 3

CARD = VideoModel(
    id="grok-subscription-video",
    label="Grok Imagine Video (subscription)",
    summary="On your Grok plan: 6 or 10 s at 720p, with or without sound.",
    chat_key="grok_imagine_video",
    short_label="Grok (plan)",
    maker="x-ai",
    family="Grok Imagine",
    roles=(),
    pick="free on their own Grok plan (a local run): 6 or 10 s at 720p",
    badges=("sound",),
    people_ok=True,
    # The opening frame: Grok's image_to_video starts on it (live 12-05: "a video from this picture").
    frames=(FIRST_FRAME,),
    aspects=ASPECTS,
    durations=(6, 10),
    resolutions=("720p",),
    # Sound off: Grok always makes sound, so the stored clip loses its sound track (videos.subscription._silenced).
    sound="optional",
    default_duration=6,
    default_resolution="720p",
    prompt_format="paragraph",
    notes=(("2026-12-05", "Made on their own Grok plan: free here, and it takes no reference video, audio or continuation."),),
    takes_reference_photos=True,
    max_reference_photos=3,
    pricing=PerSecondPricing(rates={("720p", s): Decimal("0") for s in (True, False)}),
    price_source="",
    checked_at="2026-12-05",
    subscription="grok",
    timeout_s=TIMEOUT_S,
    expected=(90.0, 5.0),
)
