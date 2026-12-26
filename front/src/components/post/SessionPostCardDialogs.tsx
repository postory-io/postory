"use client"

import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { PostToAccountDialog } from "@/components/post/PostToAccount"
import { isBranded } from "@/components/post/tiktokAccount"
import { getPost } from "@/services/posts"
import { studioMutationError } from "@/lib/studioMutationError"
import type { SessionPost, SessionPostPublishSnapshot } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"
import type { useSessionPostSchedule } from "@/components/post/useSessionPostSchedule"

interface SessionPostCardDialogsProps {
  post: SessionPost
  confirmConnector: ConnectorResponse | null
  setConfirmConnector: (connector: ConnectorResponse | null) => void
  reviewConnectionId: string | null
  clearReviewConnectionId: () => void
  postConnectionId: string | null | undefined
  singleDeliveryConnectionId: string | null
  overLimitForConnector: (connector: ConnectorResponse, justSavedParts?: string[]) => number
  pendingParts: () => string[] | undefined
  saveThread: () => Promise<boolean>
  savePost: () => Promise<boolean>
  /** With several accounts: those with their own version, one not read back yet too. */
  ownVersionIds?: string[]
  /** The account tab shown on the card: the editor opens on that account's own version too. */
  shownAccountId?: string
  openSchedule: (reviewId?: string | null) => Promise<void>
  currentContent: () => string
  onPostToSocial?: (connectionId: string, expected: SessionPostPublishSnapshot) => Promise<void>
  schedule: ReturnType<typeof useSessionPostSchedule>
  connectors: ConnectorResponse[]
  sessionId?: string
}

export function SessionPostCardDialogs({
  post, confirmConnector, setConfirmConnector, reviewConnectionId, clearReviewConnectionId,
  postConnectionId, singleDeliveryConnectionId, overLimitForConnector, pendingParts,
  saveThread, savePost, ownVersionIds, shownAccountId, openSchedule, currentContent, onPostToSocial, schedule,
  connectors, sessionId,
}: SessionPostCardDialogsProps) {
  const { formatMessage } = useIntl()
  const pendingRef = useRef(false)
  const [isPosting, setIsPosting] = useState(false)
  const postIsThread = post.isThread || (post.parts != null && post.parts.length > 1)
  // Session-only cards cannot be replies; persisted cards use their actual
  // Post fact while the quote still prices the card's current unsaved text.
  const backingId = confirmConnector?.platform === "x"
    ? post.savedDraftId ?? post.placement?.postId ?? post.dbPostId : null
  const connectorId = confirmConnector?.id ?? null
  const [replyRead, setReplyRead] = useState({ connectorId, revision: 0 })
  if (replyRead.connectorId !== connectorId) {
    setReplyRead({ connectorId, revision: replyRead.revision + 1 })
  }
  const [replyFact, setReplyFact] = useState<{ id: string; revision: number; isReply: boolean; failed: boolean } | null>(null)
  useEffect(() => {
    if (!connectorId || !backingId) return
    let live = true
    getPost(backingId).then((saved) => {
      if (live) setReplyFact({ id: backingId, revision: replyRead.revision, isReply: !!saved.replyTo, failed: false })
    }).catch(() => {
      if (live) setReplyFact({ id: backingId, revision: replyRead.revision, isReply: false, failed: true })
    })
    return () => { live = false }
  }, [connectorId, backingId, replyRead.revision])
  const currentFact = replyFact && replyFact.id === backingId && replyFact.revision === replyRead.revision ? replyFact : null

  return (
    <>
      <PostToAccountDialog
        connector={confirmConnector}
        isReply={!!currentFact?.isReply}
        branded={isBranded(post.perConnectionSettings?.[confirmConnector?.id ?? ""]?.networkSettings ?? {})}
        priceReady={!backingId || !!currentFact && !currentFact.failed}
        priceReadFailed={!!backingId && !!currentFact?.failed}
        onRetryPrice={() => setReplyRead((read) => ({ ...read, revision: read.revision + 1 }))}
        rootText={confirmConnector
          ? post.perConnectionSettings?.[confirmConnector.id]?.partsOverride?.[0]
            ?? post.perConnectionSettings?.[confirmConnector.id]?.contentOverride
            ?? pendingParts()?.[0] ?? currentContent()
          : undefined}
        partCount={confirmConnector
          ? post.perConnectionSettings?.[confirmConnector.id]?.partsOverride?.length
            ?? (typeof post.perConnectionSettings?.[confirmConnector.id]?.contentOverride === "string"
              ? 1 : pendingParts()?.length ?? (postIsThread ? post.parts?.length : 1))
          : 1}
        onClose={() => { if (!pendingRef.current) setConfirmConnector(null) }}
        isLoading={isPosting}
        onAction={async (e) => {
          e.preventDefault()
          if (!confirmConnector || pendingRef.current) return
          pendingRef.current = true
          setIsPosting(true)
          try {
            const parts = pendingParts()
            const wasOverLimit = overLimitForConnector(confirmConnector) > 0
            if (!(await saveThread())) return
            if (!(await savePost())) return
            const targetVersion = post.perConnectionSettings?.[confirmConnector.id]
            const hasHiddenVersion = targetVersion?.partsOverride != null || (
              singleDeliveryConnectionId !== confirmConnector.id
                && (targetVersion?.contentOverride != null || !!ownVersionIds?.includes(confirmConnector.id))
            )
            if (hasHiddenVersion || wasOverLimit || overLimitForConnector(confirmConnector, parts) > 0) {
              void openSchedule(confirmConnector.id)
            } else {
              try {
                const confirmedParts = parts ?? (postIsThread ? post.parts : null)
                await onPostToSocial?.(confirmConnector.id, {
                  text: confirmedParts?.[0] ?? currentContent(),
                  parts: confirmedParts,
                })
              } catch (error) {
                toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.publish_failed", defaultMessage: "Couldn't publish post. Try again." }), formatMessage))
                return
              }
            }
            setConfirmConnector(null)
          } finally {
            pendingRef.current = false
            setIsPosting(false)
          }
        }}
      />

      {schedule.isScheduleOpen && schedule.schedulePost && (
        <CreatePostModal
          open={schedule.isScheduleOpen}
          onOpenChange={(open) => {
            schedule.setIsScheduleOpen(open)
            if (!open) clearReviewConnectionId()
          }}
          connectors={connectors}
          filterConnectionId={reviewConnectionId ?? postConnectionId ?? null}
          initialActiveConnectionId={reviewConnectionId ?? undefined}
          initialCopyConnectionId={reviewConnectionId ?? shownAccountId}
          onPostCreated={() => {}}
          initialPost={schedule.schedulePost}
          sessionId={sessionId}
          chatPostId={post.id}
          savedDraftId={post.savedDraftId}
          assistantCaller="studio_modal"
          initialScheduleMode={true}
          initialScheduleAll={schedule.scheduleAll}
          initialPublishNow={schedule.publishNow}
          initialScheduledAt={schedule.scheduleAt}
          initialScheduledPosts={schedule.scheduledRows}
          suppressScheduleToast
          onApplyContent={schedule.applyContent}
          onScheduledChange={schedule.handleScheduledChange}
        />
      )}
    </>
  )
}
