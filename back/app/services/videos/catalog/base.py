"""What a video card declares: one AI video model (:class:`VideoModel`), one way to recreate a clip at 1080p
(:class:`Upscaler`) or one way to change something inside a clip (:class:`Changer`),
The networks' pattern (``services/networks/base.py``): a card says everything a model takes, makes, costs and
how it is written for; every surface (the site, the chat and its director, MCP, API v1, n8n) reads the card, never
the model's id. A flag left out means "does not take it", so a forgotten line never opens what a provider refuses.

The registry (``catalog/registry.py``) holds the cards; ``videos/models.py`` is the logic over them (prices, checks,
``GET /api/videos/models``); ``videos/model_facts.py`` writes the words the agent and the prompt writer read.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal, Optional, Union

PRICE_SOURCE = "https://openrouter.ai/api/v1/videos/models"

#: The shapes offered, in the row's order; each model takes a subset.
ASPECTS = ("9:16", "1:1", "16:9")
#: The shape offered first, where a model takes it.
DEFAULT_ASPECT = "9:16"
#: The dialog's length menu (seconds), filtered by the model; MCP/API take any length the model supports.
UI_DURATIONS = (3, 4, 5, 6, 8, 10, 15, 20, 30, 45)
#: The shortest length the dialog offers.
UI_MIN_DURATION = 3
#: Every resolution, smallest first.
RESOLUTIONS = ("480p", "720p", "1080p")
#: ``frame_images[].frame_type`` values.
FIRST_FRAME = "first_frame"
LAST_FRAME = "last_frame"
#: The badges a model row may carry (what it takes: people, an end frame, sound, length).
BADGES = ("people", "end_frame", "sound", "long")
#: What a model is for in our lineup: ``main`` the best quality, ``fast`` the same family cheaper and
#: faster, ``people`` the one that takes a real person's photo (what a
#: refusal of one offers), ``avatar`` the one that takes a real person's photo as a reference, beside a product, a
#: place and a voice, ``copy`` the one that makes a clip again shot for shot from the clip itself, real people in it
#: too, ``cheap`` the cheapest quick clip.
ROLES = ("main", "ugc", "fast", "people", "avatar", "copy", "cheap")
#: How a model continues a clip: ``reference`` — the clip goes in as reference video 1 and the model
#: extends it; ``frame`` — its last frame is the next clip's start frame.
CONTINUE_BY_REFERENCE = "reference"
CONTINUE_BY_FRAME = "frame"


def continue_lead(clip: str) -> str:
    """The line before a continuation's words on a ``reference`` model, ``clip`` the name the model knows it by. It
    says which way time goes: told to keep the source's framing and camera, Seedance 2.5 walked a moving person back
    to the source's first frame (gen; with this line the same call went on)."""
    return (f"Extend {clip} forward in time, one continuous shot with no cut. Open exactly on its last frame, and from "
            "there show only what happens next: people and camera carry on from where they are at that frame, in the "
            f"direction they were moving; never rewind, reverse or replay {clip}, never go back to an earlier position "
            "or framing of it. The same people, place and light, and exactly its colour grade, white balance and "
            "brightness, with no colour or exposure shift. ")


#: The most of a continued clip a ``reference`` model is sent: its last seconds (a continuation needs only where the
#: clip ends, and a reference video's seconds are billed).
CONTINUE_TAIL_SECONDS = 15
#: How its prompt is written (``catalog/guides.py`` holds each format's guide): ``blocks`` — the seven-block
#: multi-shot scene, sent as written; ``paragraph`` — one paragraph.
PROMPT_FORMATS = ("blocks", "paragraph")
#: The longest prompt a model takes when its card names none.
PROMPT_MAX = 2000
#: The ``maker`` keys a card may name: the front shows that maker's logo (``front/src/utils/referenceIcons.ts``).
MAKERS = ("bytedance", "x-ai", "black-forest-labs", "kling", "alibaba")

#: The output size (w, h) OpenRouter lists for Seedance at each resolution × aspect: the token count's base.
SEEDANCE_SIZES: dict[tuple[str, str], tuple[int, int]] = {
    ("480p", "9:16"): (480, 854), ("480p", "1:1"): (640, 640), ("480p", "16:9"): (854, 480),
    ("720p", "9:16"): (720, 1280), ("720p", "1:1"): (960, 960), ("720p", "16:9"): (1280, 720),
    ("1080p", "9:16"): (1080, 1920), ("1080p", "1:1"): (1080, 1080), ("1080p", "16:9"): (1920, 1080),
}
#: Frames per second and tokens per pixel-frame block in Seedance's token count.
SEEDANCE_FPS = 24
SEEDANCE_TOKEN_DIVISOR = 1024


@dataclass(frozen=True)
class PerSecondPricing:
    """USD per output second, keyed by (resolution, sound on), plus a fee per input image and, on a model that takes
    reference videos, their seconds at ``reference_rates`` (keyed by resolution)."""

    rates: dict
    per_image: Decimal = Decimal("0")
    reference_rates: dict = field(default_factory=dict)
    kind: Literal["per_second"] = "per_second"

    def usd(self, *, resolution: str, aspect: str, seconds: int, sound: bool, photos: int,
            reference_seconds: int = 0) -> Decimal:
        rate = self.rates.get((resolution, sound))
        if rate is None:
            raise ValueError(f"no per-second rate for {resolution}, sound {sound}")
        usd = rate * seconds + self.per_image * max(0, photos)
        if reference_seconds:
            reference_rate = self.reference_rates.get(resolution)
            if reference_rate is None:
                raise ValueError(f"no reference-video rate for {resolution}")
            usd += reference_rate * reference_seconds
        return usd


@dataclass(frozen=True)
class SeedanceTokenPricing:
    """USD per token, keyed by resolution; tokens = w × h × 24 × seconds / 1024 at the output size
    (:data:`SEEDANCE_SIZES`).

    With a reference video (``reference_rates``, the catalogue's ``…_with_video_input``) Seedance bills the output's
    seconds AND the reference clips' seconds, both at the output size and at that lower rate: 12-02's real call, 480p
    9:16 4 s with a 5 s reference, cost $0.3735 = (4.04 + 5) s × 9607.5 tokens/s × 4.3e-6."""

    rates: dict
    reference_rates: dict = field(default_factory=dict)
    kind: Literal["seedance_tokens"] = "seedance_tokens"

    @staticmethod
    def tokens(*, resolution: str, aspect: str, seconds: int) -> Decimal:
        size = SEEDANCE_SIZES.get((resolution, aspect))
        if size is None:
            raise ValueError(f"no Seedance size for {resolution} {aspect}")
        w, h = size
        return Decimal(w * h * SEEDANCE_FPS * seconds) / SEEDANCE_TOKEN_DIVISOR

    def usd(self, *, resolution: str, aspect: str, seconds: int, sound: bool, photos: int,
            reference_seconds: int = 0) -> Decimal:
        rate = (self.reference_rates if reference_seconds else self.rates).get(resolution)
        if rate is None:
            raise ValueError(f"no token rate for {resolution}{' with a reference video' if reference_seconds else ''}")
        return self.tokens(resolution=resolution, aspect=aspect, seconds=seconds + reference_seconds) * rate


Pricing = Union[PerSecondPricing, SeedanceTokenPricing]


@dataclass(frozen=True)
class VideoModel:
    """One AI video model's card."""

    #: OpenRouter's id (a subscription model's: its own, ``local_ai_contracts.SUBSCRIPTION_VIDEO_MODELS``).
    id: str
    label: str
    #: The one line under the model: what it is best for.
    summary: str
    #: The name a chat's words and the agent's ``video`` action call it by ("seedance-2.6-flash").
    chat_key: str
    #: Its name on the chat's pill, short ("Seedance Flash").
    short_label: str
    #: Its maker (:data:`MAKERS`): the logo it shows.
    maker: str
    #: Its family's name ("Seedance"): a refusal says "pick a Seedance model".
    family: str
    #: What it is for in the lineup (:data:`ROLES`).
    roles: tuple[str, ...]
    #: When to pick it, one line the director reads ("anything realistic, several shots in one clip …").
    pick: str
    #: From :data:`BADGES`.
    badges: tuple[str, ...]
    #: Takes a photo of a real person.
    people_ok: bool
    #: The ``frame_type`` values it takes, first frame first.
    frames: tuple[str, ...]
    aspects: tuple[str, ...]
    #: Every length (seconds) it takes, shortest first.
    durations: tuple[int, ...]
    resolutions: tuple[str, ...]
    #: ``always``: the clip has sound, no ``generate_audio`` is sent; ``optional``: the user picks.
    sound: Literal["always", "optional"]
    default_duration: int
    default_resolution: str
    pricing: Pricing
    #: How its prompt is written (:data:`PROMPT_FORMATS`).
    prompt_format: Literal["blocks", "paragraph"] = "paragraph"
    #: The longest prompt it takes (characters).
    prompt_max: int = PROMPT_MAX
    #: What is true of this model alone that its flags do not say, as ``(checked, fact)``: how it reads a prompt, what
    #: it refuses, its habits. The one home of what is learned about a model: a new fact is a row here with the day it
    #: was seen or read, a refuted one is taken out. Facts, never directions for one kind of scene.
    notes: tuple[tuple[str, str], ...] = ()
    #: Other names a chat's words may call it by (a retired model's names live in the registry's ``RETIRED``).
    aliases: tuple[str, ...] = ()
    #: The catalogue's ``pricing_skus`` on ``checked_at`` (the weekly drift check's base).
    published: dict = field(default_factory=dict)
    #: ``provider.options`` sent with every request, keyed by provider slug.
    provider_options: dict = field(default_factory=dict)
    #: Takes reference videos (``input_references`` ``video_url``): at most ``max_reference_videos`` clips,
    #: ``max_reference_seconds`` long together.
    takes_reference_video: bool = False
    max_reference_videos: int = 0
    max_reference_seconds: int = 0
    #: Takes reference photos (``input_references`` ``image_url``): things that appear IN the clip.
    takes_reference_photos: bool = False
    max_reference_photos: int = 0
    #: Takes reference audio (``input_references`` ``audio_url``, MP3 / WAV): a sound or a voice the clip follows.
    takes_reference_audio: bool = False
    max_reference_audios: int = 0
    max_reference_audio_seconds: int = 0
    #: How it continues a clip (:data:`CONTINUE_BY_REFERENCE` / :data:`CONTINUE_BY_FRAME`), None: it does not.
    continues_by: Optional[str] = None
    #: The line put before a continuation's words (``reference``: the model reads the task from the prompt).
    continue_lead: str = ""
    #: ``provider.options`` merged in for a continuation (Seedance: ``ratio: adaptive``, no ``aspect_ratio``).
    continue_options: dict = field(default_factory=dict)
    #: OpenRouter's ``task`` for a continuation of the clip alone ("extend"), where the model reads the job from it; ""
    #: sends none.
    continue_task: str = ""
    #: What the model calls its reference files — ``(photo, video, audio)``, as ("Image", "Video", "Audio") — where
    #: its maker's guide names them so: one line before the prompt ties our "reference photo 1" to its "Image 1"
    #: (``models.reference_legend``). Empty: our words are its own.
    reference_names: tuple[str, ...] = ()
    #: A line put before every prompt: how to read our prompt format where the model's own differs.
    prompt_lead: str = ""
    #: A chat ask for it starts nothing: the chat offers the prompt, the settings and the price, started by the
    #: card's Generate. MCP / API keep their own quote → yes.
    confirm_first: bool = False
    #: The frame (w, h) it was seen to make at a (resolution, aspect), for a model priced per second (a Seedance
    #: card's sizes are its token table's). Only what was measured.
    output_sizes: dict = field(default_factory=dict)
    #: ``(base, per_second)`` seconds from the request to done, at its first resolution (:func:`expected_seconds`).
    expected: tuple[float, float] = (45.0, 5.0)
    #: How much longer each resolution takes against that (Seedance: a bigger frame is more tokens).
    resolution_factor: dict = field(default_factory=dict)
    price_source: str = PRICE_SOURCE
    checked_at: str = ""
    #: The local subscription provider that makes it (a ``local_ai_contracts.PROVIDERS`` key), at 0 credits, through
    #: the bridge's ``/video`` job (``videos.subscription``), never OpenRouter; None for an API model.
    subscription: Optional[str] = None
    #: A subscription model's clip deadline on the bridge (seconds); an API model's own wait for a clip where it runs
    #: past the fitted one (``recovery.poll_deadline``), 0 for the fitted one.
    timeout_s: int = 0

    def __post_init__(self) -> None:
        problems = []
        if self.default_duration not in self.durations:
            problems.append(f"default duration {self.default_duration} is not one it takes")
        if self.default_resolution not in self.resolutions:
            problems.append(f"default resolution {self.default_resolution} is not one it takes")
        if not set(self.badges) <= set(BADGES) or not set(self.aspects) <= set(ASPECTS) \
                or not set(self.resolutions) <= set(RESOLUTIONS):
            problems.append("an unknown badge, aspect or resolution")
        if not set(self.roles) <= set(ROLES) or self.prompt_format not in PROMPT_FORMATS or self.maker not in MAKERS:
            problems.append("an unknown role, prompt format or maker")
        if not (self.chat_key and self.short_label and self.family and self.pick):
            problems.append("a card names its chat_key, short_label, family and pick")
        if self.takes_reference_video and not (
                self.max_reference_videos > 0 and self.max_reference_seconds > 0
                and set(self.resolutions) <= set(self.pricing.reference_rates)):
            problems.append("a reference video needs its limits and a rate at every resolution")
        if self.takes_reference_photos != (self.max_reference_photos > 0):
            problems.append("reference photos need their limit")
        if self.takes_reference_audio != (self.max_reference_audios > 0 and self.max_reference_audio_seconds > 0):
            problems.append("reference audio needs its limits")
        if self.continues_by == CONTINUE_BY_REFERENCE and not self.takes_reference_video:
            problems.append("continuing by reference needs a reference video")
        if self.reference_names and len(self.reference_names) != 3:
            problems.append("reference names are the photo's, the video's and the audio's")
        if self.continues_by == CONTINUE_BY_FRAME and FIRST_FRAME not in self.frames:
            problems.append("continuing by frame needs a start frame")
        if self.continues_by not in (None, CONTINUE_BY_REFERENCE, CONTINUE_BY_FRAME):
            problems.append(f"unknown continues_by {self.continues_by}")
        if "people" in self.roles and not self.people_ok:
            problems.append("the people role needs people_ok")
        if "avatar" in self.roles and not (self.people_ok and self.takes_reference_photos):
            problems.append("the avatar role needs people_ok and reference photos")
        if self.subscription is not None and (self.confirm_first or self.takes_reference_video
                                              or self.takes_reference_audio or self.continues_by):
            problems.append("a subscription model starts unasked and takes no reference video, audio or continuation")
        if problems:
            raise ValueError(f"video card {self.id}: " + "; ".join(problems))

    @property
    def sizes(self) -> dict[tuple[str, str], tuple[int, int]]:
        """The clip's frame (w, h) at each (resolution, aspect) it takes, where known."""
        table = SEEDANCE_SIZES if isinstance(self.pricing, SeedanceTokenPricing) else self.output_sizes
        return {(r, a): table[(r, a)] for r in self.resolutions for a in self.aspects if (r, a) in table}

    @property
    def default_aspect(self) -> str:
        return DEFAULT_ASPECT if DEFAULT_ASPECT in self.aspects else self.aspects[0]

    @property
    def ui_durations(self) -> tuple[int, ...]:
        """The dialog's lengths this model takes."""
        return tuple(d for d in UI_DURATIONS if d in self.durations and d >= UI_MIN_DURATION)

    @property
    def sound_options(self) -> tuple[bool, ...]:
        """The sound values a user may ask: on only, or on and off."""
        return (True, False) if self.sound == "optional" else (True,)


#: Slack over a card's limit in seconds for a clip stored a hair longer (15.02 s).
REFERENCE_SECONDS_SLACK = 0.05
#: The most parts one upscale is split into (``videos.upscale_parts``): all made at once, joined in one worker step.
UPSCALE_MAX_PARTS = 6


@dataclass(frozen=True)
class Upscaler:
    """One way to recreate a finished clip at 1080p (``videos.upscale``): the same video enlarged and
    sharpened, never a new take. Its row's ``model`` is :attr:`id`; nothing about it is offered as a video model."""

    #: What a caller names it by (MCP, API, the chat, the dialog).
    key: str
    id: str
    label: str
    summary: str
    #: Its maker (:data:`MAKERS`): the logo it shows.
    maker: str
    provider: Literal["openrouter", "fal"]
    #: USD per output second at a 1080p frame (fal), or per output megapixel-second (Flux, :attr:`per_megapixel`).
    rate: Decimal
    per_megapixel: bool
    #: ``(base, per_second)`` seconds from the request to the stored clip.
    expected: tuple[float, float]
    #: The longest clip one job of it takes (s): a longer video goes in parts (:meth:`parts`).
    part_seconds: int
    #: The fields sent beside the clip (fal's ByteDance: its ``enhancement_tier``, ``enhancement_preset``).
    request_options: dict = field(default_factory=dict)
    #: A badge the dialog shows ("best": Best quality); the cheapest and fastest are worked out from the prices.
    badge: str = ""
    #: A few words for a tool's text ("modest gain, super cheap"); the summary where it names none.
    brief: str = ""
    #: The dialog's colour for it.
    tone: str = "sky"

    @property
    def max_seconds(self) -> int:
        """The longest video it takes (s): :data:`UPSCALE_MAX_PARTS` parts of it."""
        return self.part_seconds * UPSCALE_MAX_PARTS

    def parts(self, seconds: float) -> int:
        """How many jobs a video this long takes: 1, or the parts it is split into, made apart and joined back."""
        return max(1, math.ceil((float(seconds or 0) - REFERENCE_SECONDS_SLACK) / self.part_seconds))


@dataclass(frozen=True)
class Changer:
    """One way to change something inside a finished clip (``videos.change``): the same video, its
    motion, camera and length kept, with what the words (and photos) ask changed — never a new take."""

    key: str
    id: str
    label: str
    summary: str
    #: Its maker (:data:`MAKERS`): the logo it shows.
    maker: str
    provider: Literal["openrouter", "fal"]
    #: USD per second of the clip.
    rate: Decimal
    #: Reference photos it takes (``@Image1``…); 0: words only.
    max_photos: int
    min_seconds: int
    max_seconds: int
    #: A frame side it refuses under: the worker scales a smaller clip up first (``change.prepare``).
    min_side: int
    expected: tuple[float, float]
