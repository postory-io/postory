"use client"

import { AudioLinesX, Loader2, Pause, Play } from "lucide-react"
import { useIntl } from "react-intl"
import type { KeyboardEvent, PointerEvent } from "react"

import { cn } from "@/lib/utils"

import type { useAudioPlayback } from "./useAudioPlayback"

type Playback = Pick<ReturnType<typeof useAudioPlayback>, "playing" | "waiting" | "broken" | "toggle">

/**
 * The play / pause button every audio component shares. Its events stop here: a press plays the
 * file, never selects, opens or drags the tile it sits on.
 */
export function PlayToggle({ playback, name, className, iconClassName }: {
  playback: Playback
  name: string
  className?: string
  iconClassName?: string
}) {
  const intl = useIntl()
  const { playing, waiting, broken, toggle } = playback
  const label = broken
    ? intl.formatMessage({ id: "audio.unplayable_named", defaultMessage: "Can't play {name}" }, { name })
    : playing
      ? intl.formatMessage({ id: "audio.pause", defaultMessage: "Pause {name}" }, { name })
      : intl.formatMessage({ id: "audio.play", defaultMessage: "Play {name}" }, { name })
  const stop = (e: PointerEvent | KeyboardEvent) => {
    if (e.type === "keydown" && (e as KeyboardEvent).key !== " " && (e as KeyboardEvent).key !== "Enter") return
    e.stopPropagation()
  }
  const icon = cn("size-4", iconClassName)
  return (
    <button
      type="button"
      data-testid="audio-play"
      data-state={broken ? "broken" : playing ? "playing" : "paused"}
      aria-label={label}
      disabled={broken}
      onClick={(e) => { e.stopPropagation(); toggle() }}
      onPointerDown={stop}
      onKeyDown={stop}
      className={cn(
        "relative grid shrink-0 cursor-pointer place-items-center rounded-full outline-none transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:cursor-default",
        className,
      )}
    >
      {broken ? <AudioLinesX className={icon} aria-hidden />
        : waiting && playing ? <Loader2 className={cn(icon, "motion-safe:animate-spin")} aria-hidden />
          : playing ? <Pause className={cn(icon, "fill-current")} aria-hidden />
            : <Play className={cn(icon, "ml-0.5 fill-current")} aria-hidden />}
    </button>
  )
}
