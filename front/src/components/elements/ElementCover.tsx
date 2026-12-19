"use client"

import { ImageOff, Play } from "lucide-react"
import { useIntl } from "react-intl"

import { AudioTileFace } from "@/components/media/audio"
import { cn } from "@/lib/utils"
import type { Element } from "@/types/elements"

import { CATEGORY_ICON } from "./elementCategories"
import { hexColor } from "./elementText"

/**
 * An element's cover in a gallery tile: its first file (the cover), a brand's logo whole
 * on the panel, a character, prop or place filling the frame; a text-only element shows its words under
 * the tile's category chip, a one-colour one its swatch, a voice's sample the shared audio face (the tile puts its play
 * over it). Decorative: the tile names the element.
 */
export function ElementCover({ item, className }: { item: Element; className?: string }) {
  const intl = useIntl()
  const cover = item.images[0]
  const color = hexColor(item.text)

  if (cover) {
    if (!cover.available || !cover.url) {
      return (
        <div className={cn("flex items-center justify-center bg-panel text-faint", className)} data-testid="element-cover-gone">
          <ImageOff className="size-6" aria-hidden />
          <span className="sr-only">{intl.formatMessage({ id: "elements.image.unavailable", defaultMessage: "File deleted from Media" })}</span>
        </div>
      )
    }
    if (cover.mediaType === "audio") {
      // A voice's sample: the face every audio tile shows (Media's), the tile puts its play over it.
      return (
        <span className={cn("flex overflow-hidden", className)} data-testid="element-cover-voice">
          <AudioTileFace name={cover.fileName || item.name} durationSeconds={cover.durationSeconds} size="grid" />
        </span>
      )
    }
    // A logo or a brand board is never cropped; the rest fill the frame.
    const fit = item.category === "brand" ? "object-contain p-5" : "object-cover"
    return (
      <div className={cn("relative overflow-hidden bg-panel", className)} data-testid="element-cover">
        {cover.mediaType === "video" ? (
          <>
            <video src={cover.url} muted playsInline preload="metadata" aria-hidden className={cn("size-full", fit)} />
            <span className="pointer-events-none absolute left-1/2 top-1/2 flex size-10 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-black/60 text-white" data-testid="element-video-mark">
              <Play className="ml-0.5 size-4 fill-current" aria-hidden />
            </span>
          </>
        ) : (
          // eslint-disable-next-line @next/next/no-img-element -- a library file's own URL
          <img src={cover.url} alt="" loading="lazy" draggable={false} className={cn("size-full", fit)} />
        )}
      </div>
    )
  }

  if (color) {
    return (
      <div className={cn("relative flex items-end bg-panel p-4", className)} data-testid="element-cover-swatch">
        <span aria-hidden style={{ backgroundColor: color }} className="absolute inset-0" />
        <span className="relative rounded-md bg-card/90 px-2 py-0.5 font-mono text-xs text-ink">{color}</span>
      </div>
    )
  }

  // A text element: its words as a note, a short one large, over its category's glyph (the bare
  // text in a blank panel looked broken).
  const Icon = CATEGORY_ICON[item.category]
  const short = item.text.trim().length <= 60
  return (
    <div className={cn("relative flex items-center overflow-hidden bg-gradient-to-br from-panel via-panel to-muted px-5 pb-5 pt-12", className)} data-testid="element-cover-text">
      <Icon aria-hidden className="pointer-events-none absolute -bottom-5 -right-5 size-32 text-ink opacity-[0.04] [&_*]:stroke-[1.25]" />
      <p
        className={cn(
          "relative whitespace-pre-line border-l-2 border-spot-text pl-4 text-ink [overflow-wrap:anywhere]",
          short ? "line-clamp-3 font-display text-xl font-medium leading-snug" : "line-clamp-5 text-[15px] leading-[22px]",
        )}
      >
        {item.text}
      </p>
    </div>
  )
}
