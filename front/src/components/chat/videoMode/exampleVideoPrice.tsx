import { useIntl } from "react-intl"

import type { ComposerVideoSettings } from "@/components/chat/videoMode/useComposerVideoSettings"
import { aiVideoPriceText, namesCredits } from "@/components/media/aiPriceText"
import { useAttachedChangeOptions } from "@/components/media/VideoChangeSection"
import { useAttachedUpscaleOptions } from "@/components/media/VideoUpscaleSection"
import { changerPriceText, upscalerPriceText } from "@/components/media/videoToolPrice"

/** The same live quote as Video settings, after the sample's name: " · 120 credits". */
export function ExampleVideoPrice({ settings, videoId, photos }: {
  settings: ComposerVideoSettings
  videoId: string | null
  photos: number
}) {
  const intl = useIntl()
  const { changer, upscaler } = settings
  const change = useAttachedChangeOptions(changer ? videoId : null, photos)
  const upscale = useAttachedUpscaleOptions(upscaler ? videoId : null)
  const estimate = settings.priceFor(photos > 0)
  const price = changer ? changerPriceText(changer, change, intl)
    : upscaler ? upscalerPriceText(upscaler, upscale, intl)
    : estimate != null && namesCredits(estimate) ? aiVideoPriceText(estimate, intl) : null
  return price ? <> · {price}</> : null
}

/** A sample that starts at once, at a price: sending it can use credits right away. */
export function ExampleVideoCreditsNote({ settings, photos }: { settings: ComposerVideoSettings; photos: number }) {
  const intl = useIntl()
  const price = settings.priceFor(photos > 0)
  return price !== 0 && namesCredits(price)
    ? <> · {intl.formatMessage({ id: "start.band.try.video.cost", defaultMessage: "Sending can use credits right away." })}</>
    : null
}
