"use client"

import { useCallback, useEffect, useRef } from "react"
import type { ComposerInitialStep } from "@/components/post/composerContext"

/**
 * The once-per-opening gate of a composer's `initialStep` (a posts-list card's
 * quick button): `take(step)` is true the first time it is asked
 * for the step the composer opened on, false after — so a part that remounts
 * (the editor turning into a thread, a tab switch) never runs it again. Read
 * only from effects and callbacks, never during render.
 */
export function useComposerInitialStep(open: boolean, initialStep: ComposerInitialStep | undefined) {
  const takenRef = useRef(false)
  useEffect(() => {
    if (!open) takenRef.current = false
  }, [open])
  return useCallback((step: ComposerInitialStep) => {
    if (!open || initialStep !== step || takenRef.current) return false
    takenRef.current = true
    return true
  }, [open, initialStep])
}
