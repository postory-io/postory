"use client"

import { AudioLines } from "lucide-react"
import { useIntl } from "react-intl"

import { formatDuration } from "@/components/post/media/mediaLayout"
import { cn } from "@/lib/utils"

import { PlayToggle } from "./PlayToggle"
import { useAudioPlayback } from "./useAudioPlayback"

const NO_LENGTH = "-:--"

/**
 * An audio file's full player (native `<audio>` underneath): play / pause, a seek bar, elapsed and
 * total time, its name. stage: the preview dialog's big box, the sound mark over the controls;
 * inline: the controls alone, for a chat message row.
 */
export function AudioPlayer({ src, name, durationSeconds, variant = "inline", className }: {
  src: string
  name: string
  durationSeconds?: number | null
  variant?: "stage" | "inline"
  className?: string
}) {
  const intl = useIntl()
  const playback = useAudioPlayback(durationSeconds)
  const { audioProps, time, duration, broken, seek } = playback
  const total = duration ? formatDuration(duration) : NO_LENGTH
  const elapsed = formatDuration(Math.min(time, duration ?? time))
  const controls = (
    <div data-testid="audio-player" className="flex w-full min-w-0 items-center gap-3 rounded-xl border border-line bg-card p-3">
      <audio {...audioProps} src={src} preload="metadata" className="hidden" />
      <PlayToggle playback={playback} name={name}
        className="size-11 bg-spot text-spot-ink hover:bg-spot/85" iconClassName="size-5" />
      <div className="min-w-0 flex-1">
        <p className="flex min-w-0 items-center gap-1.5 text-sm font-medium text-foreground">
          <AudioLines className="size-4 shrink-0 text-dim" aria-hidden />
          <span className="truncate">{name}</span>
        </p>
        <input
          type="range"
          data-testid="audio-seek"
          min={0}
          max={duration ?? 0}
          step="any"
          value={Math.min(time, duration ?? 0)}
          disabled={!duration || broken}
          onChange={(e) => seek(Number(e.currentTarget.value))}
          aria-label={intl.formatMessage({ id: "audio.seek", defaultMessage: "Position in {name}" }, { name })}
          aria-valuetext={intl.formatMessage({ id: "audio.position", defaultMessage: "{elapsed} of {total}" }, { elapsed, total })}
          className="mt-1.5 block h-1.5 w-full cursor-pointer pointer-coarse:mt-0 pointer-coarse:h-8 accent-spot-text disabled:cursor-default disabled:opacity-50"
        />
        {broken ? (
          <p role="alert" className="mt-1 text-xs text-danger">
            {intl.formatMessage({ id: "audio.unplayable", defaultMessage: "Can't play this file" })}
          </p>
        ) : (
          <p className="mt-1 flex justify-between text-xs tabular-nums text-dim">
            <span data-testid="audio-elapsed">{elapsed}</span>
            <span data-testid="audio-duration">{total}</span>
          </p>
        )}
      </div>
    </div>
  )
  if (variant === "inline") return <div className={cn("w-full min-w-0", className)}>{controls}</div>
  return (
    <div data-testid="audio-stage"
      className={cn("flex min-h-72 w-full min-w-0 flex-col items-center justify-between gap-6 rounded-xl bg-gradient-to-br from-muted to-line2/60 p-4 sm:p-6", className)}>
      <span className="grid flex-1 place-items-center">
        <span className="grid size-24 place-items-center rounded-full bg-card text-foreground shadow-sm ring-1 ring-line2">
          <AudioLines className="size-10" aria-hidden />
        </span>
      </span>
      <div className="w-full max-w-md">{controls}</div>
    </div>
  )
}
