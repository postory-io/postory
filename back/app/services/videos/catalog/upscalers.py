"""The 1080p upscalers: the same take enlarged and sharpened, never a new one. Measured 12-06 on
stored 480p 9:16 4 s clips (video-draft-and-upscale.md): ByteDance ``standard`` ~$0.029 in ~99 s, a modest gain;
Flux $0.28 in ~28 s, the most detail on faces and text. Text stays readable and the sound is kept on both. ByteDance
``pro`` was dropped 12-10: Flux's price, ten times slower, no more detail."""

from decimal import Decimal

from app.edition_text import sold
from app.services.videos.catalog.base import Upscaler

BYTEDANCE_STANDARD = Upscaler(
    key="bytedance_standard", id="fal-ai/bytedance-upscaler/standard", label="ByteDance Standard",
    summary="A modest quality boost, super cheap.", brief=sold("modest gain, costs less", "modest gain"), maker="bytedance", provider="fal",
    rate=Decimal("0.0072"), per_megapixel=False, expected=(40.0, 15.0), part_seconds=30,
    request_options={"enhancement_tier": "standard"}, tone="sky",
)
FLUX = Upscaler(
    key="flux", id="black-forest-labs/flux-video-upscale", label="Flux Upscale",
    summary="The best quality, fast: faces and text come out sharpest.",
    brief="sharper faces and text, fast", maker="black-forest-labs",
    provider="openrouter", rate=Decimal("0.035"), per_megapixel=True, expected=(20.0, 4.0),
    # Fal's page: at most 20 s.
    part_seconds=20, badge="best", tone="amber",
)
