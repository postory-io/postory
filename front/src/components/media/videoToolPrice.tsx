"use client"

import { Coins } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"

import { aiVideoPriceText, namesCredits } from "@/components/media/aiPriceText"
import { UPSCALE_TARGET_LABEL } from "@/components/media/aiVideoText"
import type { AiVideoChangeOptions, AiVideoChangerModel, AiVideoUpscaleOptions, AiVideoUpscalerModel } from "@/services/aiVideos"

/** "≈ 11 credits/s": what a second of a clip costs with this upscaler, about. */
const upscalerRateText = (upscaler: AiVideoUpscalerModel, intl: IntlShape) =>
  !namesCredits(upscaler.credits_per_second) ? "" : intl.formatMessage(
    { id: "ai_video.upscaler.rate", defaultMessage: "≈ {credits, plural, one {# credit} other {# credits}}/s" },
    { credits: upscaler.credits_per_second },
  )

/** What an upscaler costs: for the attached video its price (or why it can't take it), else its rate; "" for a price
 * the open edition names not (0). */
export function upscalerPriceText(upscaler: AiVideoUpscalerModel, clip: AiVideoUpscaleOptions | null, intl: IntlShape): string {
  const own = clip?.upscalers.find((u) => u.key === upscaler.key)
  if (!own) return upscalerRateText(upscaler, intl)
  if (own.refusal === "upscale_too_long") {
    return intl.formatMessage({ id: "ai_video.upscaler.too_long", defaultMessage: "video too long" })
  }
  if (own.refusal === "upscale_not_needed") {
    return intl.formatMessage({ id: "ai_video.upscaler.not_needed", defaultMessage: "already {target}" }, { target: UPSCALE_TARGET_LABEL })
  }
  return namesCredits(own.price_credits) ? aiVideoPriceText(own.price_credits, intl) : ""
}

/** "≈ 5 credits/s": what a second of a clip costs with this changer, about. */
const changerRateText = (changer: AiVideoChangerModel, intl: IntlShape) =>
  !namesCredits(changer.credits_per_second) ? "" : intl.formatMessage(
    { id: "ai_video.upscaler.rate", defaultMessage: "≈ {credits, plural, one {# credit} other {# credits}}/s" },
    { credits: changer.credits_per_second },
  )

/** What a changer costs: for the attached video its price (or why it can't take it), else its rate. */
export function changerPriceText(changer: AiVideoChangerModel, clip: AiVideoChangeOptions | null, intl: IntlShape): string {
  const own = clip?.changers.find((c) => c.key === changer.key)
  if (!own) return changerRateText(changer, intl)
  switch (own.refusal) {
    case null:
    case undefined:
      return namesCredits(own.price_credits) ? aiVideoPriceText(own.price_credits, intl) : ""
    case "change_too_long":
      return intl.formatMessage({ id: "ai_video.upscaler.too_long", defaultMessage: "video too long" })
    case "change_too_short":
      return intl.formatMessage({ id: "ai_video.changer.too_short", defaultMessage: "video too short" })
    case "change_photos_not_supported":
      return intl.formatMessage({ id: "ai_video.changer.words_only", defaultMessage: "words only, no photos" })
    case "too_many_reference_photos":
      return intl.formatMessage({ id: "ai_video.changer.too_many_photos", defaultMessage: "up to {n} photos" }, { n: own.max_photos })
    default:
      return changerRateText(changer, intl)
  }
}

/** The attached video as the price lines name it: its length and frame ("4 s, 480p"). */
function clipText(clip: AiVideoUpscaleOptions, intl: IntlShape): string {
  const { seconds, width, height } = clip.video
  return intl.formatMessage(
    { id: "ai_video.upscaler.clip", defaultMessage: "{seconds} s, {frame}" },
    { seconds: Math.round(seconds), frame: `${Math.min(width ?? 0, height ?? 0)}p` },
  )
}

/** Over the upscalers: the attached video their prices are for. */
export function UpscalePricedFor({ clip }: { clip: AiVideoUpscaleOptions | null }) {
  const intl = useIntl()
  return clip && clip.upscalers.some((u) => namesCredits(u.price_credits)) && (
    <p className="text-xs text-ink" data-testid="ai-video-upscale-clip">
      {intl.formatMessage({ id: "ai_video.upscaler.priced_for", defaultMessage: "Prices for your attached video ({clip})." }, { clip: clipText(clip, intl) })}
    </p>
  )
}

/** Over the changers: the attached video their prices are for. */
export function ChangePricedFor({ clip }: { clip: AiVideoChangeOptions | null }) {
  const { formatMessage } = useIntl()
  return clip && clip.changers.some((c) => namesCredits(c.price_credits)) && (
    <p className="text-xs text-ink" data-testid="ai-video-change-clip">
      {formatMessage(
        { id: "ai_video.changer.priced_for", defaultMessage: "Prices for your attached video ({seconds} s)." },
        { seconds: Math.round(clip.video.seconds) },
      )}
    </p>
  )
}

/** An upscaler's price in the Recreate window's list. */
export function UpscalePriceTag({ credits }: { credits: number }) {
  const intl = useIntl()
  return namesCredits(credits) ? <span className="inline-flex items-center gap-1"><Coins className="size-3.5 text-faint" aria-hidden />{aiVideoPriceText(credits, intl)}</span> : null
}

/** The Recreate window's start button: its price once an upscaler is picked. */
export function upscaleStartLabel(credits: number | null, intl: IntlShape): string {
  return credits !== null && namesCredits(credits)
    ? intl.formatMessage({ id: "ai_video.upscale.start", defaultMessage: "Recreate · {price}" }, { price: aiVideoPriceText(credits, intl) })
    : intl.formatMessage({ id: "ai_video.upscale.title", defaultMessage: "Recreate in 1080p" })
}
