import { useCallback, useReducer, useRef, useState } from "react"
import { getPublishPrefs, type PublishPrefs } from "@/services/publishPrefs"
import type { ComposerStateStage } from "@/components/post/composerContext"
import type { AutoPlug, Post } from "@/types/post"
import type { RepeatChoice } from "@/services/postRepeat"

/** A phone shows one pane at a time: the editor, or what the post will look like. */
export type ComposerPhoneView = "editor" | "preview"

/**
 * The composer's fields beside the text: the first comment and its wait, the
 * Auto-plug, each account's own comment, the phone's pane, and the accounts' finishers
 * (read once per open, for the preview and the settings block).
 *
 * `hydrateExtras` runs in the lifecycle's hydration; `resetExtras` in `resetState`.
 */
export function useComposerExtras(ctx: ComposerStateStage) {
  const { setHasPendingEdits } = ctx
  const [firstComment, setFirstCommentState] = useState("")
  const [firstCommentDelaySeconds, setFirstCommentDelayState] = useState<number | null>(null)
  /** Accounts with their own comment ("" = none there). */
  const [commentOverrides, setCommentOverrides] = useState<Record<string, string>>({})
  /** The Auto-plug; null = none. */
  const [autoPlug, setAutoPlugState] = useState<AutoPlug | null>(null)
  const [phoneView, setPhoneView] = useState<ComposerPhoneView>("editor")
  /** A repeat chosen before the post has a delivery time: set once it is scheduled. */
  const [repeatChoice, setRepeatChoice] = useState<RepeatChoice | null>(null)
  const [publishPrefs, setPublishPrefs] = useState<Record<string, PublishPrefs>>({})
  const requestedPrefsRef = useRef<Set<string>>(new Set())
  // The shared thread lives in a ref; the preview re-renders on this tick.
  const [livePartsRevision, bumpLiveParts] = useReducer((value: number) => value + 1, 0)

  /** Load a saved post's comment fields (the lifecycle's hydration on open). */
  const hydrateExtras = useCallback((post: Post) => {
    setFirstCommentState(post.firstComment ?? "")
    setFirstCommentDelayState(post.firstCommentDelaySeconds ?? null)
    setAutoPlugState(post.autoPlug ?? null)
    setCommentOverrides(
      Object.fromEntries(
        Object.entries(post.perConnectionSettings ?? {})
          .filter(([, settings]) => typeof settings.commentOverride === "string")
          .map(([id, settings]) => [id, settings.commentOverride as string]),
      ),
    )
  }, [])

  const setFirstComment = useCallback((value: string) => {
    setFirstCommentState(value)
    setHasPendingEdits(true)
  }, [setHasPendingEdits])

  const setFirstCommentDelaySeconds = useCallback((value: number | null) => {
    setFirstCommentDelayState(value)
    setHasPendingEdits(true)
  }, [setHasPendingEdits])

  const setAutoPlug = useCallback((value: AutoPlug | null) => {
    setAutoPlugState(value)
    setHasPendingEdits(true)
  }, [setHasPendingEdits])

  /** `undefined` = the post's comment again; a string (even "") = this account's own. */
  const setCommentOverride = useCallback((connectionId: string, value: string | undefined) => {
    setCommentOverrides((previous) => {
      const next = { ...previous }
      if (value === undefined) delete next[connectionId]
      else next[connectionId] = value
      return next
    })
    setHasPendingEdits(true)
  }, [setHasPendingEdits])

  /** Read an account's finisher once per open; failures leave it unknown (no finisher shown). */
  const ensurePublishPrefs = useCallback((connectionId: string) => {
    if (requestedPrefsRef.current.has(connectionId)) return
    requestedPrefsRef.current.add(connectionId)
    getPublishPrefs(connectionId)
      .then((prefs) => setPublishPrefs((previous) => ({ ...previous, [connectionId]: prefs })))
      .catch(() => requestedPrefsRef.current.delete(connectionId))
  }, [])

  const storePublishPrefs = useCallback((prefs: PublishPrefs) => {
    setPublishPrefs((previous) => ({ ...previous, [prefs.connection_id]: prefs }))
  }, [])

  const resetExtras = useCallback(() => {
    setFirstCommentState("")
    setFirstCommentDelayState(null)
    setAutoPlugState(null)
    setCommentOverrides({})
    setPhoneView("editor")
    setRepeatChoice(null)
    setPublishPrefs({})
    requestedPrefsRef.current = new Set()
  }, [])

  return {
    firstComment, setFirstComment, firstCommentDelaySeconds, setFirstCommentDelaySeconds,
    autoPlug, setAutoPlug, commentOverrides, setCommentOverride, phoneView, setPhoneView, repeatChoice, setRepeatChoice,
    publishPrefs, ensurePublishPrefs, storePublishPrefs, hydrateExtras, resetExtras, livePartsRevision,
    bumpLiveParts,
  }
}
