import { toast } from "sonner"
import { useIntl } from "react-intl"
import { composerErrorText } from "@/components/post/composerApiMessage"
import { updatePostStatus } from "@/services/posts"
import { isLimitError, isXReauthError, notifyXReauth } from "@/services/api"
import { canGhost } from "@/types/post"
import type { ComposerScheduleSubmitStage } from "@/components/post/composerContext"
import { accountTarget, reconnectChannel } from "@/components/connectors/reconnect"
import { blueskyVideoLimit } from "@/lib/mediaTypes"
import { wholeMb } from "@/lib/mediaLimitLabels"

export function useComposerPublish(ctx: ComposerScheduleSubmitStage) {
  const intl = useIntl()
  const { formatMessage } = intl
  const {
    onOpenChange, onPostCreated, onScheduledChange,
    onApplyContent, newPostContent, isThread, sessionId,
    dispatchBatch, dispatchPublish, setIsPublishing, setIsPublishConfirmOpen,
    selectedPublishAccounts, contentOverrides, partsOverrides, existingRows, resetState,
    blockedBlueskyIds, publishTargetsValid, contentValid, buildSubmitParts, xLinkViolation,
    xLinkViolationForIds, writeContentToServer, ensureDeliveryMediaReady, selectedConnector,
  } = ctx

  // Run every relevant delivery guard before opening the confirmation.
  // Returns whether the confirmation opened (a guard may stop it first).
  const handlePublishClick = (): boolean => {
    if (!ensureDeliveryMediaReady()) return false
    if (ctx.xLinkPrice.guard(() => void handlePublishClick())) return false
    if (selectedPublishAccounts.size > 0) {
      if (!publishTargetsValid) {
        if (xLinkViolationForIds([...selectedPublishAccounts])) {
          ctx.xLinkPrice.guard(() => void handlePublishClick())
        } else {
          toast.error(formatMessage({ id: "composer.toast.fix_highlighted_version", defaultMessage: "Fix the highlighted channel version before publishing" }))
        }
        return false
      }
      setIsPublishConfirmOpen(true)
      return true
    }
    if (!contentValid || !selectedConnector) return false
    // Legacy OAuth 1.0a X account: open the reconnect-to-X modal instead.
    if (selectedConnector.requires_reauth) {
      notifyXReauth()
      return false
    }
    if (selectedConnector.token_status && selectedConnector.token_status !== "valid") {
      toast.error(formatMessage({ id: "schedule_row.reconnect_before_publishing", defaultMessage: "Reconnect this channel before publishing." }), {
        action: {
          label: formatMessage({ id: "posts.card.reconnect_now", defaultMessage: "Reconnect now" }),
          onClick: () => reconnectChannel(accountTarget(selectedConnector), "composer"),
        },
      })
      return false
    }
    const permission = ctx.permissionFor(selectedConnector, ctx.effectivePartsFor(selectedConnector.id).length)
    if (permission) {
      toast.error(permission.message, permission.reconnect ? {
        action: {
          label: formatMessage({ id: "posts.card.reconnect_now", defaultMessage: "Reconnect now" }),
          onClick: () => reconnectChannel(accountTarget(selectedConnector), "composer"),
        },
      } : undefined)
      return false
    }
    // Single target here, so there's nothing to fall back to — block outright
    // rather than let it 400 from the connector after the post is written.
    if (blockedBlueskyIds.has(selectedConnector.id)) {
      toast.error(formatMessage(
        { id: "composer.validation.bluesky_video_block", defaultMessage: "Bluesky doesn't accept videos over {mb} MB, so this post can't go to Bluesky. Remove the video or deselect your Bluesky channel." },
        { mb: wholeMb(blueskyVideoLimit() ?? 0) },
      ))
      return false
    }
    if (xLinkViolation()) {
      ctx.xLinkPrice.guard(() => void handlePublishClick())
      return false
    }
    setIsPublishConfirmOpen(true)
    return true
  }

  // Confirmed publish: persist the post, dispatch the global publish task, and
  // close. The task's onSuccess fires after this modal unmounts — it must only
  // archive (best-effort) and ping the parent, never touch modal state.
  const handlePublishNow = async () => {
    if (!ensureDeliveryMediaReady() || ctx.xLinkPrice.guard()) return
    if (selectedPublishAccounts.size > 0) {
      setIsPublishing(true)
      try {
        const saved = await writeContentToServer()
        if (!sessionId) await onApplyContent?.(
          newPostContent,
          isThread ? (buildSubmitParts() ?? null) : null,
          contentOverrides,
          partsOverrides,
        )
        const ids = [...selectedPublishAccounts]
        const accepted = await dispatchBatch(saved.id, ids, () => {
          onScheduledChange?.(saved.id, { title: formatMessage({ id: "post_studio.post.published", defaultMessage: "Post published" }), kind: "published" })
        })
        // Refused or not, the confirm closes: its question is answered, and the
        // refusal's toast (or the limit / X-reauth dialog) must not sit under it.
        setIsPublishConfirmOpen(false)
        if (!accepted) return
        resetState()
        onOpenChange(false)
        onPostCreated(saved.id)
      } catch (err) {
        // A failed publish closes the confirm; the composer stays open with the post.
        setIsPublishConfirmOpen(false)
        if (!isLimitError(err) && !isXReauthError(err)) {
          toast.error(composerErrorText(err, formatMessage({ id: "post_studio.post.publish_failed", defaultMessage: "Couldn't publish post. Try again." }), formatMessage, intl.locale))
        }
      } finally {
        setIsPublishing(false)
      }
      return
    }
    if (!selectedConnector) return
    setIsPublishing(true)
    try {
      const saved = await writeContentToServer()
      if (!sessionId) await onApplyContent?.(
        newPostContent,
        isThread ? (buildSubmitParts() ?? null) : null,
        contentOverrides,
        partsOverrides,
      )
      const postId = saved.id
      const ghost = canGhost(selectedConnector.platform) && saved.isGhost
      const parts =
        saved.isThread && !ghost
          ? [saved.content, ...saved.segments.map((s) => s.content)]
          : undefined
      const accepted = await dispatchPublish(
        postId,
        selectedConnector.id,
        saved.content,
        selectedConnector.platform,
        saved.topicTag ?? undefined,
        saved.communityId ?? undefined,
        saved.shareWithFollowers,
        // After a successful publish the worker archives the post itself —
        // unless a delivery is still queued for another account, in which case
        // it deliberately keeps the post in Scheduled. Archiving from here
        // would cancel those rows (the server cancels live rows on archive),
        // so with live rows only let the parent refetch its feeds.
        async () => {
          const hasLiveRows = Object.values(existingRows).some((row) =>
            ["pending", "publishing", "reminded", "failed"].includes(row.status),
          )
          if (!hasLiveRows) {
            try {
              await updatePostStatus(postId, "archived")
            } catch {
              // Published fine; archiving is best-effort.
            }
          }
          onScheduledChange?.(postId, { title: formatMessage({ id: "post_studio.post.published", defaultMessage: "Post published" }), kind: "published" })
        },
        "manual",
        parts,
        ghost,
      )
      setIsPublishConfirmOpen(false)
      if (!accepted) return
      resetState()
      onOpenChange(false)
      onPostCreated(postId)
    } catch (err) {
      setIsPublishConfirmOpen(false)
      if (!isLimitError(err) && !isXReauthError(err)) {
        toast.error(composerErrorText(err, formatMessage({ id: "post_studio.post.publish_failed", defaultMessage: "Couldn't publish post. Try again." }), formatMessage, intl.locale))
      }
    } finally {
      setIsPublishing(false)
    }
  }

  // Publish now empties the schedule before its confirm opens
  // (useComposerSplitActions): the confirm always publishes, never a mix.
  const handleConfirmDelivery = () => {
    void handlePublishNow()
  }

  return {
    handlePublishClick, handleConfirmDelivery,
  }
}
