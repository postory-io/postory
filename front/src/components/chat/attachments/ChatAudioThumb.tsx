"use client"

import { Pause, Play } from "lucide-react"
import { useRef, useState } from "react"
import { useIntl } from "react-intl"

import { formatDuration } from "@/components/post/media/mediaLayout"
import { RiVoiceprintLine } from "@/components/ui/reactIconsSubset"
import { cn } from "@/lib/utils"

/**
 * A chat audio's tile: a sound mark, its length, and a play button that plays it in place —
 * an audio has nothing to open full size.
 */
export function ChatAudioThumb({ url, durationSeconds, compact = false, dim = false }: {
  url: string | null
  durationSeconds?: number | null
  /** A sent message's small thumbnail: the mark and play, no length. */
  compact?: boolean
  dim?: boolean
}) {
  const intl = useIntl()
  const audio = useRef<HTMLAudioElement>(null)
  const [playing, setPlaying] = useState(false)
  const [own, setOwn] = useState<number | null>(null)
  const seconds = durationSeconds && durationSeconds > 0 ? durationSeconds : own
  const toggle = () => {
    const el = audio.current
    if (!el) return
    if (el.paused) void el.play().catch(() => setPlaying(false))
    else el.pause()
  }
  return (
    <span className={cn("relative flex size-full flex-col items-center justify-center gap-1 bg-spot/10 text-spot-text", dim && "opacity-60")} data-testid="chat-audio-thumb">
      {/* The shared audio mark (AudioTileFace): the voiceprint on the accent tint, as in Media. */}
      <RiVoiceprintLine className={compact ? "size-4" : "size-6"} aria-hidden />
      {/* The length at the bottom right, clear of the Play button at the left (it hid half of it). */}
      {!compact && seconds ? <span className="absolute bottom-2 right-1.5 text-[11px] font-medium leading-none tabular-nums text-faint">{formatDuration(seconds)}</span> : null}
      {url && (
        <>
          <audio
            ref={audio}
            src={url}
            preload="metadata"
            onLoadedMetadata={(e) => setOwn(Number.isFinite(e.currentTarget.duration) ? e.currentTarget.duration : null)}
            onPlay={() => setPlaying(true)}
            onPause={() => setPlaying(false)}
            onEnded={() => setPlaying(false)}
          />
          <button
            type="button"
            onClick={toggle}
            aria-label={playing
              ? intl.formatMessage({ id: "chat.attach.audio_pause", defaultMessage: "Pause" })
              : intl.formatMessage({ id: "chat.attach.audio_play", defaultMessage: "Play" })}
            className={cn(
              "absolute flex cursor-pointer items-center justify-center rounded-full bg-black/55 text-white backdrop-blur-sm hover:bg-black/75",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80",
              compact ? "bottom-1 left-1 size-5" : "bottom-1.5 left-1.5 size-6",
            )}
          >
            {playing ? <Pause className={compact ? "size-2.5" : "size-3"} aria-hidden /> : <Play className={cn("fill-current", compact ? "size-2.5" : "size-3")} aria-hidden />}
          </button>
        </>
      )}
    </span>
  )
}
