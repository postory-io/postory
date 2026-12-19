"use client"

import { useCallback, useRef, useState } from "react"

/**
 * The side of its trigger a popover opens on: where there is more room, read when it
 * opens. A composer high on the page (the start page's hero) opens its
 * settings downward, one docked at the bottom (a chat) upward — a popover capped to the
 * room on one side never flips by itself.
 */
export function useRoomySide<T extends HTMLElement = HTMLButtonElement>() {
  const ref = useRef<T>(null)
  const [side, setSide] = useState<"top" | "bottom">("top")
  /** Call as it opens. */
  const measure = useCallback(() => {
    const rect = ref.current?.getBoundingClientRect()
    if (!rect) return
    setSide(window.innerHeight - rect.bottom > rect.top ? "bottom" : "top")
  }, [])
  return { ref, side, measure }
}
