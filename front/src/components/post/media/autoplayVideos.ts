"use client"

import { createContext, useContext, useEffect, useState, useSyncExternalStore, type RefObject } from "react"

import { onSlowConnection } from "@/lib/slowConnection"

/**
 * A page that shows example posts playing (the site's "Made with Postory"): inside it a post card's
 * video tile plays muted and looped while it is in view, never under reduced motion. Off everywhere else and on a slow
 * connection — the card keeps the still under ▶.
 */
export const AutoplayVideosContext = createContext(false)

// Read once a visit: a tile that plays never turns back into a still.
let slowOnce: boolean | undefined
const slowAtFirst = () => (slowOnce ??= onSlowConnection())
const noUpdates = () => () => {}

export function useAutoplayVideos(): boolean {
  const on = useContext(AutoplayVideosContext)
  const slow = useSyncExternalStore(noUpdates, slowAtFirst, () => false)
  return on && !slow
}

/** An example's picture waits for its card to come near (the cards sit far below the fold); the app's own loads at once. */
export const useExampleLoading = (): "lazy" | undefined => (useContext(AutoplayVideosContext) ? "lazy" : undefined)

/**
 * Whether a tile's video may load: always in the app; on a page of examples only once the tile is near the view.
 * The page's HTML carries the clips far below the fold, and their first bytes took the line from its own scripts.
 */
export function useVideoNear(frame: RefObject<HTMLElement | null>): boolean {
  const waits = useContext(AutoplayVideosContext)
  const [near, setNear] = useState(false)
  useEffect(() => {
    const el = frame.current
    if (!waits || near || !el) return
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) setNear(true)
    }, { rootMargin: "400px" })
    observer.observe(el)
    return () => observer.disconnect()
  }, [waits, near, frame])
  return !waits || near
}
