import type { IntlShape } from "react-intl"

import { SELLS } from "@/edition/sells"
import { providerName, subscriptionProviderOf } from "@/lib/localAi"

/** Whether a price or a charge is named: always where the edition sells; in the open edition only one above 0 — a copy
 * linked to Postory Cloud, whose AI the cloud charges for (an unlinked copy and own keys cost 0). */
export const namesCredits = (credits: number | null | undefined): boolean => SELLS || (credits ?? 0) > 0

/** "up to N credits": the most one video costs; 0 (only a local subscription's model) "free (subscription)", as an
 * image's. */
export function aiVideoPriceText(credits: number, intl: IntlShape): string {
  if (credits === 0) return intl.formatMessage({ id: "ai_video.price_free", defaultMessage: "free (subscription)" })
  return intl.formatMessage(
    { id: "ai_video.price", defaultMessage: "up to {credits, plural, one {# credit} other {# credits}}" },
    { credits },
  )
}

/** A subscription video's charge line: "Made on your Grok subscription, 0 credits." */
export function aiVideoSubscriptionChargeText(name: string, intl: IntlShape): string {
  return intl.formatMessage({ id: "ai_video.charge_note_subscription", defaultMessage: "Made on your {name} subscription." }, { name })
}

/** What a made image cost, under it: "No credits charged", "3 credits charged"; drawn on a local subscription
 * "Codex subscription, 0 credits", as Credit history words it. `subscription` is its name from
 * the provider list; by default the one its model id names. */
export function aiImageChargedText(credits: number, model: string | null | undefined, intl: IntlShape, subscription?: string | null): string {
  const provider = subscriptionProviderOf(model)
  const name = provider ? subscription ?? providerName(provider) : null
  if (name) {
    return intl.formatMessage({ id: "ai_image.charged_subscription", defaultMessage: "{name} subscription" }, { name })
  }
  return intl.formatMessage(
    { id: "ai_image.charged", defaultMessage: "{credits, plural, =0 {No credits charged} one {# credit charged} other {# credits charged}}" },
    { credits },
  )
}
