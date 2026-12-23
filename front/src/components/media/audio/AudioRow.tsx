"use client"

import { AudioLines } from "lucide-react"
import type { ReactNode } from "react"

import { formatDuration } from "@/components/post/media/mediaLayout"
import { cn } from "@/lib/utils"

import { PlayToggle } from "./PlayToggle"
import { useAudioPlayback } from "./useAudioPlayback"

/**
 * An audio file on one line — play, the sound mark, its name, its length ("0:12 / 0:42" once
 * started) — for a post preview or a chat reply, on the Media audio tile's own shading; `action` is
 * the caller's slot at its end (a remove button), or just before the length with `actionBeforeLength` (a chat card's
 * hover icons: the length stays last).
 */
export function AudioRow({ src, name, durationSeconds, action, actionBeforeLength = false, className, onError }: {
  src: string
  name: string
  durationSeconds?: number | null
  action?: ReactNode
  actionBeforeLength?: boolean
  className?: string
  /** The file failed to load: the caller may show something else instead of the row. */
  onError?: () => void
}) {
  const playback = useAudioPlayback(durationSeconds)
  const { audioProps, time, duration, playing } = playback
  const total = duration ? formatDuration(duration) : null
  const started = playing || time > 0
  return (
    <span data-testid="audio-row"
      className={cn("flex h-14 w-full min-w-0 items-center gap-3 rounded-xl border border-line bg-gradient-to-br from-muted to-line2/60 pr-3 pl-2.5", className)}>
      <audio {...audioProps} src={src} preload="metadata" className="hidden"
        onError={() => { audioProps.onError(); onError?.() }} />
      <PlayToggle playback={playback} name={name}
        className="size-9 bg-card text-foreground shadow-sm ring-1 ring-line2 hover:bg-card/80" iconClassName="size-3.5" />
      <AudioLines className="size-4 shrink-0 text-dim" aria-hidden />
      <span className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">{name}</span>
      {action && actionBeforeLength && <span className="shrink-0">{action}</span>}
      {total && (
        <span data-testid="audio-duration" className="ltr-run shrink-0 text-xs tabular-nums text-dim">
          {started ? `${formatDuration(Math.min(time, duration ?? time))} / ${total}` : total}
        </span>
      )}
      {action && !actionBeforeLength && <span className="shrink-0">{action}</span>}
    </span>
  )
}
