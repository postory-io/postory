"""The changers (``videos.change``): the same clip, its motion, camera, length and sound kept, with what
the words (and photos) ask changed. Probed 12-07 on a stored 3 s 9:16 clip (video-generation.md → Change something in
a video): FLUX Video Edit swapped a bucket of flowers for sunflowers from words alone, $0.09 in ~60 s; Kling 4 Flash
swapped the man for the woman of a reference photo, same motion, ~$0.38."""

from decimal import Decimal

from app.services.videos.catalog.base import Changer

FLUX = Changer(
    key="flux", id="black-forest-labs/flux-video-edit", label="FLUX Video Edit",
    summary="Change what your words say: add, remove or swap a thing, restyle the scene. Cheap.",
    maker="black-forest-labs", provider="openrouter",
    # 3 ¢ per output second.
    rate=Decimal("0.03"), max_photos=0, min_seconds=1, max_seconds=15, min_side=0, expected=(40.0, 4.0),
)
KLING = Changer(
    key="kling", id="kling/v4/flash/video-to-video", label="Kling 4 Flash Edit",
    summary="Swap a person or a thing for the one in your photo, same motion. Takes photos.",
    maker="kling", provider="fal",
    # $0.063 × (output + input seconds), the output the input's length, so twice it. Photos up to 10, held at 4.
    rate=Decimal("0.126"), max_photos=4, min_seconds=3, max_seconds=20,
    # Kling refuses a frame side under 700 px: a smaller clip is scaled to a 720 short side first.
    min_side=700, expected=(60.0, 8.0),
)
