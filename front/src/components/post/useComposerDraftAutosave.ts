import { useCallback, useEffect, useRef } from "react"
import { ApiError } from "@/services/apiError"

/** How long typing rests before the draft takes it. */
export const DRAFT_AUTOSAVE_MS = 1500

/**
 * A new post whose draft already exists (a first file or a tag made it) keeps what is typed after it: the draft is
 * saved when typing rests, and at once when the page is hidden or about to go. Quiet, and never the last word: a
 * draft changed, scheduled or deleted elsewhere since refuses it, and it stops there (the user's own save says why).
 */
export function useComposerDraftAutosave({ draftId, content, paused, write }: {
  /** The draft this opening made; null: none yet. */
  draftId: string | null
  /** Everything a save writes, as one string: a change of it is what there is to save. */
  content: string
  paused: boolean
  write: () => Promise<unknown>
}) {
  const latest = useRef({ draftId, content, paused, write })
  useEffect(() => { latest.current = { draftId, content, paused, write } })
  const saved = useRef<string | null>(null)
  const stoppedFor = useRef<string | null>(null)
  const inFlight = useRef<Promise<void> | null>(null)

  const flush = useCallback(async () => {
    // What was typed while a save was on its way goes right after it.
    while (inFlight.current) await inFlight.current
    const now = latest.current
    const key = `${now.draftId}:${now.content}`
    if (!now.draftId || now.paused || stoppedFor.current === now.draftId || saved.current === key) return
    inFlight.current = now.write()
      .then(() => { saved.current = key })
      .catch((error: unknown) => {
        if (error instanceof ApiError && (error.status === 409 || error.status === 404)) stoppedFor.current = now.draftId
      })
      .finally(() => { inFlight.current = null })
    await inFlight.current
  }, [])

  useEffect(() => {
    if (!draftId || paused) return
    const timer = setTimeout(() => { void flush() }, DRAFT_AUTOSAVE_MS)
    return () => clearTimeout(timer)
  }, [draftId, content, paused, flush])

  useEffect(() => {
    if (!draftId) return
    const leave = () => { void flush() }
    const hide = () => { if (document.visibilityState === "hidden") leave() }
    window.addEventListener("beforeunload", leave)
    window.addEventListener("pagehide", leave)
    document.addEventListener("visibilitychange", hide)
    return () => {
      window.removeEventListener("beforeunload", leave)
      window.removeEventListener("pagehide", leave)
      document.removeEventListener("visibilitychange", hide)
    }
  }, [draftId, flush])

  /** The save on its way, over: the user's own save goes after it, never beside it. */
  const settleAutosave = useCallback(async () => { await inFlight.current }, [])
  /** Discard: nothing more is written to this draft. */
  const stopAutosave = useCallback(async () => {
    stoppedFor.current = latest.current.draftId
    await inFlight.current
  }, [])
  return { settleAutosave, stopAutosave }
}
