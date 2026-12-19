import { Check } from "lucide-react";
import { useIntl, type IntlShape } from "react-intl";

import { aiVideoPriceText, namesCredits } from "@/components/media/aiPriceText";

// A video card's buttons with their price ("Generate · up to N credits") and what a made video was charged; the open
// edition names a price only above 0 (namesCredits).

export function videoGenerateLabel(price: number | null, intl: IntlShape): string {
  return price === null || !namesCredits(price)
    ? intl.formatMessage({ id: "ai_video.chat.generate", defaultMessage: "Generate" })
    : intl.formatMessage({ id: "ai_video.chat.generate_price", defaultMessage: "Generate · {price}" }, { price: aiVideoPriceText(price, intl) });
}

export function videoTryAgainLabel(price: number, intl: IntlShape): string {
  if (!namesCredits(price)) return intl.formatMessage({ id: "ai_video.retry", defaultMessage: "Try again" });
  return intl.formatMessage({ id: "ai_video.chat.try_again_price", defaultMessage: "Try again · {price}" }, { price: aiVideoPriceText(price, intl) });
}

export function videoUpscaleOfferLabel(price: number, intl: IntlShape): string {
  if (!namesCredits(price)) return intl.formatMessage({ id: "ai_video.upscale.title", defaultMessage: "Recreate in 1080p" });
  return intl.formatMessage({ id: "ai_video.upscale.offer_start", defaultMessage: "Make it 1080p · {price}" }, { price: aiVideoPriceText(price, intl) });
}

export function videoMakeWithLabel(model: string, price: number, intl: IntlShape): string {
  if (!namesCredits(price)) return intl.formatMessage({ id: "ai_video.choice.scene", defaultMessage: "Make it on {model}" }, { model });
  return intl.formatMessage({ id: "ai_video.chat.make_with", defaultMessage: "Make it with {model} · {price}" }, { model, price: aiVideoPriceText(price, intl) });
}

export function videoStartOnPhotoLabel(model: string, price: number, intl: IntlShape): string {
  if (!namesCredits(price)) return intl.formatMessage({ id: "ai_video.choice.scene", defaultMessage: "Make it on {model}" }, { model });
  return intl.formatMessage(
    { id: "ai_video.chat.start_on_photo", defaultMessage: "Start the video on this photo with {model} · {price}" },
    { model, price: aiVideoPriceText(price, intl) },
  );
}

export function VideoOfferMade({ credits }: { credits: number }) {
  const { formatMessage } = useIntl();
  if (!namesCredits(credits)) return null;
  return (
    <p className="flex items-center gap-1.5 text-xs text-dim" data-testid="video-offer-made">
      <Check className="size-3.5 shrink-0 text-spot-text" aria-hidden />
      {formatMessage(
        { id: "ai_video.chat.made", defaultMessage: "Made · {credits, plural, =0 {no credits charged} one {# credit charged} other {# credits charged}}" },
        { credits },
      )}
    </p>
  );
}
