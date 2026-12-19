"use client"

import { Check } from "lucide-react"
import { useIntl } from "react-intl"

import { aiVideoPriceText, aiVideoSubscriptionChargeText, namesCredits } from "@/components/media/aiPriceText"
import type { AiVideoTake } from "@/components/media/useAiVideoGeneration"
import type { AiVideoGeneration } from "@/services/aiVideos"

/** The Generate window's note under the words: what a video on a subscription costs, or that a failed one costs nothing. */
export function AiVideoChargeNote({ subscription, price }: { subscription: string | null; price: number | null }) {
  const intl = useIntl()
  if (!namesCredits(price)) return null
  return subscription ? (
    <p className="text-dim" data-testid="ai-video-subscription-charge">{aiVideoSubscriptionChargeText(subscription, intl)}</p>
  ) : (
    // No words yet: the placeholder says what to do; this line keeps to what is new.
    <p className="text-dim">
      {intl.formatMessage({ id: "ai_video.charge_note", defaultMessage: "You pay only for a video that is made. A failed one costs nothing." })}
    </p>
  )
}

/** Generate's price, under its word. */
export function AiVideoPriceTag({ price }: { price: number | null }) {
  const intl = useIntl()
  return price === null || !namesCredits(price) ? null : <span className="text-xs font-normal opacity-75">{aiVideoPriceText(price, intl)}</span>
}

/** What a made video charged, under it. */
export function AiVideoChargedLine({ done, subscription }: { done: AiVideoGeneration; subscription: string | null }) {
  const intl = useIntl()
  if (!namesCredits(done.credits_charged)) return null
  return <p className="flex items-center gap-1.5 text-sm">
    <Check className="size-4 text-spot-text" aria-hidden />
    {subscription && !done.credits_charged
      ? aiVideoSubscriptionChargeText(subscription, intl)
      : intl.formatMessage(
        {
          id: "ai_video.charged",
          defaultMessage: "{credits, plural, =0 {No credits charged} one {# credit charged} other {# credits charged}}",
        },
        { credits: Math.round(done.credits_charged) },
      )}
  </p>
}

/** How many takes were made of how many, and what they charged together. */
function videoTakesCharged(takes: AiVideoTake[]): { made: number; total: number; credits: number } {
  const made = takes.flatMap((take) => (take.phase.kind === "done" ? [take.phase.generation] : []))
  return { made: made.length, total: takes.length, credits: Math.round(made.reduce((sum, g) => sum + g.credits_charged, 0)) }
}

/** Several takes made: how many, and what they charged together. */
export function AiVideoTakesCharged({ takes }: { takes: AiVideoTake[] }) {
  const intl = useIntl()
  const charged = videoTakesCharged(takes)
  if (!namesCredits(charged.credits)) return null
  return (
    <p className="flex items-center gap-1.5 text-sm" data-testid="ai-video-variants-charged">
      <Check className="size-4 text-spot-text" aria-hidden />
      {intl.formatMessage(
        {
          id: "ai_video.variants_charged",
          defaultMessage: "{made} of {total} made · {credits, plural, =0 {no credits charged} one {# credit charged} other {# credits charged}}",
        },
        charged,
      )}
    </p>
  )
}

/** The settings window's price for a video model: on a subscription, or in credits. */
export function AiVideoSettingsPrice({ subscription, price }: { subscription: string | null; price: number | null }) {
  const intl = useIntl()
  if (!namesCredits(price)) return null
  return subscription ? (
    <span className="text-sm text-dim" data-testid="ai-video-subscription-charge">{aiVideoSubscriptionChargeText(subscription, intl)}</span>
  ) : price === null ? null : <span className="text-sm text-dim" data-testid="ai-video-settings-price">{aiVideoPriceText(price, intl)}</span>
}
