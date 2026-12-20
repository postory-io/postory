"""The AI image models a user can pick, and what each costs them.

An image costs the price the server gives, in credits (``services/ai_prices``): nothing on this
server's own key. The models: Nano Banana, GPT Image,
a Grok image model and Seedream 5.5, one row per family, always its newest.

Read from OpenRouter's public catalogue on ``CHECKED_AT``
(``GET https://openrouter.ai/api/v1/models`` and
``/api/v1/models/{id}/endpoints``; per-token USD, every endpoint the same):

* ``google/gemini-nano-banana-3`` (Nano Banana 3, the newest Nano
  Banana; same prices and the same image tokens as 2.1, which it replaced on
  2026-12-11): prompt 1.5e-6, completion 7.5e-6, image_output 30e-6. Real calls
  1:1 0.0361 (1,120 image tokens), 9:16 0.0362, 2K 16:9 0.0528
  (1,680), 4K 4:5 0.1157 (3,780) — as 2.1.
* ``openai/gpt-image-2.6-flare`` (GPT Image 2.6 Flare, OpenAI's fast
  image model; ``-sunburst`` is the same price tuned for dense, text-heavy
  layouts and took 42 s against Flare's 10 s for the same square, so only Flare is
  offered — it replaced GPT-5.4 Image 2 = GPT Image 2, which billed 0.127–0.226 and
  took 60–100 s). It is an Images-API-only model: ``/chat/completions`` answers a
  404, so it draws through ``POST /api/v1/images`` (:attr:`ImageModel.endpoint`,
  ``generate.images_request_body``). Per-token: input text 5e-6, input image 8e-6,
  output image 30e-6 (the catalogue's ``/models`` row: prompt 8e-6, completion 8e-6,
  image_output 30e-6). Billed ``usage.cost`` (text only, quality
  auto): 1:1 0.0529 (1,758 image tokens) and 0.0939, 4:5 1232×1536 0.0955, 16:9
  1536×864 / 9:16 864×1536 0.0577; with 1 / 3 input photos 1:1 0.0519 / 9:16 0.0527
  (12–14 s). It has no resolution tier (``image_size`` / ``resolution`` is ignored: a
  ``2K`` ask came back 1024×1024), so one tier, 1K.
* ``x-ai/grok-imagine-image-2.0`` (Grok Imagine Image 2.0, image output only):
  prompt 0, completion 0, image 0.01, image_token = image_output 9.58e-6.
  Every real call (1:1, 4:5, 16:9) billed 4,175 image tokens: usage.cost 0.04.
* ``bytedance-seed/seedream-5-5`` (Seedream 5.5, ByteDance Seed, image output
  only): prompt 0, completion 0, image 0.008, image_token = image_output
  4.79e-6. Every real call (1:1, 4:5, 16:9, chat and ``/images``) billed
  usage.cost 0.035 flat, though it reported 13,120–16,384 image tokens (2K
  output) — at the published token price that would be 0.0785, which is not
  what OpenRouter bills; its worst case is the flat 0.035 + the 0.008 fee.

* ``black-forest-labs/flux-3-1-image`` (FLUX 3.1 Image, Black Forest Labs; the cheap, fast picture),
  Images API only here (:attr:`ImageModel.endpoint`), always ``quality: low`` (``high`` costs twice
  as much and looked the same in our 12-13 pairs). Priced per image by tier, input photos free. OpenRouter
  bills it below BFL's own price, by a discount that is shrinking: half on 12-14 (0.0075 / 0.02 / 0.055), a quarter off
  on 12-17 (listed 1K 0.01125, 2K 0.03, 4K 0.0825). Each estimate below is BFL's full price (0.015 / 0.04 / 0.11), so
  the end of that discount never charges below cost.

OpenRouter publishes per-token prices, not per image, so each tier's
``max_provider_usd`` (:class:`Resolution`) is the estimate of the most one image at
that tier costs — at the default 1K tier: image tokens (Gemini
≈ 1,120–1,290 per image; GPT Image ≈ 4,160 at high quality, more for
landscape; Grok 4,175; Seedream billed flat instead) × image_output, plus up to a few thousand
completion/reasoning tokens, plus the per-image ``image`` fee where one is
published (no real call was billed it; it stays in the worst case). The shown
price is the price the server gives for that tier, rounded up to whole credits, and caps
the charge; the charge itself is what the call came to, never more than the shown
price (:func:`credits_for`, ``services/images/jobs.py``).

``published`` below is each model's price as the provider lists it; a check
against the live catalogue warns when one moved.

**With photos**: every model takes
up to :data:`MAX_REFERENCES` input photos as ``image_url`` parts; a generation
with any photo is priced from its tier's ``max_provider_usd_with_photos`` — one price for
1–3 photos, the 3-photo worst case. Billed ``usage.cost`` measured through
OpenRouter with 1 / 3 input photos: Nano Banana 2.1 (Nano Banana 3 bills
the same) 0.036–0.038 / 0.040–0.042, GPT Image 2 (replaced 12-11 by GPT Image 2.6 Flare, above)
0.174–0.230 / 0.243–0.257 (72–104 s), Grok Imagine 2.0
0.07 / 0.09 (each photo adds ~0.01–0.02), Seedream 5.5 0.043 / 0.059 (one 3-photo
call answered a transient 400; the same body passed on retry). Each estimate keeps a margin
over the 3-photo cost (see the model rows); 0 photos keeps the price above.

**"Match photo"** (``aspect="match"``): the closest ratio to the first photo's
from :data:`MATCH_CANDIDATES`, among those the model was seen to honour on
real calls (``ImageModel.match_aspects``; ``resolve_match``). Survey of
2026-11-17 (text-only calls, output w×h): every model honours every candidate —
Nano Banana 3:4 896×1200, 4:3 1200×896, 9:16 768×1376, 2:3 848×1264, 3:2
1264×848; Grok (by the prompt) 3:4 864×1152, 4:3 1152×864, 9:16 720×1280, 2:3
832×1248, 3:2 1248×832; Seedream 3:4 1728×2304, 4:3 2304×1728, 9:16 1440×2560,
2:3 1664×2496, 3:2 2496×1664; GPT Image 2.6 Flare by ``aspect_ratio`` (every
candidate is in its list) 1:1 1024×1024, 4:5 1232×1536, 16:9 1536×864, 9:16 864×1536.
(Its predecessor, GPT Image 2, drew a square in 94–98 s and was ``slow``; Flare takes
10–25 s, so it is not.)

**Resolution** (the composer's Resolution row, :class:`Resolution`): a tier is
``image_config.image_size`` on ``/chat/completions``; the model's default tier sends
none, so an image nobody asked a tier for is drawn as before. What each model
honours was read from ``GET /api/v1/images/models/{id}/endpoints`` and proved by real
calls (text-only unless named; output w×h, billed ``usage.cost``, time):

* Nano Banana 3 (the same numbers read on 2.1; re-read 12-11) — 1K (default, above), 2K: 1:1 2048×2048 0.0529 14 s, 16:9
  2752×1536 0.0531 21 s, 3 photos 1:1 0.0575 18 s; 4K: 1:1 4096×4096 0.1157 38 s,
  4:5 3712×4608 0.1163 27 s, 3 photos 1:1 0.1210 29 s. Billed by image tokens:
  1,120–1,290 at 1K, 1,680 at 2K, 3,780 at 4K.
* FLUX 3.1 Image (quality ``low``) — 1K: 4:5 894×1118 5.8 s, an edit of one photo 6.9 s; 2K 16:9 2666×1500
  6.9 s; 4K 9:16 3000×5333 15.6 s. The tier goes as ``resolution`` on ``/images``.
* GPT Image 2.6 Flare — 1K only (no tier is offered by the catalogue; see above).
* Grok Imagine 2.0 — 1K (default), 2K (``image_config`` carries only the tier; the
  ratio stays in the prompt): 1:1 2048×2048 0.06 16 s, 16:9 2816×1584 0.06 19 s,
  3 photos 1:1 0.11 20 s. The catalogue lists 1K and 2K only.
* Seedream 5.5 — 2K only (its default, above): "1K" is a 400 on ``/chat/completions`` (again on 12-14:
  "supported values are 2K and 4K") and "4K" a 400 from Seed (image area at most 4,624,220 px). One tier,
  shown as it is. ``/images`` draws it at 1K for 0.02 (12-14: 4:5 860×1074, 24 s); not offered: FLUX 3.1 Image is
  the small, cheap picture, at the same 3 credits and four times as fast.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal, Optional

from app.services import ai_prices
from app.services.llm.local_ai_contracts import SUBSCRIPTION_IMAGE_MODELS as _CONTRACT_IMAGE_MODELS

CHECKED_AT = "2026-12-11"
PRICE_SOURCE = "https://openrouter.ai/api/v1/models/{id}/endpoints"

#: Credits in a US dollar (1 credit = 1 cent).
CREDITS_PER_USD = ai_prices.CREDITS_PER_USD

#: Aspect ratios offered in the dialog; every model takes each.
ASPECTS = ("1:1", "4:5", "9:16", "16:9")
#: The shape that follows the first input photo (only with photos).
MATCH = "match"
#: The ratios "match photo" may resolve to; each model honours a subset
#: (``ImageModel.match_aspects``).
MATCH_CANDIDATES = ("1:1", "4:5", "3:4", "4:3", "16:9", "9:16", "2:3", "3:2")
#: Input photos one generation takes, on every model.
MAX_REFERENCES = 3
PROMPT_MAX = 2000


def _ratio(aspect: str) -> float:
    w, h = aspect.split(":")
    return int(w) / int(h)


#: Every resolution tier, in the row's order (``image_config.image_size`` values).
RESOLUTIONS = ("1K", "2K", "4K")


@dataclass(frozen=True)
class Resolution:
    """One output size a model was seen to honour, with the most it costs us."""

    #: ``image_config.image_size``: one of :data:`RESOLUTIONS`.
    id: str
    #: A square's side at this tier, in pixels (real calls; other shapes keep the area).
    side: int
    max_provider_usd: Decimal
    #: The most with 1–:data:`MAX_REFERENCES` input photos.
    max_provider_usd_with_photos: Decimal


@dataclass(frozen=True)
class ImageModel:
    id: str
    label: str
    #: How the aspect reaches the model: Gemini, Seedream and GPT Image take
    #: ``image_config.aspect_ratio`` (``aspect_ratio`` on ``/images``; Seedream and GPT ignore one in the prompt);
    #: Grok reads it from the prompt (its image_config has no 4:5); a local subscription's
    #: model gets it as the bridge's own field (``bridge``).
    aspect_via: Literal["image_config", "prompt", "bridge"]
    #: The tiers this model honours (real calls), smallest first; prices are per tier.
    resolutions: tuple[Resolution, ...]
    #: The tier drawn when none is asked (what the model draws with no ``image_size``).
    default_resolution: str
    #: ``modalities``: an image-only model (Grok, Seedream) refuses
    #: ``["image", "text"]`` with a 404.
    modalities: tuple[str, ...] = ("image", "text")
    #: Published per-token USD prices on ``CHECKED_AT`` (the drift check's base).
    published: dict = field(default_factory=dict)
    max_references: int = MAX_REFERENCES
    #: The :data:`MATCH_CANDIDATES` this model was seen to honour (real calls).
    match_aspects: tuple[str, ...] = MATCH_CANDIDATES
    #: Takes the long provider deadline even with no photo (the former GPT Image 2's square: 94–98 s).
    slow: bool = False
    #: Which OpenRouter API draws it: ``chat`` is ``/chat/completions`` (``image_config``), ``images`` the dedicated
    #: ``POST /images`` (GPT Image 2.6 Flare answers a 404 on ``/chat/completions``): its own body and answer
    #: (``generate.images_request_body``, ``generate._images_bytes``).
    endpoint: Literal["chat", "images"] = "chat"
    #: ``quality`` sent on ``/images`` for a model priced by it (FLUX 3.1 Image); None sends none.
    quality: Optional[str] = None
    price_source: str = PRICE_SOURCE
    checked_at: str = CHECKED_AT
    #: The local subscription provider that draws it (a ``local_ai_contracts.PROVIDERS`` key), at 0 credits; None
    #: for an API model.
    subscription: Optional[str] = None

    def __post_init__(self) -> None:
        if self.resolution(self.default_resolution) is None:
            raise ValueError(f"{self.id}: default resolution {self.default_resolution} is not one of its tiers")

    def resolution(self, resolution_id: Optional[str] = None) -> Optional[Resolution]:
        """The tier ``resolution_id`` names (None: the default); None for one this model lacks."""
        wanted = resolution_id or self.default_resolution
        return next((r for r in self.resolutions if r.id == wanted), None)

    def resolution_or_default(self, resolution_id: Optional[str]) -> Resolution:
        """The tier asked when this model has it, else its default (a choice carried across models)."""
        return self.resolution(resolution_id) or self.resolution(None)  # type: ignore[return-value]

    @property
    def max_provider_usd(self) -> Decimal:
        """The default tier's most, with no photo."""
        return self.resolution_or_default(None).max_provider_usd

    @property
    def max_provider_usd_with_photos(self) -> Decimal:
        return self.resolution_or_default(None).max_provider_usd_with_photos

    def tier_price(self, tier: Resolution, references: int = 0) -> int:
        """The shown price (and the charge's cap) of ``tier`` with ``references`` photos."""
        def estimate(card: ImageModel) -> Decimal:
            own = card.resolution(tier.id) or tier
            return max(own.max_provider_usd, own.max_provider_usd_with_photos) if references > 0 \
                else own.max_provider_usd

        return ai_prices.price(self, estimate)

    @property
    def price_credits(self) -> int:
        """The price the dialog shows with no photo at the default tier: the most it is charged."""
        return self.tier_price(self.resolution_or_default(None), 0)

    @property
    def price_credits_with_photos(self) -> int:
        """The price with 1–``max_references`` input photos, at the default tier."""
        return self.tier_price(self.resolution_or_default(None), 1)

    def price_credits_for(self, references: int, resolution_id: Optional[str] = None) -> int:
        """The shown price (and the charge's cap) for ``references`` photos at a tier this
        model has (None: the default; one it lacks is the caller's refusal, never priced)."""
        tier = self.resolution(resolution_id)
        if tier is None:
            raise ValueError(f"{self.id} has no {resolution_id} tier")
        return self.tier_price(tier, references)

    def affordable_resolution(self, balance: float, references: int, asked: Optional[str]) -> Optional[Resolution]:
        """The dearest tier cheaper than ``asked`` that ``balance`` covers (a credit refusal's
        "or pick 1K"), else None."""
        tier = self.resolution(asked)
        if tier is None:
            return None
        price = self.tier_price(tier, references)
        cheaper = [r for r in self.resolutions if self.tier_price(r, references) < price
                   and self.tier_price(r, references) <= balance]
        return max(cheaper, key=lambda r: self.tier_price(r, references), default=None)

    def resolve_match(self, width: Optional[int], height: Optional[int]) -> str:
        """The honoured ratio closest to ``width:height`` (by log ratio); 1:1 without a size."""
        if not width or not height or width <= 0 or height <= 0:
            return "1:1"
        target = math.log(width / height)
        return min(self.match_aspects, key=lambda a: (abs(math.log(_ratio(a)) - target), a != "1:1"))


#: The models drawn on our API keys, in their order: the catalogue everywhere the local mode is off.
API_IMAGE_MODELS: dict[str, ImageModel] = {
    m.id: m
    for m in (
        ImageModel(
            id="google/gemini-nano-banana-3",
            label="Nano Banana 3",
            aspect_via="image_config",
            resolutions=(
                # 3 photos billed 0.040 (1: 0.036): the no-photo estimate covers it. = 7.
                Resolution("1K", 1024, Decimal("0.045"), Decimal("0.045")),
                # Billed 0.0529-0.0531 (3 photos 0.0575), 11-18: + ~13%. = 9 / 10.
                Resolution("2K", 2048, Decimal("0.06"), Decimal("0.065")),
                # Billed 0.1157-0.1163 (3 photos 0.1210), 11-18: + ~12%. = 20 / 21.
                Resolution("4K", 4096, Decimal("0.13"), Decimal("0.14")),
            ),
            default_resolution="1K",
            published={"prompt": "0.0000015", "completion": "0.0000075", "image_output": "0.00003"},
        ),
        ImageModel(
            id="openai/gpt-image-2.6-flare",
            label="GPT Image 2.6",
            aspect_via="image_config",
            resolutions=(
                # 12-11, text only: the square billed 0.0529 and 0.0939, 4:5 0.0955, 16:9 / 9:16 0.0577;
                # 1 / 3 input photos 0.0519 / 0.0527 (each input photo is billed as image input tokens, 8e-6:
                # room for large ones). + ~15% over the worst seen. = 17 / 21.
                Resolution("1K", 1024, Decimal("0.11"), Decimal("0.14")),
            ),
            default_resolution="1K",
            endpoint="images",
            published={"prompt": "0.000008", "completion": "0.000008", "image_output": "0.00003"},
        ),
        ImageModel(
            id="x-ai/grok-imagine-image-2.0",
            label="Grok Imagine Image 2.0",
            aspect_via="prompt",
            resolutions=(
                # 4,175 image tokens (0.04, every real call) + the 0.01 per-image fee. = 8.
                # 3 photos billed 0.09 (1: 0.07): each input photo is billed too; + 0.01. = 15.
                Resolution("1K", 1024, Decimal("0.05"), Decimal("0.10")),
                # 11-18: 0.06 on every call (1:1, 16:9), 3 photos 0.11; + the 0.01 fee. = 11 / 18.
                Resolution("2K", 2048, Decimal("0.07"), Decimal("0.12")),
            ),
            default_resolution="1K",
            modalities=("image",),
            published={"prompt": "0", "completion": "0", "image": "0.01",
                       "image_token": "0.00000958083832335329",
                       "image_output": "0.00000958083832335329"},
        ),
        ImageModel(
            id="bytedance-seed/seedream-5-5",
            label="Seedream 5.5",
            aspect_via="image_config",
            resolutions=(
                # OpenRouter bills a flat 0.035 per image (every real call, both
                # routes, every aspect), not the reported image tokens x 4.79e-6
                # (16,384 tokens would be 0.0785); + the published 0.008 fee as margin.
                # The charge is 6 credits, the cap 7. Were billing ever to move to tokens
                # (0.0865), the 7-credit cap would charge below cost: the weekly price
                # check reads that move, and this estimate goes up with it.
                # 3 photos billed 0.059 (1: 0.043), no longer flat; + the 0.008 fee. = 11.
                Resolution("2K", 2048, Decimal("0.043"), Decimal("0.067")),
            ),
            default_resolution="2K",
            modalities=("image",),
            published={"prompt": "0", "completion": "0", "image": "0.008",
                       "image_token": "0.00000479041916167665",
                       "image_output": "0.00000479041916167665"},
        ),
        ImageModel(
            id="black-forest-labs/flux-3-1-image",
            label="FLUX 3.1 Image",
            aspect_via="image_config",
            resolutions=(
                # BFL's full price per image; OpenRouter lists 0.01125 / 0.03 / 0.0825. Photos are free.
                # = 3 / 6 / 17, charged 2 / 5 / 13 while the discount lasts.
                Resolution("1K", 1024, Decimal("0.015"), Decimal("0.015")),
                Resolution("2K", 2048, Decimal("0.04"), Decimal("0.04")),
                Resolution("4K", 4096, Decimal("0.11"), Decimal("0.11")),
            ),
            default_resolution="1K",
            modalities=("image",),
            endpoint="images",
            quality="low",
            checked_at="2026-12-17",
            published={"prompt": "0", "completion": "0",
                       "image_token": "0.00000269461077844311",
                       "image_output": "0.00000269461077844311"},
        ),
    )
}

#: Each subscription picture model's own facts (``services/llm/local_ai``, the bridge's
#: ``/image``): its label, the key a chat's words name it by, its one size and the shapes it was seen to honour
#: when asked in words. ``local_ai_contracts.SUBSCRIPTION_IMAGE_MODELS`` names the ids and their providers; each
#: needs a row here. Codex (ChatGPT), 12-03: 1:1 1254×1254, 4:5 1122×1402, 16:9 1672×941, 28–42 s; a photo
#: passed as the reference was used as one. Grok Imagine, 12-05: draws 1:1, 16:9, 9:16, 3:2, 2:3, no 4:5. Nano
#: Banana (Gemini, Antigravity CLI), 12-05. Each chat key differs from the API models' (``image_planner.MODEL_IDS``).
_SUBSCRIPTION_IMAGE_FACTS: dict[str, dict] = {
    "codex-subscription-image": {"label": "ChatGPT Images (subscription)", "chat_key": "chatgpt_images",
                                 "side": 1254, "match_aspects": ("1:1", "4:5", "16:9"), "checked_at": "2026-12-03"},
    "grok-subscription-image": {"label": "Grok Imagine (subscription)", "chat_key": "grok_imagine",
                                "side": 1024, "match_aspects": ("1:1", "2:3", "16:9"), "checked_at": "2026-12-05"},
    "gemini-subscription-image": {"label": "Nano Banana (subscription)", "chat_key": "nano_banana_subscription",
                                  "side": 1024, "match_aspects": ("1:1", "3:4", "16:9"), "checked_at": "2026-12-05"},
}


def _subscription_image_model(model_id: str, provider: str) -> ImageModel:
    facts = _SUBSCRIPTION_IMAGE_FACTS.get(model_id)
    if facts is None:
        raise RuntimeError(f"{model_id} ({provider}'s picture model in local_ai_contracts.PROVIDERS) has no facts: "
                           "add its label, chat_key, side, match_aspects and checked_at to "
                           "services/images/models._SUBSCRIPTION_IMAGE_FACTS")
    return ImageModel(
        id=model_id, label=facts["label"], aspect_via="bridge",
        resolutions=(Resolution("1K", facts["side"], Decimal("0"), Decimal("0")),), default_resolution="1K",
        modalities=("image",), match_aspects=facts["match_aspects"], slow=True, price_source="",
        checked_at=facts["checked_at"], subscription=provider,
    )


#: Every picture model a local run draws on the user's own subscription, at 0 credits, by id: one per
#: ``local_ai_contracts.SUBSCRIPTION_IMAGE_MODELS`` row. In the catalogue only while its provider is enabled
#: (:class:`_Catalogue`); read whole by every stored-choice and history reader, enabled or not.
SUBSCRIPTION_IMAGE_MODELS: dict[str, ImageModel] = {
    model_id: _subscription_image_model(model_id, provider)
    for model_id, provider in _CONTRACT_IMAGE_MODELS.items()
}
#: The key a chat's words name each subscription picture model by (``agent_v2/named_settings``).
SUBSCRIPTION_IMAGE_KEYS = {model_id: _SUBSCRIPTION_IMAGE_FACTS[model_id]["chat_key"]
                           for model_id in SUBSCRIPTION_IMAGE_MODELS}


class _Catalogue(Mapping):
    """:data:`API_IMAGE_MODELS`, plus each of :data:`SUBSCRIPTION_IMAGE_MODELS` whose provider this user enabled
    (whatever its state: a held pick keeps its model, readiness is ``local_ai.image_state``). Off — production — it
    is exactly the API models."""

    @staticmethod
    def _rows() -> dict[str, ImageModel]:
        from app.services.llm.local_ai_access import allowed_providers
        allowed = allowed_providers()
        if not allowed:
            return API_IMAGE_MODELS
        return {**API_IMAGE_MODELS,
                **{mid: m for mid, m in SUBSCRIPTION_IMAGE_MODELS.items() if m.subscription in allowed}}

    def __getitem__(self, key: str) -> ImageModel:
        return self._rows()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._rows())

    def __len__(self) -> int:
        return len(self._rows())


#: Every model a user can pick now: the API models, and each subscription picture model its provider enabled.
IMAGE_MODELS: Mapping[str, ImageModel] = _Catalogue()

#: What an image is drawn with when nobody picked: the model and shape (was Seedream 5.5).
DEFAULT_MODEL = "google/gemini-nano-banana-3"
DEFAULT_ASPECT = "4:5"


def get_model(model_id: str) -> Optional[ImageModel]:
    return IMAGE_MODELS.get(model_id)


#: Models that left the lineup, by id → the name stored images keep (an image made on one still shows who drew it;
#: a request naming one is refused ``unknown_model`` as any unknown id, never silently drawn on the new model).
RETIRED_LABELS = {
    "google/gemini-nano-banana-2.1": "Nano Banana 2.1",  # 12-11: Nano Banana 3, the same prices
    "openai/gpt-5.4-image-2": "GPT Image 2",  # 12-11: GPT Image 2.6 (Flare), a third of the price
}


def model_label(model_id: str) -> str:
    """The name of the model that drew a stored image: a catalogue model's label, a retired one's, else the id."""
    model = get_model(model_id)
    if model is not None:
        return model.label
    # A subscription's picture model is in the catalogue only while its bridge is on; its pictures stay.
    return RETIRED_LABELS.get(model_id) or _SUBSCRIPTION_IMAGE_FACTS.get(model_id, {}).get("label") or model_id


def default_model_id() -> str:
    """Unselected images retain the regular API model; subscription images require an explicit pick."""
    return DEFAULT_MODEL


def default_model_for(resolution_id: Optional[str], photos: int = 0, within: Optional[float] = None,
                      preferred: Optional[str] = None) -> ImageModel:
    """The model of an image nobody named one for: ``preferred``, the one the user chose (``services/model_choice``), when
    it draws this image; else the default; for a tier it does not draw, the first API model that draws it. ``within``: the most an
    image may cost (the free trial's, ``trial_caps.image_cap``): when the default drawn from ``photos`` costs more,
    the first API model that fits."""
    default = IMAGE_MODELS[default_model_id()]

    def takes(model: ImageModel) -> bool:
        if resolution_id and model.resolution(resolution_id) is None:
            return False
        return within is None or (photos <= model.max_references and model.tier_price(
            model.resolution_or_default(resolution_id), photos) <= within)

    chosen = IMAGE_MODELS.get(preferred or "")
    if chosen is not None and photos <= chosen.max_references and takes(chosen):
        return chosen
    if takes(default):
        return default
    found = next((m for m in API_IMAGE_MODELS.values() if takes(m)), None)
    # Nothing that cheap: the one it would be without the limit, refused by its price.
    return found or (default if within is None else default_model_for(resolution_id))


def credits_for(cost_usd: Optional[Decimal], price_credits: Decimal) -> Decimal:
    """What one stored image is charged: what its cost comes to at the price the server gives
    (``ai_prices.charged``), never more than the price shown; the shown price when no cost came back."""
    if cost_usd is None:
        return Decimal(price_credits)
    cost = Decimal(cost_usd)
    if not cost.is_finite() or cost < 0:
        return Decimal(price_credits)
    return min(Decimal(ai_prices.charged(cost)), Decimal(price_credits))


def min_price_credits() -> int:
    """The cheapest shown price of any model at any tier with no photo — the
    "from N credits" the public price table quotes (``plans.credit_costs``)."""
    return min(m.tier_price(r, 0) for m in API_IMAGE_MODELS.values() for r in m.resolutions)
