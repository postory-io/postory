"use client"

import { useCallback, useEffect, useRef, useState, type SyntheticEvent } from "react"

/** The page's one sounding file: a new play pauses it (one audio at a time, across every audio component). */
let current: HTMLAudioElement | null = null

function claim(el: HTMLAudioElement) {
  if (current && current !== el && !current.paused) current.pause()
  current = el
}

/** A play the user's next tap interrupted, or one the browser refused: no error, the file stays playable. */
const QUIET_PLAY_ERRORS = new Set(["AbortError", "NotAllowedError"])

/**
 * One `<audio>`'s state for a play control: spread `audioProps` on the element, then `toggle` and
 * `seek` drive it. The length is the library's when known, else the file's own once its metadata loads.
 */
export function useAudioPlayback(durationSeconds?: number | null) {
  const ref = useRef<HTMLAudioElement>(null)
  const [playing, setPlaying] = useState(false)
  const [waiting, setWaiting] = useState(false)
  const [time, setTime] = useState(0)
  const [fileDuration, setFileDuration] = useState<number | null>(null)
  const [broken, setBroken] = useState(false)
  const known = durationSeconds && durationSeconds > 0 ? durationSeconds : null
  const duration = known ?? fileDuration

  useEffect(() => {
    const el = ref.current
    // A server-rendered element can load its metadata (or fail) before hydration attaches the handlers.
    if (el && el.readyState >= 1 && Number.isFinite(el.duration) && el.duration > 0) setFileDuration(el.duration)
    if (el?.error) setBroken(true)
    return () => {
      if (current === el) current = null
    }
  }, [])

  const toggle = useCallback(() => {
    const el = ref.current
    if (!el || broken) return
    if (!el.paused) {
      el.pause()
      return
    }
    claim(el)
    setWaiting(true)
    void el.play()?.catch((err: unknown) => {
      setWaiting(false)
      setPlaying(false)
      if (!(err instanceof DOMException && QUIET_PLAY_ERRORS.has(err.name))) setBroken(true)
    })
  }, [broken])

  const seek = useCallback((seconds: number) => {
    const el = ref.current
    if (!el) return
    el.currentTime = seconds
    setTime(seconds)
  }, [])

  const audioProps = {
    ref,
    onPlay: (e: SyntheticEvent<HTMLAudioElement>) => { claim(e.currentTarget); setPlaying(true) },
    onPlaying: () => setWaiting(false),
    onWaiting: () => setWaiting(true),
    onPause: () => { setPlaying(false); setWaiting(false) },
    onEnded: () => { setPlaying(false); setWaiting(false) },
    onTimeUpdate: (e: SyntheticEvent<HTMLAudioElement>) => setTime(e.currentTarget.currentTime),
    onLoadedMetadata: (e: SyntheticEvent<HTMLAudioElement>) => {
      const d = e.currentTarget.duration
      if (Number.isFinite(d) && d > 0) setFileDuration(d)
    },
    onError: () => { setBroken(true); setPlaying(false); setWaiting(false) },
  }

  return { audioProps, playing, waiting, time, duration, broken, toggle, seek }
}
