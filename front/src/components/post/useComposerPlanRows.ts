import { useCallback, useEffect, useRef, useState } from "react"

import { UNRESOLVED, type Unresolved } from "@/components/post/composerPlan"
import { listPostRows } from "@/services/scheduled-posts"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

/**
 * The opened post's delivery rows, read by the composer itself: every row of
 * the post by its id, however many pages (a list's rows are one page of its
 * posts, a caller's failed read comes back as none). Unresolved until a read
 * succeeds — nothing is planned or sent before — and a failed first read says
 * so, to be retried. The caller's rows changing (its refresh) reads again; a
 * failed refresh keeps the last plan.
 */
export function useComposerPlanRows({ open, initialPost, initialScheduledPosts }: {
  open: boolean
  initialPost?: Pick<Post, "id"> | null
  /** The caller's own read: only a signal that it refreshed. */
  initialScheduledPosts?: readonly ScheduledPost[]
}) {
  const postId = open ? initialPost?.id ?? null : null
  const [read, setRead] = useState<{ postId: string; rows: ScheduledPost[] } | null>(null)
  const [failedFor, setFailedFor] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const requestRef = useRef(0)

  useEffect(() => {
    if (!postId) return
    const request = ++requestRef.current
    listPostRows(postId).then(
      (rows) => {
        if (request !== requestRef.current) return
        setRead({ postId, rows })
        setFailedFor(null)
      },
      () => {
        if (request !== requestRef.current) return
        setFailedFor(postId)
      },
    )
  }, [postId, initialPost, initialScheduledPosts, attempt])

  const retryPlanRows = useCallback(() => setAttempt((value) => value + 1), [])
  const mine = postId !== null && read?.postId === postId ? read.rows : null
  return {
    planRows: (postId === null ? [] : mine ?? UNRESOLVED) as readonly ScheduledPost[] | Unresolved,
    planRowsFailed: postId !== null && mine === null && failedFor === postId,
    retryPlanRows,
  }
}
