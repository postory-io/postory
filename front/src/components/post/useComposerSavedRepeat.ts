import { useCallback, useEffect, useRef, useState } from "react"

import { getPostRepeat, type PostRepeat } from "@/services/postRepeat"
import type { Post } from "@/types/post"

/** The repeat the server holds for the opened post. */
export interface SavedRepeat {
  /** Null until it is read, and for a post that cannot repeat (nothing to read). */
  state: PostRepeat | null
  load: "loading" | "ready" | "error"
  retry: () => void
  /** What a change made here was answered. */
  store: (state: PostRepeat) => void
}

/**
 * The opened post's saved repeat, scheduled or not: "Cancel schedule" keeps the
 * interval, so a draft holds one that starts again with its next schedule. A
 * read that has not answered or failed is never shown as "no repeat"; the
 * post changing elsewhere reads again, the last answer staying in view.
 */
export function useComposerSavedRepeat({ open, initialPost, sessionId, setMode }: {
  open: boolean
  initialPost?: Pick<Post, "id" | "replyTo"> | null
  sessionId?: string
  setMode?: boolean
}): { savedRepeat: SavedRepeat } {
  // A Studio shadow, a reply and a Set never repeat (the API refuses the first two).
  const postId = open && initialPost && !sessionId && !setMode && !initialPost.replyTo ? initialPost.id : null
  const [read, setRead] = useState<{ postId: string; state: PostRepeat } | null>(null)
  const [failedFor, setFailedFor] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const requestRef = useRef(0)

  useEffect(() => {
    if (!postId) return
    const request = ++requestRef.current
    getPostRepeat(postId).then(
      (state) => {
        if (request !== requestRef.current) return
        setRead({ postId, state })
        setFailedFor(null)
      },
      () => {
        if (request === requestRef.current) setFailedFor(postId)
      },
    )
  }, [postId, initialPost, attempt])

  const retry = useCallback(() => {
    setFailedFor(null)
    setAttempt((value) => value + 1)
  }, [])
  const store = useCallback((state: PostRepeat) => {
    // A read sent before this change would answer the repeat it replaced.
    requestRef.current++
    setRead({ postId: state.post_id, state })
    setFailedFor(null)
  }, [])
  const mine = postId !== null && read?.postId === postId ? read.state : null
  return {
    savedRepeat: {
      state: mine,
      load: postId === null || mine ? "ready" : failedFor === postId ? "error" : "loading",
      retry,
      store,
    },
  }
}
