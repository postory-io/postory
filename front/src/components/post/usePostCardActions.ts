"use client"

import { useCallback, useState, type RefObject } from "react"
import { toast } from "sonner"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { usePublishTask } from "@/components/PublishTaskProvider"
import { usePublishNowCheck } from "@/components/post/publishNowGuard"
import { containsLink } from "@/lib/xLinks"
import { canGhost } from "@/types/post"
import { updatePost, updatePostStatus, deletePost, getPost } from "@/services/posts"
import { apiErrorText } from "@/lib/apiErrorText"
import { ApiError } from "@/services/api"
import { cancelScheduledPost } from "@/services/scheduled-posts"
import {
  dropPostFailureGroup,
  refreshPostFailureGroups,
} from "@/components/post/PostFailureGroupSource"
import { guardFirstPartFor } from "@/components/post/scheduleRowInsight"
import type { PublishFailureGroup } from "@/services/publish-tasks"
import type { PartInput, Post, PostStatus, PerConnectionSettings } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost } from "@/types/scheduled-post"
import { useCancelSchedule } from "@/components/calendar/cards/useCancelSchedule"
import { useClientReviewConfirm } from "@/components/review/useClientReviewConfirm"
import type { ComposerInitialStep } from "@/components/post/composerContext"

/** The account a PostCard is set to post as (before any delivery overrides it). */
export interface PostCardAccount {
  id: string | null
  username: string | null
  avatarUrl: string | null
  platform: string | null
}

/** PostCard's selected account: four pieces of state, switched together. */
export function usePostCardAccount(post: Post) {
  const [activeConnectionId, setActiveConnectionId] = useState(post.socialConnectionId)
  const [activeUsername, setActiveUsername] = useState(post.socialConnectionUsername)
  const [activeAvatarUrl, setActiveAvatarUrl] = useState(post.socialConnectionAvatarUrl)
  const [activePlatform, setActivePlatform] = useState(post.socialConnectionPlatform)
  const account: PostCardAccount = {
    id: activeConnectionId,
    username: activeUsername,
    avatarUrl: activeAvatarUrl,
    platform: activePlatform,
  }
  const setAccount = (next: PostCardAccount) => {
    setActiveConnectionId(next.id)
    setActiveUsername(next.username)
    setActiveAvatarUrl(next.avatarUrl)
    setActivePlatform(next.platform)
  }
  return { account, setAccount }
}

export interface PostCardActionsOptions {
  post: Post
  currentStatus: PostStatus
  onPostChange: () => void
  connectors: ConnectorResponse[]
  scheduledPosts?: ScheduledPost[]
  displayPlatform: string | null
  editedContent: string
  showThreadBody: boolean
  hasDeliveryContext: boolean
  singleDeliveryConnectionId: string | null
  account: PostCardAccount
  setAccount: (next: PostCardAccount) => void
  settingsMap: Record<string, PerConnectionSettings>
  seedConnection: (connectionId: string) => void
  mergeSettingsFromServer: (next: Post) => void
  setIsSaving: (saving: boolean) => void
  xLinkNeedsAcknowledgement?: () => boolean
  setXLinkBlockOpen: (open: boolean) => void
  saveThread: () => Promise<boolean>
  flushBody: (persistNew?: boolean) => Promise<boolean>
  pendingPartsRef: RefObject<PartInput[] | null>
  /** The "Post to" confirm's target, when the caller prices it (PostCard's X link fee). */
  confirmConnectorState?: readonly [ConnectorResponse | null, (next: ConnectorResponse | null) => void]
}

/**
 * PostCard's post-level actions: status moves, Cancel schedule, delete, publish to
 * an account, account switch, task link — and the dialogs that confirm them.
 * Runs no effects.
 */
export function usePostCardActions({
  post,
  currentStatus,
  onPostChange,
  connectors,
  scheduledPosts,
  displayPlatform,
  editedContent,
  showThreadBody,
  hasDeliveryContext,
  singleDeliveryConnectionId,
  account,
  setAccount,
  settingsMap,
  seedConnection,
  mergeSettingsFromServer,
  setIsSaving,
  setXLinkBlockOpen,
  xLinkNeedsAcknowledgement,
  saveThread,
  flushBody,
  pendingPartsRef,
  confirmConnectorState,
}: PostCardActionsOptions) {
  const intl = useIntl()
  const { formatMessage } = intl
  const checkPublishNow = usePublishNowCheck()
  const { dispatchPublish, dispatchBatch } = usePublishTask()
  const retryFailureGroup = useCallback(async (group: PublishFailureGroup) => {
    const resumable = group.tasks.filter(
      (task) => Boolean(task.connection_id) && Boolean(task.publish_task_id),
    )
    if (resumable.length === 0) return
    const accepted = await dispatchBatch(
      group.post_id,
      resumable.map((task) => task.connection_id!),
      undefined,
      resumable.map((task) => task.publish_task_id!),
    )
    if (!accepted) return
    // Clear the strip now; the batch's own toast owns the outcome from here.
    dropPostFailureGroup(group.post_id)
    void refreshPostFailureGroups(true)
  }, [dispatchBatch])
  const scheduleRows = scheduledPosts ?? []

  const [showDeleteWarning, setShowDeleteWarning] = useState(false)
  const [isCustomizeDrawerOpen, setIsCustomizeDrawerOpen] = useState(false)
  const [customizePrompt, setCustomizePrompt] = useState("")
  const [isScheduleOpen, setScheduleOpen] = useState(false)
  // "Publish to N accounts…" opens Edit & Schedule with the draft's accounts under Publish now.
  const [schedulePublishNow, setSchedulePublishNow] = useState(false)
  // A quick button's composer opens on its step: Add media, Add post / comment.
  const [composerStep, setComposerStep] = useState<ComposerInitialStep | undefined>(undefined)
  const setIsScheduleOpen = useCallback((open: boolean, publishNow = false) => {
    setSchedulePublishNow(open && publishNow)
    setComposerStep(undefined)
    setScheduleOpen(open)
  }, [])
  const openComposerAt = useCallback((step: ComposerInitialStep) => {
    setSchedulePublishNow(false)
    setComposerStep(step)
    setScheduleOpen(true)
  }, [])
  const ownConfirmConnector = useState<ConnectorResponse | null>(null)
  const [confirmConnector, setConfirmConnector] = confirmConnectorState ?? ownConfirmConnector
  const [showArchiveWarning, setShowArchiveWarning] = useState(false)
  const [showPostWarning, setShowPostWarning] = useState(false)
  const [isWarningLoading, setIsWarningLoading] = useState(false)
  const [pendingConnector, setPendingConnector] = useState<ConnectorResponse | null>(null)

  const activeSchedules = scheduledPosts?.filter(
    (sp) =>
      sp.status === "pending" ||
      sp.status === "publishing" ||
      sp.status === "reminded"
  ) ?? []

  const cancelAllSchedules = async () => {
    const results = await Promise.all(
      activeSchedules.map((sp) => cancelScheduledPost(sp.id))
    )
    return results.every((result) => result.outcome === "cancelled")
  }

  // Archiving takes the post out of the queue: the server cancels every row
  // that could still fire or still needs attention (pending / reminded /
  // failed), so a failed delivery archives silently — nothing was going to
  // happen anyway. Only rows that WILL fire get a confirmation first.
  const handleStatusChange = async (newStatus: PostStatus) => {
    if (activeSchedules.length > 0) {
      if (newStatus === "archived") {
        setShowArchiveWarning(true)
        return
      }
    }
    try {
      await updatePostStatus(post.id, newStatus)
      analytics.capture("post_status_changed", {
        from_status: currentStatus,
        to_status: newStatus,
        platform: displayPlatform,
      })
      onPostChange()
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        toast.error(formatMessage({ id: "posts.card.archive_failed", defaultMessage: "Couldn’t archive" }), { description: apiErrorText(err, intl) })
        onPostChange()
        return
      }
      console.error("Failed to update post status:", err)
    }
  }

  const handleArchiveAndCancel = async () => {
    setIsWarningLoading(true)
    try {
      // A row mid-publish can only be asked to stop; the server refuses to
      // archive while one is in flight, so request the stop and leave the
      // post where it is until publishing resolves.
      if (activeSchedules.some((row) => row.status === "publishing")) {
        const fullyCancelled = await cancelAllSchedules()
        if (!fullyCancelled) {
          toast.warning(formatMessage({ id: "posts.card.cancel_requested", defaultMessage: "Cancellation requested" }), {
            description: formatMessage({
              id: "posts.card.cancel_requested_not_archived",
              defaultMessage: "At least one delivery is already publishing and may still go live. The post was not archived.",
            }),
          })
          onPostChange()
          return
        }
      }
      await updatePostStatus(post.id, "archived")
      onPostChange()
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        toast.error(formatMessage({ id: "posts.card.archive_failed", defaultMessage: "Couldn’t archive" }), { description: apiErrorText(err, intl) })
        onPostChange()
        return
      }
      console.error("Failed to archive post:", err)
    } finally {
      setIsWarningLoading(false)
      setShowArchiveWarning(false)
    }
  }

  // "Cancel schedule" is post-wide (the calendar card's act, one name): every
  // pending delivery stops and the post goes back to Drafts at the same time.
  // useCancelSchedule reads the rows, says what stops and where the post lands,
  // and sends the ids it showed. A post with nothing still going out (only
  // cancelled or skipped rows) is "Move to Drafts" and goes without asking.
  const cancelsSchedule = scheduleRows.some((row) => row.status === "pending" || row.status === "reminded")
  const cancelSchedule = useCancelSchedule({
    postId: post.id,
    onDone: (next) => {
      analytics.capture("post_status_changed", {
        from_status: currentStatus,
        to_status: next.status,
        platform: displayPlatform,
      })
      onPostChange()
    },
    onStale: onPostChange,
  })
  const handleCancelScheduleClick = () => {
    void cancelSchedule.start()
  }

  const handlePostNowKeepSchedules = () => {
    setShowPostWarning(false)
    if (pendingConnector) {
      setConfirmConnector(pendingConnector)
      setPendingConnector(null)
    }
  }

  const handlePostAndCancelSchedules = async () => {
    setIsWarningLoading(true)
    try {
      const fullyCancelled = await cancelAllSchedules()
      if (!fullyCancelled) {
        toast.warning(formatMessage({ id: "posts.card.cancel_requested", defaultMessage: "Cancellation requested" }), {
          description: formatMessage({
            id: "posts.card.cancel_requested_not_posted",
            defaultMessage: "At least one delivery is already publishing and may still go live. A second publish was not started.",
          }),
        })
        setShowPostWarning(false)
        setPendingConnector(null)
        onPostChange()
        return
      }
      setShowPostWarning(false)
      if (pendingConnector) {
        setConfirmConnector(pendingConnector)
        setPendingConnector(null)
      }
    } catch (err) {
      console.error("Failed to cancel schedules:", err)
    } finally {
      setIsWarningLoading(false)
    }
  }

  // A post sent to a client for approval asks once before it publishes, as the
  // composer does: the request is read fresh, the card's copy
  // of the post may predate it.
  const reviewConfirm = useClientReviewConfirm(post.id, post.clientReview)
  const handleConfirmConnector = (connector: ConnectorResponse) => {
    // An account that needs a reconnect says so instead of a confirm.
    if (!checkPublishNow(connector)) return
    void reviewConfirm.guard(() => {
      if (activeSchedules.length > 0) {
        setPendingConnector(connector)
        setShowPostWarning(true)
      } else {
        setConfirmConnector(connector)
      }
    })()
  }

  const handleDelete = async () => {
    setIsWarningLoading(true)
    try {
      // A card with no delivery on it is the Archive's: however stale this list
      // is, the server refuses a post no longer archived (409 post_not_archived),
      // one Published shows and one whose delete would drop a delivery record
      // (409 post_delivered); its reason is in the toast.
      await deletePost(post.id, { undeliveredOnly: !post.publishedAt })
      onPostChange()
    } catch (err) {
      toast.error(formatMessage({ id: "posts.card.delete_failed", defaultMessage: "Couldn’t delete" }), {
        description: err instanceof ApiError ? apiErrorText(err, intl) : undefined,
      })
      onPostChange()
      console.error("Failed to delete post:", err)
    } finally {
      setIsWarningLoading(false)
      setShowDeleteWarning(false)
    }
  }

  // `event`: the confirm's Post click — a link fee to acknowledge keeps that confirm open under its dialog.
  const handlePostToAccount = async (connector: ConnectorResponse, event?: { preventDefault: () => void }) => {
    if (!checkPublishNow(connector)) return
    // X: block a link in part 1 before publishing — of the version that will
    // really go out to THIS account (its parts/text override), not the Original
    // and not whatever the card happens to be showing for another account.
    if (connector.platform === "x" && !post.replyTo) {
      const firstPart = guardFirstPartFor({
        post,
        targetConnectionId: connector.id,
        cardEditsConnectionId: singleDeliveryConnectionId,
        onScreenFirstPart: post.isThread
          ? (pendingPartsRef.current?.[0]?.content ?? editedContent)
          : editedContent,
      })
      if (containsLink(firstPart) && xLinkNeedsAcknowledgement?.()) {
        event?.preventDefault()
        setXLinkBlockOpen(true)
        return
      }
    }
    // Resolve per-account settings for the TARGET connector (not the
    // currently-active one on screen), so publishing always uses that
    // account's own topic/community/share flag.
    // Persist any unsaved thread edits before publishing reads the DB post.
    if (!(await flushBody(!showThreadBody))) return
    if (!(await saveThread())) return
    let currentPost: Post
    try {
      currentPost = await getPost(post.id)
    } catch (err) {
      setConfirmConnector(null)
      // Deleted elsewhere (another tab, the chat): nothing to send, and the
      // card is stale — say so and let the list drop it.
      if (err instanceof ApiError && err.status === 404) {
        toast.error(formatMessage({ id: "posts.card.post_deleted", defaultMessage: "This post was deleted" }))
        onPostChange()
        return
      }
      toast.error(formatMessage({ id: "post_studio.post.load_latest_failed", defaultMessage: "Couldn't load the latest post. Try again." }))
      return
    }
    const targetSettings = settingsMap[connector.id] ?? {}
    const targetTopicTag = targetSettings.topicTag ?? null
    const targetCommunityId = targetSettings.communityId ?? null
    const targetShareWithFollowers = targetSettings.shareWithFollowers ?? true
    // Ghost is Threads-only and single-part: only honor it on a Threads target,
    // and never send thread parts for a ghost publish.
    const targetIsGhost = canGhost(connector.platform) && (targetSettings.isGhost ?? false)
    const savedVersion = currentPost.perConnectionSettings?.[connector.id]
    const savedParts = savedVersion?.partsOverride
      ?? (currentPost.isThread ? [currentPost.content, ...currentPost.segments.map((segment) => segment.content)] : null)
    const savedText = savedParts?.[0] ?? savedVersion?.contentOverride ?? currentPost.content
    await dispatchPublish(
      post.id,
      connector.id,
      savedText,
      connector.platform,
      targetTopicTag ?? undefined,
      targetCommunityId ?? undefined,
      targetShareWithFollowers,
      // After a successful publish the worker archives the post itself —
      // unless deliveries are still queued, in which case it deliberately
      // keeps the post in Scheduled. Archiving from here would cancel those
      // rows (the server cancels live rows on archive), so only refresh.
      async () => {
        if (activeSchedules.length > 0) {
          onPostChange()
          return
        }
        try {
          await updatePostStatus(post.id, "archived")
          onPostChange()
        } catch {
          // Post already published successfully, archive is best-effort
        }
      },
      "posts",
      savedParts && !targetIsGhost ? savedParts : undefined,
      targetIsGhost,
    )
    setConfirmConnector(null)
  }

  // Optimistic account switch; `apply` is the account the post moves to.
  const switchAccount = async (apply: PostCardAccount, logLabel: string, beforeSave?: () => void) => {
    const previous = account
    setAccount(apply)
    beforeSave?.()
    setIsSaving(true)
    try {
      const updated = await updatePost(post.id, { socialConnectionId: apply.id })
      mergeSettingsFromServer(updated)
    } catch (err) {
      console.error(logLabel, err)
      setAccount(previous)
    } finally {
      setIsSaving(false)
    }
  }

  const handleAccountChange = async (connectorId: string) => {
    if (hasDeliveryContext) {
      toast.info(formatMessage({
        id: "posts.card.change_delivery_hint",
        defaultMessage: "Change delivery channels from Edit & Schedule.",
      }))
      return
    }
    if (connectorId === account.id) return
    const connector = connectors.find((c) => c.id === connectorId)
    if (!connector) return
    // Switching an existing post to X can sneak a link past the save-time guard —
    // warn (and offer the thread fix) the moment X becomes the target.
    if (connector.platform === "x" && !post.replyTo) {
      const firstPart = showThreadBody
        ? (pendingPartsRef.current?.[0]?.content ?? post.content)
        : editedContent
      if (containsLink(firstPart)) setXLinkBlockOpen(true)
    }
    await switchAccount(
      {
        id: connector.id,
        username: connector.platform_username,
        avatarUrl: connector.platform_avatar_url,
        platform: connector.platform,
      },
      "Failed to change account:",
      // Seed a blank entry for the new connection if we've never seen it —
      // per-account settings should NOT carry over from the previous account.
      () => seedConnection(connector.id),
    )
  }

  // "No account": detach the post from its selected account. The header avatar
  // falls back to the user's own profile and the publish control reverts to the
  // account-picker menu.
  const handleAccountClear = async () => {
    if (!account.id) return
    await switchAccount(
      { id: null, username: null, avatarUrl: null, platform: null },
      "Failed to clear account:",
    )
  }

  const handleCustomize = () => {
    setCustomizePrompt("")
    setIsCustomizeDrawerOpen(true)
  }
  // Recreate on a list card: the post's "Customize in chat" with the ask written, ready to send.
  const handleRecreate = () => {
    setCustomizePrompt(formatMessage({
      id: "posts.card.recreate_prompt",
      defaultMessage: "Recreate this post: a fresh version of the same idea.",
    }))
    setIsCustomizeDrawerOpen(true)
  }

  return {
    retryFailureGroup,
    activeSchedules,
    cancelsSchedule,
    cancelSchedule,
    showDeleteWarning,
    setShowDeleteWarning,
    isCustomizeDrawerOpen,
    setIsCustomizeDrawerOpen,
    isScheduleOpen,
    setIsScheduleOpen,
    schedulePublishNow,
    composerStep,
    openComposerAt,
    confirmConnector,
    setConfirmConnector,
    showArchiveWarning,
    setShowArchiveWarning,
    showPostWarning,
    setShowPostWarning,
    isWarningLoading,
    setPendingConnector,
    handleStatusChange,
    handleArchiveAndCancel,
    handleCancelScheduleClick,
    handlePostNowKeepSchedules,
    handlePostAndCancelSchedules,
    handleConfirmConnector,
    reviewConfirmDialog: reviewConfirm.dialog,
    handleDelete,
    handlePostToAccount,
    handleAccountChange,
    handleAccountClear,
    handleCustomize,
    handleRecreate,
    customizePrompt,
    /** A post sent to a client for approval asks once first (`useClientReviewConfirm`). */
    guardReview: reviewConfirm.guard,
    onPostChange,
  }
}

export type PostCardActions = ReturnType<typeof usePostCardActions>
