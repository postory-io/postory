"use client"

import { useIntl } from "react-intl"

import { MediaViewerDialog } from "@/components/media/MediaViewer"
import { formatDuration } from "@/components/post/media/mediaLayout"
import type { PostMedia } from "@/types/post"

interface MediaLightboxProps {
  /** Every photo and video it can show, in the post's order. */
  items: PostMedia[]
  /** The one shown; null: closed. */
  index: number | null
  onIndexChange: (index: number | null) => void
}

/**
 * A post's media in the one media viewer: a photo whole, a video playing with its controls; arrows and ←/→ walk every
 * item. The dialog returns focus to the tile that opened it.
 */
export function MediaLightbox({ items, index, onIndexChange }: MediaLightboxProps) {
  const intl = useIntl()
  const item = index !== null ? items[index] : undefined
  const kind = item?.mediaType ?? "image"
  const title = intl.formatMessage({ id: "media_library.info_kind", defaultMessage: "{kind, select, video {Video} audio {Audio} other {Image}}" }, { kind })
  const subtitle = item ? [
    item.width && item.height ? `${item.width}×${item.height}` : null,
    item.durationSeconds ? formatDuration(Math.round(item.durationSeconds)) : null,
    item.altText || null,
  ].filter(Boolean).join(" · ") : ""
  return (
    <MediaViewerDialog
      open={index !== null && !!item}
      onOpenChange={(open) => { if (!open) onIndexChange(null) }}
      testId="media-lightbox"
      title={title}
      subtitle={subtitle}
      description={intl.formatMessage({ id: "composer.media.image_preview", defaultMessage: "Media preview" })}
      items={items.map((one) => ({
        key: one.id,
        url: one.publicUrl,
        video: one.mediaType === "video",
        audio: one.mediaType === "audio" ? { durationSeconds: one.durationSeconds } : undefined,
        alt: one.mediaType === "audio"
          ? one.fileName || intl.formatMessage({ id: "composer.media.audio_alt", defaultMessage: "Attached audio" })
          : one.altText || intl.formatMessage({ id: "composer.media.image_alt", defaultMessage: "Attached image" }),
        width: one.width,
        height: one.height,
      }))}
      index={index ?? 0}
      onIndexChange={(next) => onIndexChange(next)}
      autoPlay
    />
  )
}
