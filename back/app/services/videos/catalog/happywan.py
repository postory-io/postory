"""HappyWan (``alibaba/happywan``, Alibaba): takes a real person's photo beside other photos and a voice —
Seedance refuses one — runs to 45 s in one take and costs less than half of Seedance 2.6; slower (minutes a clip).
Made on OpenRouter (fal lists the same price and can do nothing more)."""

from decimal import Decimal

from app.services.videos.catalog.base import (
    ASPECTS, CONTINUE_BY_REFERENCE, FIRST_FRAME, LAST_FRAME, PerSecondPricing, VideoModel,
    continue_lead,
)

_RATES = {"480p": Decimal("0.05"), "720p": Decimal("0.1"), "1080p": Decimal("0.2")}

CARD = VideoModel(
    id="alibaba/happywan",
    label="HappyWan",
    summary="Real people from their own photo, beside your product, place and voice. Up to 45 s in one take. Slower: about "
            "4 minutes for a short clip, up to 30 for a long 1080p one; small print can blur.",
    chat_key="happywan",
    short_label="HappyWan",
    maker="alibaba",
    family="HappyWan",
    roles=("ugc", "avatar", "copy"),
    pick="a UGC video, one person talking to the camera; a real person from their photo together with a product, a place or a voice; one take up to 45 s; a realistic "
         "scene for less than half of Seedance 2.6, when a wait of several minutes is fine",
    badges=("people", "end_frame", "sound", "long"),
    people_ok=True,
    frames=(FIRST_FRAME, LAST_FRAME),
    aspects=ASPECTS,
    durations=tuple(range(2, 46)),
    resolutions=("480p", "720p", "1080p"),
    sound="optional",
    default_duration=4,  # a short, cheap default clip
    default_resolution="480p",  # the default model drafts cheap
    prompt_format="blocks",
    prompt_max=10000,
    notes=(
        ("2026-12-13", "Takes a real person's photo, as a reference or as the start frame, beside photos of products and "
                       "places and a voice: the one to name when Seedance refuses a person, and for a real person's avatar "
                       "(their photo saved as a character Element, the same face in every clip)."),
        ("2026-12-13", "Beside a start or end frame it takes no reference: one clip takes a frame or references, never both."),
        ("2026-12-27", "Reads plain language: an overview, what each reference photo is for, the setting, then the shots with "
                       "their seconds. What holds for the whole clip is said once; what a photo shows is not described "
                       "again. Too much in one clip squeezes the actions and the speech; too little leaves it to improvise."),
        ("2026-12-27", "Speech goes in \"quotes\" or {braces} after who says it, sounds in <angle brackets>. It adds sound "
                       "of its own where none is written: \"No music\" when none is wanted."),
        ("2026-12-27", "Speaks new words in the voice of reference audio, lips synced. 2.5-3 words a second sound natural; "
                       "past about 5 the last words are lost."),
        ("2026-12-27", "Makes up to 45 s in one take, but a long take more often has a slip somewhere: when one "
                       "comes out broken, parts of 10-15 s, joined, are the way to remake it."),
        ("2026-12-27", "Copies a reference video shot for shot: the framing, camera, motion, cuts and timing, the sounds on "
                       "the same seconds and, of a person talking, the words, the lips and the voice. It changes only "
                       "what the prompt names, several things at once, and takes a clip with a real person in it. "
                       "Large captions in the clip come out readable and in place; asked to go, some stay."),
        ("2026-12-13", "Continuing a clip it extends the clip itself, of one past 15 s its last 15 s, and those seconds are "
                       "paid too; that clip goes alone and keeps its person, place and voice by itself: with a voice "
                       "sample, a photo or an Element beside it the scene starts over instead of going on."),
        ("2026-12-13", "Weak at small print and at fine work of the hands: a large label, one hand action at a time."),
        ("2026-12-13", "Slow: a short clip takes about 4 minutes, a long 1080p one up to half an hour."),
    ),
    # It takes 50 photos, 10 videos and 10 audios; our requests carry at most 12, 5 and 5 (``schemas/videos.py``).
    takes_reference_photos=True, max_reference_photos=12,
    takes_reference_video=True, max_reference_videos=5, max_reference_seconds=45,
    takes_reference_audio=True, max_reference_audios=5, max_reference_audio_seconds=45,
    reference_names=("Image", "Video", "Audio"),
    # Alibaba's own guide marks speech and sounds its own way; ours are the blocks format's (video_director.py).
    prompt_lead=("Words in {curly braces} are spoken aloud exactly as written; words in <angle brackets> are sounds to "
                 "hear, never spoken. "),
    continues_by=CONTINUE_BY_REFERENCE,
    continue_task="extend",
    continue_lead=continue_lead("Video 1"),
    confirm_first=True,
    pricing=PerSecondPricing(rates={(r, s): usd for r, usd in _RATES.items() for s in (True, False)},
                             reference_rates=_RATES),
    published={"duration_seconds_480p": "0.05", "duration_seconds_720p": "0.1", "duration_seconds_1080p": "0.2",
               "input_video_seconds_480p": "0.05", "input_video_seconds_720p": "0.1",
               "input_video_seconds_1080p": "0.2"},
    output_sizes={("480p", "9:16"): (480, 854), ("720p", "9:16"): (720, 1280)},
    # 45 s at 1080p may take half an hour; a clip given up on is still billed to us.
    timeout_s=3300,
    # Our takes: 480p 2 s 282 s, 5 s 228 and 260 s, 15 s 315 s, a 4 s continuation 383 s; 720p 20 s 723 s; 1080p not
    # timed yet.
    expected=(200.0, 10.0),
    resolution_factor={"480p": 1.0, "720p": 1.7, "1080p": 2.5},
    checked_at="2026-12-13",
)
