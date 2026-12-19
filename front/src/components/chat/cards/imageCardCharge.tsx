"use client";

import { Check } from "lucide-react";
import type { IntlShape } from "react-intl";
import { useIntl } from "react-intl";

import { elementTokens } from "@/components/elements/elementTokens";
import { aiImagePriceText } from "@/components/media/aiImageText";
import { aiImageChargedText, namesCredits } from "@/components/media/aiPriceText";
import { isSubscriptionImageModel } from "@/components/media/imageModelSections";
import { aiImagePrice } from "@/components/media/useAiImageForm";
import { useSubscriptionNameOf } from "@/hooks/useLocalAiProviders";
import type { AiImageModel } from "@/services/aiImages";
import type { ActionCard } from "@/types/session";

/** What a drawn image cost, for its details: "No credits charged", "3 credits charged"; null before it is drawn. */
export function imageCardChargedText(card: ActionCard, intl: IntlShape): string | null {
  const generation = card.generation ?? null;
  return generation?.status === "succeeded" && namesCredits(generation.creditsCharged) ? aiImageChargedText(generation.creditsCharged, card.model, intl) : null;
}

/** The tier a Regenerate on another model draws at: the card's when that model has it, else its default (as ``imageCardRegenerateTurn``). */
function regenerateTier(resolution: string | null | undefined, model: AiImageModel): string {
  return resolution && model.resolutions.some((tier) => tier.id === resolution) ? resolution : model.default_resolution;
}

/** Beside another model in Regenerate with another model: what the image costs with it. */
export function RegenerateModelPrice({ model, withPhotos, resolution }: { model: AiImageModel; withPhotos: boolean; resolution: string | null | undefined }) {
  const intl = useIntl();
  const price = aiImagePrice(model, withPhotos, regenerateTier(resolution, model));
  return namesCredits(price) ? <span className="text-xs text-dim">{aiImagePriceText(price, intl)}</span> : null;
}

/** After a carousel's slides and where they went: what they charged together. */
export function CarouselCharged({ slides }: { slides: ActionCard[] }) {
  const intl = useIntl();
  const subscriptionNameOf = useSubscriptionNameOf();
  const charged = slides.reduce((sum, card) => sum + (card.generation?.creditsCharged ?? 0), 0);
  // A deck drawn wholly on a local subscription says so; a mixed one, its credits.
  if (!namesCredits(charged)) return null;
  const subscriptionModel = slides.every((card) => isSubscriptionImageModel(card.model)) ? slides[0]?.model : null;
  return <>
    <span aria-hidden>·</span>
    <span data-testid="carousel-strip-charged">
      {aiImageChargedText(Math.round(charged * 100) / 100, subscriptionModel, intl, subscriptionNameOf(subscriptionModel))}
    </span>
  </>;
}

/** Under an image the offer made: "Made · 3 credits charged"; on a local subscription, its name. */
export function ImageOfferMade({ credits, modelId }: { credits: number; modelId: string | null }) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const subscriptionNameOf = useSubscriptionNameOf();
  if (!namesCredits(credits)) return null;
  return (
    <span className="flex items-center gap-1.5 text-xs text-dim">
      <Check className="size-3.5 shrink-0 text-spot-text" aria-hidden />
      {isSubscriptionImageModel(modelId)
        ? formatMessage(
          { id: "studio.card.image_offer_made_text", defaultMessage: "Made · {charged}" },
          { charged: aiImageChargedText(credits, modelId, intl, subscriptionNameOf(modelId)) },
        )
        : formatMessage(
          { id: "studio.card.image_offer_made", defaultMessage: "Made · {credits, plural, =0 {no credits charged} one {# credit charged} other {# credits charged}}" },
          { credits },
        )}
    </span>
  );
}

/** "Generate · up to N credits". */
export function aiImageGenerateLabel(price: number, intl: IntlShape): string {
  if (!namesCredits(price)) return intl.formatMessage({ id: "ai_image.generate", defaultMessage: "Generate" });
  return intl.formatMessage({ id: "ai_image.generate_price", defaultMessage: "Generate · {price}" }, { price: aiImagePriceText(price, intl) });
}

/** A Regenerate… / Try again… tooltip: the press fills the composer; the price is paid when sent.
 * With an `@word` in the prompt the composer says it: elements pictures may raise it. */
export function imageFillsHint(price: number | null | undefined, intl: IntlShape, prompt?: string | null): string {
  return price && elementTokens(prompt ?? "").length === 0
    ? intl.formatMessage({ id: "ai_image.fills_box_price", defaultMessage: "Fills the message box · {price} when sent" }, { price: aiImagePriceText(price, intl) })
    : intl.formatMessage({ id: "ai_image.fills_box", defaultMessage: "Fills the message box" });
}
