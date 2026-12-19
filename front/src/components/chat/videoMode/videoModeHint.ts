import type { IntlShape } from "react-intl"

import { aiVideoPriceText, namesCredits } from "@/components/media/aiPriceText"

/** The video pill's hint for a picked model: what it makes and the most one video costs; with no price to name (the
 * open edition, at 0), what it makes. */
export function videoModeHint(summary: string, price: number | null, intl: IntlShape): string {
  if (!namesCredits(price)) return summary || intl.formatMessage({ id: "chat.video_mode.title", defaultMessage: "Video settings" })
  return intl.formatMessage(
    { id: "chat.video_mode.hint", defaultMessage: "Video settings: {summary} · {price}" },
    { summary, price: price !== null ? aiVideoPriceText(price, intl) : "" },
  )
}
