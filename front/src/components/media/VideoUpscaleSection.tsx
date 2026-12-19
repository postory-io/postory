"use client"

import { createElement, useEffect, useState } from "react"
import { Film, Paperclip } from "lucide-react"
import { useIntl } from "react-intl"

import { SegmentGroup, SettingsSection } from "@/components/chat/composer/settings"
import { getUpscaleOptions, type AiVideoUpscaleOptions, type AiVideoUpscalerModel } from "@/services/aiVideos"
import { getVideoMakerIcon } from "@/utils/referenceIcons"
import { upscalerPriceText, UpscalePricedFor } from "@/components/media/videoToolPrice"

import { aiVideoToolSummary, UPSCALE_TARGET_LABEL } from "./aiVideoText"

/** The exact prices for a video attached to the message; null while there is none, or its read failed (the rates
 * stand then). */
export function useAttachedUpscaleOptions(videoId: string | null): AiVideoUpscaleOptions | null {
  const [read, setRead] = useState<{ id: string; options: AiVideoUpscaleOptions } | null>(null)
  useEffect(() => {
    if (!videoId) return
    let live = true
    // A refusal (an unread frame size) or a failed read leaves the rates: Send answers with the reason.
    getUpscaleOptions({ kind: "chat_video", id: videoId }).then(
      (options) => { if (live) setRead({ id: videoId, options }) },
      () => undefined,
    )
    return () => { live = false }
  }, [videoId])
  return read && read.id === videoId ? read.options : null
}

/**
 * The chat's Video settings, under the video models: the three upscalers. They make no new video —
 * the one picked recreates a video the user sends or names in the chat in 1080p.
 */
export function VideoUpscaleSection({ upscalers, clip, value, onChange, onClear, clearTitle }: {
  upscalers: AiVideoUpscalerModel[]
  /** The attached video's own prices. */
  clip: AiVideoUpscaleOptions | null
  value: string | null
  onChange: (id: string) => void
  onClear?: () => void
  clearTitle?: string
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  return (
    <SettingsSection
      label={formatMessage({ id: "ai_video.upscaler.section", defaultMessage: "Upscale to {target}" }, { target: UPSCALE_TARGET_LABEL })}
      className="mt-2 border-t border-line2 pt-4"
      data-testid="ai-video-upscalers"
    >
      <p className="text-xs text-dim">
        {formatMessage(
          { id: "ai_video.upscaler.about", defaultMessage: "For a video you already have: these remake it sharper in {target}. They don’t create new videos." },
          { target: UPSCALE_TARGET_LABEL },
        )}
      </p>
      <UpscalePricedFor clip={clip} />
      <SegmentGroup
        variant="row"
        columns={1}
        value={value}
        onChange={onChange}
        onClear={onClear}
        clearTitle={clearTitle}
        options={upscalers.map((u) => ({
          value: u.id,
          label: u.label,
          icon: createElement(getVideoMakerIcon(u.maker) ?? Film, { "aria-hidden": true }),
          hint: [aiVideoToolSummary("upscaler", u, intl), formatMessage({ id: "ai_video.upscaler.max", defaultMessage: "up to {n} s" }, { n: u.max_seconds })].join(" · "),
          meta: upscalerPriceText(u, clip, intl),
        }))}
      />
    </SettingsSection>
  )
}

/** The window's right side while an upscaler is picked: it has no settings, only how to use it. */
export function VideoUpscaleHowTo({ upscaler, clip, className }: {
  upscaler: AiVideoUpscalerModel
  clip: AiVideoUpscaleOptions | null
  className?: string
}) {
  const { formatMessage } = useIntl()
  return (
    <div className={className} data-testid="ai-video-upscale-howto">
      <Paperclip className="size-5 text-faint" aria-hidden />
      <p className="max-w-72 text-sm text-ink">
        {clip
          ? formatMessage({ id: "ai_video.upscaler.howto_attached", defaultMessage: "Your video is attached. Ask: “upscale this”." })
          : formatMessage({ id: "ai_video.upscaler.howto", defaultMessage: "Attach a video in the chat and ask: “upscale this”." })}
      </p>
      <p className="max-w-72 text-sm text-dim">
        {formatMessage(
          { id: "ai_video.upscaler.howto_details", defaultMessage: "{model} makes a {target} copy of a smaller video up to {n} s long; over {part} s it goes in parts, joined back into one. The original stays." },
          { model: upscaler.label, target: UPSCALE_TARGET_LABEL, n: upscaler.max_seconds, part: upscaler.part_seconds },
        )}
      </p>
    </div>
  )
}
