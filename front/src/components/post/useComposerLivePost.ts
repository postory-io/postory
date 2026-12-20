import { useCallback, useEffect, useRef, useState } from "react"

import { newPostChangeSource, notifyPostChanged, onPostChanged } from "@/lib/postChanged"
import { reportClientError } from "@/lib/reportClientError"
import { getPost } from "@/services/posts"
import { ApiError } from "@/services/apiError"
import type { ComposerView } from "@/components/post/composerContext"
import type { Post } from "@/types/post"

export interface LivePost {
  /** The post the window edits: its opener's, or a newer copy read since. */
  post: Post | undefined
  /** A newer copy into the open window; `fresh`: the window starts over on it, unsaved edits dropped. */
  take: (post: Post, fresh?: boolean) => void
  /** Keys the window: a new one mounts it anew. */
  revision: number
}

/** The open window's post. A new object from the opener (another post, its own refresh) wins over the copy read here. */
export function useComposerLivePost(given: Post | undefined): LivePost {
  const [live, setLive] = useState<{ given: Post | undefined; post: Post } | null>(null)
  const [revision, setRevision] = useState(0)
  const take = useCallback((post: Post, fresh = false) => {
    setLive({ given, post })
    if (fresh) setRevision((value) => value + 1)
  }, [given])
  return { post: live && live.given === given ? live.post : given, take, revision }
}

/** The files the window holds for its post, in order, with those it takes off at the next save. */
function heldMedia(c: ComposerView): { shown: string[]; leaving: Set<string> } {
  const shown = c.isThread
    ? c.threadPartsRef.current.flatMap((part) => part.mediaIds)
    : c.newPostMedia.map((item) => item.id)
  return { shown, leaving: c.pendingMediaRemovalsRef.current }
}

const postMedia = (post: Post): string[] =>
  [...post.media, ...post.segments.flatMap((segment) => segment.media)].map((item) => item.id)

/**
 * The open post window and the same post changed elsewhere (a chat, another tab): told of a change, or back in focus,
 * it reads the post again. A newer text or other files replace what it shows when nothing is unsaved; with unsaved
 * edits nothing is touched and `changedElsewhere` asks to Reload. The files are compared beside the edit version,
 * which leaves them out. Its own saves are told to the rest once it closes, its deliveries written by then.
 */
export function useComposerLiveSync(c: ComposerView, live: LivePost): { changedElsewhere: boolean; reload: () => void } {
  const { open, isEditMode, sessionId, setMode, initialPost } = c
  const watched = open && isEditMode && !sessionId && !setMode ? initialPost?.id ?? null : null
  const [newer, setNewer] = useState<Post | null>(null)
  const [source] = useState(newPostChangeSource)
  // The window's own save or upload is still landing: what the server holds is half of it.
  const settling = c.isBusy || c.mediaIsUploading
  const readRef = useRef(0)
  const missedRef = useRef(false)
  const latest = useRef({ c, live, settling })
  useEffect(() => { latest.current = { c, live, settling } })

  const showFresh = useCallback((post: Post) => {
    const now = latest.current.c
    // The editor of a thread is seeded once, as it mounts: it goes and the hydration brings it back on the new parts.
    now.setIsThread(false)
    now.threadPartsRef.current = []
    now.setThreadInitialParts([])
    now.setThreadMedia([])
    now.setVersionBases({})
    latest.current.live.take(post)
    setNewer(null)
  }, [])

  const look = useCallback(async (postId: string, told: boolean) => {
    if (latest.current.settling) {
      missedRef.current = true
      return
    }
    const read = ++readRef.current
    let post: Post
    try {
      post = await getPost(postId)
    } catch (error) {
      if (!(error instanceof ApiError)) reportClientError("[composer] Failed to read the post again", error)
      return
    }
    const { c: now, settling: busy } = latest.current
    if (read !== readRef.current || !now.open || now.initialPost?.id !== postId) return
    if (busy) {
      missedRef.current = true
      return
    }
    const known = now.editedFromVersion()
    const { shown, leaving } = heldMedia(now)
    const stored = postMedia(post)
    const unsaved = now.hasPendingEdits || now.assistantBusy
    const held = new Set([...shown, ...leaving])
    const otherFiles = unsaved
      ? stored.length !== held.size || stored.some((id) => !held.has(id))
      : stored.join() !== shown.join()
    const changed = (!!known && !!post.editVersion && known !== post.editVersion) || otherFiles
    // Found by the window itself (an AI app's or the API's change): the lists and chats around it have not heard.
    if (changed && !told) notifyPostChanged({ postId, from: source })
    if (!unsaved) {
      // Told of a change with the same text and files: its deliveries or status moved.
      if (changed || told) showFresh(post)
      return
    }
    setNewer(changed ? post : null)
    if (!changed && told) now.retryPlanRows()
  }, [showFresh, source])

  useEffect(() => {
    if (!watched) return
    const onFocus = () => { if (document.visibilityState !== "hidden") void look(watched, false) }
    const off = onPostChanged(({ postId, from }) => {
      if (postId === watched && from !== source) void look(watched, true)
    })
    window.addEventListener("focus", onFocus)
    document.addEventListener("visibilitychange", onFocus)
    return () => {
      off()
      window.removeEventListener("focus", onFocus)
      document.removeEventListener("visibilitychange", onFocus)
      readRef.current += 1
      missedRef.current = false
      setNewer(null)
    }
  }, [watched, source, look])

  useEffect(() => {
    if (settling || !missedRef.current || !watched) return
    missedRef.current = false
    void look(watched, true)
  }, [settling, watched, look])

  const { wroteRef } = c
  useEffect(() => {
    if (!open) return
    return () => {
      const postId = wroteRef.current
      wroteRef.current = null
      if (postId) notifyPostChanged({ postId, from: source })
    }
  }, [open, source, wroteRef])

  return {
    changedElsewhere: newer !== null && !!watched,
    reload: () => { if (newer) live.take(newer, true) },
  }
}
