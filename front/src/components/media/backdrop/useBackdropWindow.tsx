"use client"

import dynamic from "next/dynamic"
import { useCallback, useState, type ReactNode } from "react"

import { useAccessState } from "@/hooks/useAccessState"
import type { BackdropResult } from "@/services/backdrops"

import type { BackdropSource, BackdropTarget } from "./BackdropDialog"

/** Loaded on first use: the window holds the Media library's own parts, and Media opens it (an import cycle). */
const BackdropDialog = dynamic(() => import("./BackdropDialog").then((m) => m.BackdropDialog), { ssr: false })

/**
 * "Put on a background" anywhere an image is: `start` opens the window on it (view mode gets the plans instead, as
 * for any new Media file), `dialog` goes in the host's tree, `onDone` takes the new file.
 */
export function useBackdropWindow(source: BackdropSource, onDone: (result: BackdropResult, target: BackdropTarget) => void | Promise<void>): {
  start: (target: BackdropTarget) => void
  dialog: ReactNode
} {
  const { planFirst } = useAccessState()
  const [target, setTarget] = useState<BackdropTarget | null>(null)
  const [used, setUsed] = useState(false)
  const start = useCallback((next: BackdropTarget) => {
    if (planFirst()) return
    setUsed(true)
    setTarget(next)
  }, [planFirst])
  return {
    start,
    dialog: used ? (
      <BackdropDialog target={target} source={source} onClose={() => setTarget(null)}
        onDone={(result) => target ? onDone(result, target) : undefined} />
    ) : null,
  }
}
