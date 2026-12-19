"use client"

import { Check } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { aiImagePriceText } from "@/components/media/aiImageText"
import { aiImageChargedText, namesCredits } from "@/components/media/aiPriceText"
import { isSubscriptionImageModel } from "@/components/media/imageModelSections"
import type { AiImageTake } from "@/components/media/useAiImageGeneration"
import { useSubscriptionNameOf } from "@/hooks/useLocalAiProviders"
import type { AiImageGeneration } from "@/services/aiImages"

/** The Generate window's note under the words: an image on a subscription costs 0, a failed one nothing. */
export function AiImageChargeNote({ price, modelId }: { price: number | null; modelId: string | null | undefined }) {
  const { formatMessage } = useIntl()
  const subscriptionNameOf = useSubscriptionNameOf()
  if (!namesCredits(price)) return null
  return price === 0 ? (
    // Only a local subscription's model draws at 0.
    <p className="text-dim" data-testid="ai-image-subscription-note">
      {formatMessage(
        { id: "ai_image.charge_note_subscription", defaultMessage: "Drawn on your {name} subscription." },
        { name: subscriptionNameOf(modelId) ?? "" },
      )}
    </p>
  ) : (
    <p className="text-dim">
      {formatMessage({ id: "ai_image.charge_note_short", defaultMessage: "You pay only for an image that is made. A failed one costs nothing." })}
    </p>
  )
}

/** Generate's price, under its word. */
export function AiImagePriceTag({ price }: { price: number | null }) {
  const intl = useIntl()
  return price === null || !namesCredits(price) ? null : <span className="text-xs font-normal opacity-75">{aiImagePriceText(price, intl)}</span>
}

/** A made image: added to the post, and what it charged. */
export function AiImageChargedLine({ generation }: { generation: AiImageGeneration }) {
  const intl = useIntl()
  const { formatMessage } = intl
  const subscriptionNameOf = useSubscriptionNameOf()
  if (!namesCredits(generation.credits_charged)) return null
  return (
    <p className="flex items-center gap-1.5 text-sm">
      <Check className="size-4 text-spot-text" aria-hidden />
      {isSubscriptionImageModel(generation.model)
        ? formatMessage(
            { id: "ai_image.added_text", defaultMessage: "Added to your post · {charged}" },
            { charged: aiImageChargedText(generation.credits_charged, generation.model, intl, subscriptionNameOf(generation.model)) },
          )
        : formatMessage(
          {
            id: "ai_image.added",
            defaultMessage: "Added to your post · {credits, plural, =0 {no credits charged} one {# credit charged} other {# credits charged}}",
          },
          { credits: generation.credits_charged },
        )}
    </p>
  )
}

/** How many takes were made of how many, and what they charged together. */
function takesCharged(takes: AiImageTake[]): { made: number; total: number; credits: number } {
  const made = takes.flatMap((take) => (take.phase.kind === "done" ? [take.phase.generation] : []))
  return { made: made.length, total: takes.length, credits: made.reduce((sum, g) => sum + g.credits_charged, 0) }
}

/** Several takes drawn: how many reached the post, and what they charged together. */
export function AiImageTakesCharged({ takes }: { takes: AiImageTake[] }) {
  const { formatMessage } = useIntl()
  const charged = takesCharged(takes)
  if (!namesCredits(charged.credits)) return null
  return (
    <p className="flex items-center gap-1.5 text-sm" data-testid="ai-image-variants-charged">
      <Check className="size-4 text-spot-text" aria-hidden />
      {formatMessage({
          id: "ai_image.variants_added",
          defaultMessage: "{made} of {total} added to your post · {credits, plural, =0 {no credits charged} one {# credit charged} other {# credits charged}}",
        }, charged)}
    </p>
  )
}

/** Regenerate, with what the next image costs once that is known. */
export function aiImageRegenerateLabel(price: number | null, intl: IntlShape): string {
  return price !== null && namesCredits(price) ? intl.formatMessage(
    { id: "ai_image.regenerate_price", defaultMessage: "Regenerate · {price}" },
    { price: aiImagePriceText(price, intl) },
  ) : intl.formatMessage({ id: "ai_image.regenerate", defaultMessage: "Regenerate" })
}
