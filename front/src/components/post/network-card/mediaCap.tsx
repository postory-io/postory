"use client"

import { createContext, useContext, type ReactNode } from "react"
import { CARD_MAX_HEIGHT } from "@/components/post/media/mediaLayout"

/**
 * How tall a network card's media may stand. None (the composer's preview, the
 * chat): the network's own full size. The posts list's cards cap it
 * (`CARD_MAX_HEIGHT`), so a TikTok, a Reel or a Short reads
 * whole in a scannable list: a frame keeps its shape and its width follows.
 */
const MediaCapContext = createContext<number | null>(null)

export function CardMediaCap({ children, maxHeight = CARD_MAX_HEIGHT }: { children: ReactNode; maxHeight?: number }) {
  return <MediaCapContext.Provider value={maxHeight}>{children}</MediaCapContext.Provider>
}

/** The cap the host set, px; null: the network's own size. */
export function useCardMediaCap(): number | null {
  return useContext(MediaCapContext)
}

/** A frame of `ratio` (width / height) no taller than `cap`: its CSS max-width; none without a cap. */
export function cappedFrameWidth(cap: number | null, ratio: number): string | undefined {
  return cap ? `${Math.round(cap * ratio)}px` : undefined
}
