import { useCallback } from "react"
import type { InitialPart } from "@/hooks/useThreadComposer"
import type { PartInput, PostMedia } from "@/types/post"
import type { ComposerLifecycleStage } from "@/components/post/composerContext"

/**
 * One copy target's state right before an assistant edit, restored by its Undo:
 * the Original's text and thread parts, or an account's own version (either map).
 */
export interface CopySnapshot {
  isThread: boolean
  content: string
  threadParts: PartInput[]
  /** The single-post attachments (`newPostMedia`), which a collapse to one part rewrites. */
  media: PostMedia[]
  partsOverride?: PartInput[]
  contentOverride?: string
}

/**
 * `texts` as parts. Each keeps the media, wait and segment id of the part it comes
 * from (`sources`, 1-based; without them, the part at its index), so a split post
 * leaves its comment's wait and picture on the comment; the media of a part the edit dropped moves onto the last part, so no
 * attachment the user added is lost by a shorter thread.
 */
export function partsFromTexts(texts: string[], previous: PartInput[], sources?: (number | null)[]): PartInput[] {
  const from = texts.map((_, index) => {
    if (sources?.length !== texts.length) return index
    const source = sources[index]
    return source == null ? -1 : source - 1
  })
  const parts: PartInput[] = texts.map((content, index) => {
    const before = previous[from[index]]
    return {
      ...(before?.id ? { id: before.id } : {}),
      content,
      mediaIds: before?.mediaIds ?? [],
      ...(index > 0 && before?.delaySeconds !== undefined ? { delaySeconds: before.delaySeconds } : {}),
    }
  })
  const orphaned = previous.filter((_, index) => !from.includes(index)).flatMap((part) => part.mediaIds)
  if (orphaned.length && parts.length) {
    const last = parts[parts.length - 1]
    parts[parts.length - 1] = { ...last, mediaIds: [...new Set([...last.mediaIds, ...orphaned])] }
  }
  return parts
}

/**
 * Reads and writes a copy target's parts for the assistant: the Original's thread
 * (`threadPartsRef`, re-seeding the thread editor) or an account's version
 * (`partsOverrides`). A one-part answer outside thread mode goes through
 * `setCopyContent`, the same path as every single-post edit.
 */
export function useAssistantCopyParts(ctx: ComposerLifecycleStage) {
  const {
    isThread, setIsThread, threadPartsRef, newPostContent, setNewPostContent, newPostMedia,
    threadMedia, threadInitialParts, setThreadInitialParts, partsOverrides, setPartsOverrides,
    contentOverrides, setContentOverrides, setThreadEditorRevision, setHasPendingEdits, setCopyContent,
    syncNewPostMedia,
  } = ctx

  const canonical = useCallback((): PartInput[] => (
    isThread && threadPartsRef.current.length > 0
      ? threadPartsRef.current
      : [{ content: newPostContent, mediaIds: newPostMedia.map((item) => item.id) }]
  ), [isThread, newPostContent, newPostMedia])

  /** The parts `target` sends now: its own version, else the Original's. */
  const copyParts = useCallback((target: "shared" | string): PartInput[] => {
    const original = canonical()
    if (target === "shared") return original
    if (partsOverrides[target]) return partsOverrides[target]
    if (contentOverrides[target] !== undefined) {
      return [{ content: contentOverrides[target], mediaIds: original[0]?.mediaIds ?? [] }]
    }
    return original
  }, [canonical, partsOverrides, contentOverrides])

  const snapshot = useCallback((target: "shared" | string): CopySnapshot => ({
    isThread,
    content: newPostContent,
    threadParts: [...threadPartsRef.current],
    media: newPostMedia,
    partsOverride: target === "shared" ? undefined : partsOverrides[target],
    contentOverride: target === "shared" ? undefined : contentOverrides[target],
  }), [isThread, newPostContent, newPostMedia, partsOverrides, contentOverrides])

  const toInitialParts = useCallback((parts: PartInput[]): InitialPart[] => {
    const mediaById = new Map<string, PostMedia>(
      [...newPostMedia, ...threadMedia, ...threadInitialParts.flatMap((part) => part.media)]
        .map((item) => [item.id, item]),
    )
    return parts.map((part, index) => ({
      ...(part.id ? { segmentId: part.id } : {}),
      ...(index > 0 && part.delaySeconds !== undefined ? { delaySeconds: part.delaySeconds } : {}),
      content: part.content,
      media: part.mediaIds.map((id) => mediaById.get(id)).filter((item): item is PostMedia => !!item),
    }))
  }, [newPostMedia, threadMedia, threadInitialParts])

  /** Write `texts` into `target` (shared or one account), part by part. */
  const writeParts = useCallback((target: "shared" | string, texts: string[], sources?: (number | null)[]) => {
    const parts = partsFromTexts(texts, copyParts(target), sources)
    if (parts.length === 1 && !isThread) {
      setCopyContent(target, parts[0].content)
      return
    }
    setHasPendingEdits(true)
    if (target === "shared") {
      threadPartsRef.current = parts
      setNewPostContent(parts[0].content)
      setThreadInitialParts(toInitialParts(parts))
      // One part is a single post, saved from `newPostMedia`: carry the part's
      // attachments there (as un-threading by hand does), or the save drops them.
      if (parts.length === 1) syncNewPostMedia(toInitialParts(parts)[0].media)
    } else {
      setPartsOverrides((previous) => ({ ...previous, [target]: parts }))
      if (threadPartsRef.current.length === 0) {
        threadPartsRef.current = canonical()
        setThreadInitialParts(toInitialParts(threadPartsRef.current))
      }
    }
    // A one-part answer in thread mode stays a thread only while another copy is one.
    const otherMultipart = target === "shared"
      ? Object.values(partsOverrides).some((p) => p.length > 1)
      : threadPartsRef.current.length > 1
        || Object.entries(partsOverrides).some(([id, p]) => id !== target && p.length > 1)
    setIsThread(parts.length > 1 || otherMultipart)
    setThreadEditorRevision((value) => value + 1)
  }, [copyParts, isThread, partsOverrides, canonical, toInitialParts, setCopyContent, syncNewPostMedia])

  /** Put `target` back exactly as `snap` holds it (the assistant's Undo). */
  const restoreSnapshot = useCallback((target: "shared" | string, snap: CopySnapshot) => {
    setHasPendingEdits(true)
    if (target === "shared") {
      threadPartsRef.current = snap.threadParts
      setNewPostContent(snap.content)
      // The files it had, as they are now: a picture put on a background since stays on it.
      const now = new Map(newPostMedia.map((item) => [item.id, item]))
      syncNewPostMedia(snap.media.map((item) => now.get(item.id) ?? item))
      if (snap.isThread) setThreadInitialParts(toInitialParts(snap.threadParts))
    } else {
      const put = <T,>(previous: Record<string, T>, value: T | undefined) => {
        const next = { ...previous }
        if (value === undefined) delete next[target]
        else next[target] = value
        return next
      }
      setPartsOverrides((previous) => put(previous, snap.partsOverride))
      setContentOverrides((previous) => put(previous, snap.contentOverride))
    }
    setIsThread(snap.isThread)
    setThreadEditorRevision((value) => value + 1)
  }, [toInitialParts, syncNewPostMedia, newPostMedia])

  return { copyParts, snapshot, writeParts, restoreSnapshot }
}
