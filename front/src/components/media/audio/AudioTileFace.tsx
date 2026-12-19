"use client"

import { useIntl } from "react-intl"

import { formatDuration } from "@/components/post/media/mediaLayout"
import { RiVoiceprintLine } from "@/components/ui/reactIconsSubset"
import { cn } from "@/lib/utils"

import { PlayToggle } from "./PlayToggle"
import { useAudioPlayback } from "./useAudioPlayback"

/** grid: the library tile (~160 px) · strip: the composer's strip (~80 px) · mark: a calendar thumbnail (~40 px). */
export type AudioTileSize = "grid" | "strip" | "mark"

const TAG = "pointer-events-none absolute rounded bg-black/65 px-1 font-mono text-[10px] font-semibold leading-4 text-white tabular-nums"

/**
 * What an audio file shows where a photo or a video frame would — in Media, Elements and the chat alike:
 * the voiceprint in the accent colour on a light accent tint, and by size its name and length. Visual only, no control: it goes
 * inside the tile's own button; the play control is `AudioTilePlay`, a sibling over it.
 */
export function AudioTileFace({ name, durationSeconds, size = "grid", className }: {
  name: string
  durationSeconds?: number | null
  size?: AudioTileSize
  className?: string
}) {
  const intl = useIntl()
  const length = durationSeconds && durationSeconds > 0 ? formatDuration(durationSeconds) : null
  const kind = intl.formatMessage({ id: "audio.kind", defaultMessage: "Audio" })
  return (
    <span data-testid="audio-tile-face" data-size={size}
      className={cn("relative flex size-full flex-col items-center justify-center bg-spot/10 text-center", className)}>
      {size === "grid" ? (
        <>
          <RiVoiceprintLine className="size-12 text-spot-text" aria-hidden />
          <span className="mt-2 mb-5 w-full min-w-0 px-3">
            <span className="sr-only">{kind}: </span>
            <span className="block truncate text-xs font-medium text-foreground">{name}</span>
            {/* Always one line tall: the mark keeps one height across a row, length known or not. */}
            <span data-testid={length ? "audio-duration" : undefined} className="block min-h-4 text-[11px] leading-4 tabular-nums text-dim">{length}</span>
          </span>
        </>
      ) : size === "strip" ? (
        <>
          {/* The centre is the play's (AudioTilePlay), as a video tile's ▶; the sound mark rides in the length tag. */}
          <span className="sr-only">{kind}: {name}</span>
          <span className={cn(TAG, "bottom-1.5 left-1.5 flex items-center gap-0.5")}>
            <RiVoiceprintLine className="size-3" aria-hidden />
            {length && <span data-testid="audio-duration">{length}</span>}
          </span>
        </>
      ) : (
        <>
          <RiVoiceprintLine className="size-[55%] max-h-6 max-w-6 text-spot-text" aria-hidden />
          <span className="sr-only">{kind}: {name}</span>
        </>
      )}
    </span>
  )
}

/**
 * The tile's play / pause, placed as a sibling of the tile's button (never inside it): grid, in the
 * bottom-right corner a video tile keeps its play state; strip, in the tile's centre. It loads nothing until pressed; one file plays at a time.
 */
export function AudioTilePlay({ src, name, durationSeconds, onPlayingChange, className }: {
  src: string
  name: string
  durationSeconds?: number | null
  onPlayingChange?: (playing: boolean) => void
  className?: string
}) {
  const playback = useAudioPlayback(durationSeconds)
  const { audioProps } = playback
  return (
    <>
      <audio {...audioProps} src={src} preload="none" className="hidden"
        onPlay={(e) => { audioProps.onPlay(e); onPlayingChange?.(true) }}
        onPause={() => { audioProps.onPause(); onPlayingChange?.(false) }}
        onEnded={() => { audioProps.onEnded(); onPlayingChange?.(false) }} />
      <PlayToggle playback={playback} name={name}
        className={cn(
          "size-8 bg-black/55 text-white backdrop-blur-sm hover:bg-black/75 before:absolute before:-inset-1.5 before:content-['']",
          className,
        )}
        iconClassName="size-3.5" />
    </>
  )
}
