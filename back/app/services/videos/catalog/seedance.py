"""What every Seedance card shares (ByteDance's Seedance 2.5 and 2.6 on OpenRouter): its options, its reference limits,
how it continues a clip and what is true of it alone (video-generation.md)."""

from __future__ import annotations

from app.services.videos.catalog.base import ASPECTS, CONTINUE_BY_REFERENCE, FIRST_FRAME, LAST_FRAME, continue_lead

#: The longest prompt: a multi-shot scene written block by block runs 3-10 thousand characters.
PROMPT_MAX = 10000

NOTES = (
    ("2026-12-12", "Refuses any photo of a real person: an upload, any edit of one, a still cut from a clip with a person in "
                   "it, and any reference video with a real person in it (2026-12-27). A person Seedream drew from words alone passes, saved as an Element; any edit of that drawing does "
                   "not."),
    ("2026-12-05", "A photorealistic person with no reference can be refused as possibly copyrighted: give a drawn reference "
                   "Element."),
    ("2026-12-09", "Beside a start or end frame it drops every reference photo, video and audio unsaid: one clip takes a "
                   "frame or references, never both."),
    ("2026-12-27", "Its maker's advice: concise, nothing said twice; looks shown by reference photos rather than long words; "
                   "exact seconds are followed only loosely. Marks it reads: {speech}, <sounds>, (music)."),
    ("2026-12-09", "Speaks new words in the voice of reference audio (a Voice Element), lips synced, and moves to reference "
                   "music."),
    ("2026-12-16", "Continuing a clip it extends the clip itself, so the person in it stays; of a clip past 15 s it follows "
                   "the last 15 s."),
)

#: Every Seedance card's shared fields (the card adds its id, names, rates and lengths).
COMMON = dict(
    maker="bytedance", family="Seedance", people_ok=False, frames=(FIRST_FRAME, LAST_FRAME), aspects=ASPECTS,
    sound="optional", default_duration=5, prompt_format="blocks", prompt_max=PROMPT_MAX, notes=NOTES,
    provider_options={"seed": {"watermark": False}, "byteplus": {"watermark": False}},
    takes_reference_video=True, max_reference_videos=3, max_reference_seconds=15,
    takes_reference_photos=True, max_reference_photos=9,
    takes_reference_audio=True, max_reference_audios=3, max_reference_audio_seconds=15,
    # Seedance reads the task from the prompt, and an extension it reads takes ``ratio: adaptive`` (real calls 12-09).
    continues_by=CONTINUE_BY_REFERENCE, continue_lead=continue_lead("reference video 1"),
    continue_options={"byteplus": {"ratio": "adaptive"}},
    confirm_first=True,
    # Token-priced: a bigger frame is more tokens, so more time (480p is the measured base).
    resolution_factor={"480p": 1.0, "720p": 1.3, "1080p": 1.8},
)
