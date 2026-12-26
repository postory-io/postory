"use client"

import * as React from "react"

/** The <html> property ThemedToaster lifts its bottom toasts by. */
export const TOAST_RESERVE = "--toast-reserve"

/**
 * While the composer sits docked at the bottom of the screen, bottom toasts rise
 * above it: one covered the quick-action row. A composer higher up
 * (an empty Home) reserves nothing. A bar around it marked `data-toast-reserve` is measured whole
 * (the chat's "Post N" chip sits above the box).
 */
export function useToastReserve(ref: React.RefObject<HTMLElement | null>) {
  React.useEffect(() => {
    const el = ref.current?.closest<HTMLElement>("[data-toast-reserve]") ?? ref.current
    if (!el || typeof ResizeObserver === "undefined") return
    const root = document.documentElement
    const measure = () => {
      const rect = el.getBoundingClientRect()
      const docked = rect.height > 0 && window.innerHeight - rect.bottom < 120
      root.style.setProperty(TOAST_RESERVE, docked ? `${Math.round(window.innerHeight - rect.top)}px` : "0px")
    }
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    // What it stands under can grow and push it to the bottom (Media's grid under the selection bar).
    if (el.parentElement) observer.observe(el.parentElement)
    window.addEventListener("resize", measure)
    return () => {
      observer.disconnect()
      window.removeEventListener("resize", measure)
      root.style.removeProperty(TOAST_RESERVE)
    }
  }, [ref])
}
