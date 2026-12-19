"use client"

import { Play } from "lucide-react"
import { useState } from "react"

import { MediaTileVideoFrame } from "@/components/media/MediaTileVideoFrame"
import { formatDuration } from "@/components/post/media/mediaLayout"
import { cn } from "@/lib/utils"

/**
 * A chat video's tile: a frame of the file itself (Media's tile frame, never a blank box),
 * a play badge and its length — the library's when known, else the file's own.
 */
export function ChatVideoThumb({ url, durationSeconds, compact = false, dim = false }: {
  url: string
  durationSeconds?: number | null
  /** A sent message's small thumbnail: the badge without the length. */
  compact?: boolean
  dim?: boolean
}) {
  const [own, setOwn] = useState<number | null>(null)
  const seconds = durationSeconds && durationSeconds > 0 ? durationSeconds : own
  return (
    <span className={cn("relative block size-full", dim && "opacity-60")} data-testid="chat-video-thumb">
      <MediaTileVideoFrame url={url} durationSeconds={durationSeconds} onDuration={setOwn} />
      <span aria-hidden className={cn(
        "pointer-events-none absolute flex items-center gap-1 rounded-full bg-black/55 text-white backdrop-blur-sm",
        compact ? "bottom-1 left-1 size-5 justify-center" : "bottom-1.5 left-1.5 h-6 px-2",
      )}>
        <Play className={cn("fill-current", compact ? "size-2.5" : "size-3")} />
        {!compact && seconds ? <span className="text-[11px] font-medium tabular-nums">{formatDuration(seconds)}</span> : null}
      </span>
    </span>
  )
}
