"use client"

import type { ReactNode } from "react"

import { AudioTileFace, AudioTilePlay } from "@/components/media/audio"
import { cn } from "@/lib/utils"

/**
 * A voice's sample as the Media library shows an audio ("make them look the same"):
 * the one shared face at grid size with its play at the bottom right; ``action`` (a remove ×) at the top right.
 */
export function ElementAudioTile({ src, name, durationSeconds, action, onOpen, openLabel, className }: {
  src: string
  name: string
  durationSeconds?: number | null
  action?: ReactNode
  /** A click on the tile past its controls opens the file (the viewer, with its Download). */
  onOpen?: () => void
  openLabel?: string
  className?: string
}) {
  return (
    <span className={cn("relative flex size-40 shrink-0 overflow-hidden rounded-lg border border-line2", className)}
      data-testid="element-audio-tile">
      <AudioTileFace name={name} durationSeconds={durationSeconds} size="grid" />
      {onOpen && (
        <button type="button" onClick={onOpen} aria-label={openLabel}
          className="absolute inset-0 cursor-zoom-in rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
          data-testid="element-audio-open" />
      )}
      <AudioTilePlay src={src} name={name} durationSeconds={durationSeconds} className="absolute right-2 bottom-2 z-10" />
      {action && <span className="absolute top-1.5 right-1.5 z-10 rounded-md bg-card/80 backdrop-blur-sm">{action}</span>}
    </span>
  )
}
