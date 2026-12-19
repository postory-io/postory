"use client"

import { Film } from "lucide-react"
import { useEffect, useRef, useState } from "react"

import { cn } from "@/lib/utils"

/** A play the hover's end interrupted, or one the browser refused: no error, the frame stays. */
const QUIET_PLAY_ERRORS = new Set(["AbortError", "NotAllowedError"])

interface Props {
  url: string
  /** Its length when the library knows it: the frame is its midpoint, with no wait for metadata. */
  durationSeconds?: number | null
  /** The pointer is over the tile: play it muted, in a loop; back to the midpoint frame after. */
  playing?: boolean
  /** The video's own state, from its events: true once it really plays, false once it pauses or ends. */
  onPlayingChange?: (playing: boolean) => void
  /** The file's own length once its metadata loads (a tile that shows it with no library length). */
  onDuration?: (seconds: number) => void
  className?: string
}

/**
 * A library video's frame from its midpoint (a 60 s video at 30 s), drawn by the browser from the
 * file itself (no stored poster): the `<video>` mounts only once the tile nears the viewport, so a
 * big library does not fetch every file at once, and loads only its metadata until a hover plays
 * it — always muted. The film placeholder shows until the frame paints, and stays on an error.
 */
export function MediaTileVideoFrame({ url, durationSeconds, playing = false, onPlayingChange, onDuration, className }: Props) {
  const ref = useRef<HTMLSpanElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const [near, setNear] = useState(false)
  const [painted, setPainted] = useState(false)
  const [broken, setBroken] = useState(false)
  const known = durationSeconds && durationSeconds > 0 ? durationSeconds / 2 : null

  useEffect(() => {
    const el = ref.current
    if (!el || near) return
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        setNear(true)
        observer.disconnect()
      }
    }, { rootMargin: "300px" })
    observer.observe(el)
    return () => observer.disconnect()
  }, [near])

  useEffect(() => {
    const el = video.current
    if (!el || broken) return
    if (playing) {
      el.muted = true
      el.play().catch((err: unknown) => {
        if (!(err instanceof DOMException && QUIET_PLAY_ERRORS.has(err.name))) throw err
      })
      return
    }
    if (!el.paused) {
      el.pause()
      // Back to the midpoint: the library's length, else the file's own.
      el.currentTime = known ?? (Number.isFinite(el.duration) ? el.duration / 2 : 0)
    }
  }, [playing, near, broken, known])

  return (
    <span ref={ref} className="relative block size-full">
      {!painted && (
        <span className="absolute inset-0 flex items-center justify-center bg-gradient-to-br from-muted to-line2/60 text-dim">
          <Film className="size-8" aria-hidden />
        </span>
      )}
      {near && !broken && (
        <video
          ref={video}
          src={known ? `${url}#t=${known.toFixed(2)}` : url}
          preload="metadata"
          muted
          loop
          playsInline
          disablePictureInPicture
          tabIndex={-1}
          aria-hidden
          data-playing={playing || undefined}
          onLoadedMetadata={(event) => {
            const el = event.currentTarget
            if (Number.isFinite(el.duration)) onDuration?.(el.duration)
            if (!known && Number.isFinite(el.duration)) el.currentTime = el.duration / 2
          }}
          // Without a known length the first frame would flash before the seek to the midpoint.
          onLoadedData={() => { if (known) setPainted(true) }}
          onSeeked={() => setPainted(true)}
          onPlaying={() => onPlayingChange?.(true)}
          onPause={() => onPlayingChange?.(false)}
          onEnded={() => onPlayingChange?.(false)}
          onError={() => { setBroken(true); onPlayingChange?.(false) }}
          className={cn("pointer-events-none size-full object-cover", !painted && "opacity-0", className)}
        />
      )}
    </span>
  )
}
