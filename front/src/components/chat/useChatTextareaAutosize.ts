"use client"

import { useCallback, useEffect, type RefObject } from "react"
import { autoSizeTextarea } from "@/lib/autoSizeTextarea"

/** The tallest the field grows. */
const MAX_PX = 500
/** On a touch screen, its share of the height left over the keyboard: the tools and Send stay in view under a long text. */
const TOUCH_SHARE = 0.38
/** Two lines, however low the screen (a phone on its side). */
const TOUCH_MIN_PX = 48

function maxHeight(): number {
  if (typeof window.matchMedia !== "function" || !window.matchMedia("(pointer: coarse)").matches) return MAX_PX
  const viewport = window.visualViewport
  // Times the scale: a pinch zoom is no keyboard.
  const visible = viewport ? viewport.height * viewport.scale : window.innerHeight
  return Math.min(MAX_PX, Math.max(TOUCH_MIN_PX, Math.round(visible * TOUCH_SHARE)))
}

/** Chat inputs cap their height and use JS sizing even in field-sizing browsers. */
export function useChatTextareaAutosize(ref: RefObject<HTMLTextAreaElement | null>, message: string) {
  const resize = useCallback(() => autoSizeTextarea(ref.current, { maxHeight: maxHeight() }), [ref])
  useEffect(() => {
    resize()
    const id = requestAnimationFrame(resize)
    return () => cancelAnimationFrame(id)
  }, [message, resize])
  // A new width wraps the text anew, and a box that moved (Home's composer floating at the
  // page's foot drops the hero's min height) needs its height read again, not the old pixels.
  useEffect(() => {
    const el = ref.current
    if (!el || typeof ResizeObserver === "undefined") return
    let width = el.offsetWidth
    const observer = new ResizeObserver(() => {
      if (el.offsetWidth === width) return
      width = el.offsetWidth
      resize()
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [ref, resize])
  // The keyboard opened or closed, or the phone turned: the cap follows the height left.
  useEffect(() => {
    const viewport = window.visualViewport
    if (!viewport) return
    viewport.addEventListener("resize", resize)
    return () => viewport.removeEventListener("resize", resize)
  }, [resize])
}
