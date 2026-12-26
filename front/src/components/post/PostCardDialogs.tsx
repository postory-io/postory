"use client"

import { useState } from "react"
import { FormattedMessage } from "react-intl"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { useHeldComposerRefresh } from "@/components/post/useHeldComposerRefresh"
import { CustomizeDrawer } from "@/components/post/CustomizeDrawer"
import type { useXLinkPriceAcknowledgement } from "@/components/post/useXLinkPriceAcknowledgement"
import { XLinkBlockedDialog } from "@/components/post/XLinkBlockedDialog"
import { PostToAccountDialog } from "@/components/post/PostToAccount"
import {
  ArchiveScheduleWarning,
  PostNowScheduleWarning,
} from "@/components/post/ScheduleWarningDialogs"
import { ReplacesScheduleNote } from "@/components/post/ReplacesScheduleNote"
import { DeletePostWarning } from "@/components/post/PostDestructiveWarnings"
import { deleteDropsRowCount } from "@/components/post/deleteDropsRowCount"
import { CancelScheduleDialog } from "@/components/calendar/cards/useCancelSchedule"
import type { PostCardActions } from "@/components/post/usePostCardActions"
import type { Post } from "@/types/post"
import { partCountFor } from "@/components/post/scheduleRowInsight"
import { isBranded } from "@/components/post/tiktokAccount"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost } from "@/types/scheduled-post"

/** Every dialog, drawer and modal PostCard can open, in its original order. */
export function PostCardDialogs({
  post,
  connectors,
  scheduledPosts,
  effectiveConnectionId,
  onPostChange,
  actions,
  xLinkBlockOpen,
  xLinkPrice,
  rootTextFor,
  setXLinkBlockOpen,
  onMoveLinkToReply,
  assistantCaller,
}: {
  post: Post
  connectors: ConnectorResponse[]
  scheduledPosts?: ScheduledPost[]
  effectiveConnectionId: string | null
  onPostChange: () => void
  actions: PostCardActions
  rootTextFor?: (id: string) => string
  xLinkPrice?: ReturnType<typeof useXLinkPriceAcknowledgement>
  xLinkBlockOpen: boolean
  setXLinkBlockOpen: (open: boolean) => void
  onMoveLinkToReply?: () => void
  assistantCaller: "drafts_modal" | "calendar"
}) {
  const { activeSchedules, confirmConnector } = actions
  // The composer is drawn inside this card: hold the list refresh while it is
  // open, so a change that drops the card never unmounts it.
  const composerRefresh = useHeldComposerRefresh(
    actions.isScheduleOpen, actions.setIsScheduleOpen, onPostChange,
  )
  // The open composer keeps the post it opened with until it closes: a list
  // repaint under it (a client review change, a publish batch or a delivery
  // settling reloading the list) hands a new object, and the composer's hydrate
  // would re-fill the editor from the saved post — unsaved text, versions and
  // the save's editVersion lost. The card itself still repaints;
  // the rows stay live, the composer's plan merges each refresh of them.
  const [openedPost, setOpenedPost] = useState<Post | null>(null)
  if (actions.isScheduleOpen && !openedPost) setOpenedPost(post)
  if (!actions.isScheduleOpen && openedPost) setOpenedPost(null)
  const composerPost = actions.isScheduleOpen ? openedPost ?? post : post
  return (
    <>
      {actions.reviewConfirmDialog}
      <PostToAccountDialog
        connector={confirmConnector}
        rootText={confirmConnector ? rootTextFor?.(confirmConnector.id) ?? post.content : undefined}
        partCount={confirmConnector ? partCountFor(post, confirmConnector.id, confirmConnector.platform) : 1}
        isReply={!!post.replyTo}
        branded={isBranded(post.perConnectionSettings?.[confirmConnector?.id ?? ""]?.networkSettings ?? {})}
        onClose={() => actions.setConfirmConnector(null)}
        onAction={(event) => confirmConnector && actions.handlePostToAccount(confirmConnector, event)}
        description={
          <>
            <FormattedMessage
              id="posts.card.post_now_confirm_body"
              defaultMessage="Publishes now. You'll find it under Published."
            />
            {activeSchedules.some((row) => row.socialConnectionId === confirmConnector?.id) && (
              <>{" "}<ReplacesScheduleNote /></>
            )}
          </>
        }
      />

      {actions.isScheduleOpen && (
        <CreatePostModal
          assistantCaller={assistantCaller}
          open={actions.isScheduleOpen}
          onOpenChange={composerRefresh.onOpenChange}
          connectors={connectors}
          filterConnectionId={effectiveConnectionId}
          onPostCreated={composerRefresh.hold}
          initialPost={composerPost}
          initialScheduleMode={true}
          initialPublishNow={actions.schedulePublishNow}
          initialStep={actions.composerStep}
          initialScheduledPosts={scheduledPosts}
          onScheduledChange={composerRefresh.hold}
        />
      )}

      <ArchiveScheduleWarning
        open={actions.showArchiveWarning}
        onOpenChange={actions.setShowArchiveWarning}
        scheduledCount={activeSchedules.length}
        publishingCount={activeSchedules.filter((row) => row.status === "publishing").length}
        onArchiveAndCancel={actions.handleArchiveAndCancel}
        isLoading={actions.isWarningLoading}
      />

      <CancelScheduleDialog cancel={actions.cancelSchedule} />

      <DeletePostWarning
        open={actions.showDeleteWarning}
        onOpenChange={actions.setShowDeleteWarning}
        attachedRowCount={deleteDropsRowCount(post, scheduledPosts)}
        onConfirm={actions.handleDelete}
        isLoading={actions.isWarningLoading}
      />

      <PostNowScheduleWarning
        open={actions.showPostWarning}
        onOpenChange={(open) => {
          actions.setShowPostWarning(open)
          if (!open) actions.setPendingConnector(null)
        }}
        scheduledCount={actions.otherSchedules.length}
        publishingCount={actions.otherSchedules.filter((row) => row.status === "publishing").length}
        onPostNow={actions.handlePostNowKeepSchedules}
        onPostAndCancel={actions.handlePostAndCancelSchedules}
        isLoading={actions.isWarningLoading}
      />

      <CustomizeDrawer
        open={actions.isCustomizeDrawerOpen}
        onOpenChange={actions.setIsCustomizeDrawerOpen}
        postId={post.id}
        postContent={post.content}
        postParts={post.isThread ? [post.content, ...post.segments.map((s) => s.content)] : undefined}
        isThread={post.isThread}
        socialConnectionId={post.socialConnectionId}
        connectors={connectors}
        initialMessage={actions.customizePrompt}
      />

      <XLinkBlockedDialog
        open={xLinkBlockOpen}
        pricing={xLinkPrice}
        onKeepLink={xLinkPrice?.acknowledge}
        onOpenChange={(open) => {
          setXLinkBlockOpen(open)
          // Closed unacknowledged (Keep editing, Make it a thread): the Post to confirm under it closes too.
          if (!open && xLinkPrice?.needsAcknowledgement()) actions.setConfirmConnector(null)
        }}
        onMoveLinkToReply={onMoveLinkToReply}
      />
    </>
  )
}
