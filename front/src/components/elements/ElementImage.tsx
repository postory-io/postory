"use client"

import type { CSSProperties } from "react"
import { ImageOff, Play } from "lucide-react"
import { useIntl } from "react-intl"

import { AudioTileFace } from "@/components/media/audio"
import { cn } from "@/lib/utils"
import type { ElementFile } from "@/types/elements"

interface ElementImageProps {
  image: ElementFile
  /** Its accessible name when the file has no alt text. */
  fallbackAlt: string
  className?: string
  style?: CSSProperties
}

/**
 * One picture of an item, whole (a logo is never cropped), a video with a play mark, an audio (a voice's sample)
 * the sound mark, never an <img>; a file gone from Media is an empty dashed tile.
 */
export function ElementImage({ image, fallbackAlt, className, style }: ElementImageProps) {
  const intl = useIntl()
  if (!image.available || !image.url) {
    const gone = intl.formatMessage({ id: "elements.image.unavailable", defaultMessage: "File deleted from Media" })
    return (
      <span
        role="img"
        style={style}
        aria-label={gone}
        data-testid="element-image-unavailable"
        className={cn("flex items-center justify-center rounded-lg border border-dashed border-line2 bg-panel text-faint", className)}
      >
        <ImageOff className="size-5" aria-hidden />
      </span>
    )
  }
  if (image.mediaType === "audio") {
    return (
      <span style={style} className={cn("flex overflow-hidden rounded-lg border border-line2", className)} data-testid="element-audio-mark">
        <AudioTileFace name={image.fileName || image.altText || fallbackAlt} durationSeconds={image.durationSeconds} size="mark" />
      </span>
    )
  }
  if (image.mediaType === "video") {
    return (
      <span style={style} className={cn("relative flex items-center justify-center overflow-hidden rounded-lg border border-line2 bg-panel", className)}>
        <video src={image.url} aria-label={image.altText || fallbackAlt} muted playsInline preload="metadata" className="size-full object-contain" />
        {/* A video says so at a glance: a play mark over its first frame. */}
        <span
          className="pointer-events-none absolute left-1/2 top-1/2 flex size-[min(1.75rem,60%)] -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-black/60 text-white"
          data-testid="element-video-mark"
        >
          <Play className="ml-[6%] size-1/2 fill-current" aria-hidden />
        </span>
      </span>
    )
  }
  return (
    <span style={style} className={cn("flex items-center justify-center overflow-hidden rounded-lg border border-line2 bg-panel", className)}>
      {/* eslint-disable-next-line @next/next/no-img-element -- a library file's own URL */}
      <img src={image.url} alt={image.altText || fallbackAlt} loading="lazy" draggable={false} className="size-full object-contain" />
    </span>
  )
}
