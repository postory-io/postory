import { toast } from "sonner"
import { useIntl } from "react-intl"
import { composerErrorText } from "@/components/post/composerApiMessage"
import { refuseUnqueueable, toastReconnectRequired } from "@/components/post/composerReconnectToast"
import { formatSlotTime, toastPaceWarnings } from "@/components/post/composerPaceWarnings"
import { deletePost } from "@/services/posts"
import { scheduleDeliveries } from "@/services/scheduled-posts"
import { isLimitError, isXReauthError } from "@/services/api"
import type { ComposerScheduleSubmitStage } from "@/components/post/composerContext"
import { blueskyVideoLimit } from "@/lib/mediaTypes"
import { wholeMb } from "@/lib/mediaLimitLabels"
import { accountLabel } from "@/lib/platformNames"
import { queueOffered } from "@/lib/postingSlots"
import { goesAgain } from "@/components/post/composerScheduleDiff"

/**
 * "Add to queue": each selected account takes its next free posting slot
 * (`when: "next_slot"`, the account's slots API), and the toast says when.
 * Not offered (`queueAllowed` false) while a ticked channel has its slots off.
 */
export function useComposerQueue(ctx: ComposerScheduleSubmitStage) {
  const intl = useIntl()
  const { formatMessage } = intl
  const {
    onOpenChange, connectors, onPostCreated, onScheduledChange, suppressScheduleToast, onApplyContent,
    newPostContent, isThread, sessionId, setDraftPostId, draftPostIdRef,
    contentOverrides, partsOverrides, existingRows, setIsSubmittingSchedule, resetState,
    hasBlueskyVideoBlock, invalidPublishTargetIds, scheduleTargetErrors, contentValid,
    buildSubmitParts, xLinkViolationForIds, writeContentToServer, ensureDeliveryMediaReady,
    variantConnectionIds, applyPendingRepeat, schedules, planResolved,
  } = ctx

  // The ticked channels: one with a delivery already planned keeps it, one the
  // post already went to is queued only when picked again. Nothing goes out until
  // an opened post's plan is read (its accounts are unknown till then).
  const queueIds = [...variantConnectionIds].filter((id) => !existingRows[id] || goesAgain(existingRows[id], schedules[id]))
  // A ticked channel with its posting slots off: no queue at all, only a picked time.
  const queueAllowed = queueOffered(variantConnectionIds, connectors)
  const canQueue = planResolved && queueIds.length > 0 && queueAllowed

  const handleAddToQueue = async () => {
    if (!planResolved) return
    const ids = queueIds
    if (ids.length === 0) {
      toast.error(formatMessage({ id: "composer.queue.choose_account", defaultMessage: "Choose a channel to queue this post for." }))
      return
    }
    if (!ensureDeliveryMediaReady() || !contentValid) return
    if (ids.some((id) => invalidPublishTargetIds.has(id) || scheduleTargetErrors[id])) {
      toast.error(formatMessage({ id: "composer.toast.fix_highlighted_version", defaultMessage: "Fix the highlighted channel version before publishing" }))
      return
    }
    const picked = ids.map((id) => connectors.find((item) => item.id === id)).filter((c) => !!c)
    if (refuseUnqueueable(picked, formatMessage)) return
    if (hasBlueskyVideoBlock && picked.some((connector) => connector.platform === "bluesky")) {
      toast.error(formatMessage(
        { id: "composer.validation.bluesky_video_block", defaultMessage: "Bluesky doesn't accept videos over {mb} MB, so this post can't go to Bluesky. Remove the video or deselect your Bluesky channel." },
        { mb: wholeMb(blueskyVideoLimit() ?? 0) },
      ))
      return
    }
    if (xLinkViolationForIds(ids)) {
      ctx.xLinkPrice.guard(() => void handleAddToQueue())
      return
    }

    setIsSubmittingSchedule(true)
    const hadExistingDraft = !!draftPostIdRef.current
    let createdPostId: string | null = null
    try {
      const post = await writeContentToServer(false)
      if (!sessionId) await onApplyContent?.(
        newPostContent,
        isThread ? (buildSubmitParts() ?? null) : null,
        contentOverrides,
        partsOverrides,
      )
      createdPostId = hadExistingDraft ? null : post.id
      const { scheduledPosts, paceWarnings } = await scheduleDeliveries(
        post.id,
        ids.map((id) => ({ socialConnectionId: id, when: "next_slot" as const })),
        "manual",
        "auto",
      )
      // A queued post has its delivery time now: the repeat picked beside it starts too.
      await applyPendingRepeat(post.id)
      const times = scheduledPosts
        .filter((row) => !!row.scheduledAt)
        .map((row) => {
          const connector = connectors.find((item) => item.id === row.socialConnectionId)
          const time = formatSlotTime(row.scheduledAt, intl)
          return connector?.platform_username ? `${accountLabel(connector)} · ${time}` : time
        })
      const title = formatMessage({ id: "composer.queue.added", defaultMessage: "Added to queue" })
      if (!suppressScheduleToast) toast.success(title, { description: times.join("\n") || undefined })
      toastPaceWarnings(paceWarnings, connectors, intl)
      resetState()
      onOpenChange(false)
      onPostCreated(post.id)
      onScheduledChange?.(post.id, { title })
    } catch (err) {
      if (createdPostId) {
        try {
          await deletePost(createdPostId)
          draftPostIdRef.current = null
          setDraftPostId(null)
        } catch {
          /* still surface the queue error below */
        }
      }
      if (!isLimitError(err) && !isXReauthError(err) && !toastReconnectRequired(err, formatMessage)) {
        toast.error(composerErrorText(err, formatMessage({ id: "composer.queue.failed", defaultMessage: "Couldn't add the post to the queue" }), formatMessage, intl.locale))
      }
    } finally {
      setIsSubmittingSchedule(false)
    }
  }

  return { handleAddToQueue, canQueue, queueIds, queueAllowed }
}
