import { useIntl } from "react-intl"

import { ExampleVideoCreditsNote, ExampleVideoPrice } from "@/components/chat/videoMode/exampleVideoPrice"
import { UPSCALE_TARGET_LABEL } from "@/components/media/aiVideoText"
import type { ComposerVideoSettings } from "./useComposerVideoSettings"

/** The sample's model, as Video settings has it, before sending a sample starts its job. */
export function ExampleVideoCost({ settings, videoId, photos }: {
  settings: ComposerVideoSettings
  videoId: string | null
  photos: number
}) {
  const intl = useIntl()
  const { changer, upscaler, model } = settings
  const name = changer?.label ?? (upscaler ? [upscaler.label, UPSCALE_TARGET_LABEL].join(" · ") : model?.label)
  if (!name) return null
  return (
    <p role="status" data-testid="example-video-cost" className="px-3 pt-2 text-xs text-dim">
      <strong className="text-ink">{name}</strong><ExampleVideoPrice settings={settings} videoId={videoId} photos={photos} />
      {model?.confirm_first
        ? intl.formatMessage({ id: "chat.video_mode.hint_confirm", defaultMessage: " · you check the prompt before it starts" })
        : <ExampleVideoCreditsNote settings={settings} photos={photos} />}
    </p>
  )
}
