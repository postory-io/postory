"use client"

import { useState } from "react"
import { CreatePostModal } from "@/components/post/CreatePostModal"
import { useHeldComposerRefresh } from "@/components/post/useHeldComposerRefresh"
import { ScheduleRowChip } from "@/components/post/ScheduleRowChip"
import type { ScheduledPost } from "@/types/scheduled-post"
import type { Post } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { AssistantEditRequest } from "@/services/assistant"

interface ScheduleIndicatorProps {
  scheduledPosts: ScheduledPost[]
  onUpdated: () => void
  post?: Post
  connectors?: ConnectorResponse[]
  /**
   * The card is a record, not a queue (archived). Rows still say what happened,
   * but nothing may re-arm them: the scheduler claims a re-armed row regardless
   * of the post's status, so a "Retry" here would deliver an archived post.
   */
  isHistory?: boolean
  /** Leave out the published rows (the Published card lists them itself);
   *  the composer still opens with every row. */
  hidePublished?: boolean
  /** Who opens the composer, for the assistant's edit log: the card's own caller. */
  assistantCaller?: AssistantEditRequest["caller"]
  /** The card's primary is Retry: no second Retry on its rows. */
  hideRetry?: boolean
}

export function ScheduleIndicator({
  scheduledPosts,
  onUpdated,
  post,
  connectors,
  isHistory = false,
  hidePublished = false,
  assistantCaller = "calendar",
  hideRetry = false,
}: ScheduleIndicatorProps) {
  // Single modal opens with the full set of rows for this post; chip clicks
  // all open the same unified modal, focused on the clicked account's copy.
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [focusedConnectionId, setFocusedConnectionId] = useState<string | null>(null)
  // The composer is drawn inside the card: hold the list refresh while it is
  // open, so a change that drops the card never unmounts it.
  // The chips' own actions still refresh at once.
  const composerRefresh = useHeldComposerRefresh(isModalOpen, setIsModalOpen, onUpdated)
  // The open composer keeps the post it opened with until it closes, as
  // PostCardDialogs does: a list repaint hands a new post
  // object, and the composer's hydrate would re-fill the editor from it —
  // unsaved edits lost. The rows stay live.
  const [openedPost, setOpenedPost] = useState<Post | null>(null)
  if (isModalOpen && !openedPost && post) setOpenedPost(post)
  if (!isModalOpen && openedPost) setOpenedPost(null)
  const composerPost = isModalOpen ? openedPost ?? post : post

  const sorted = [...scheduledPosts]
    .filter((sp) => !hidePublished || sp.status !== "published")
    .sort((a, b) => new Date(a.scheduledAt).getTime() - new Date(b.scheduledAt).getTime())
  if (sorted.length === 0) return null

  return (
    <>
      <div className="rounded-b-xl border border-t-0 border-border bg-muted/30 px-3 py-2.5 -mt-[1px]">
        <div className="flex flex-wrap gap-x-3 gap-y-2">
          {sorted.map((sp) => (
            <ScheduleRowChip
              key={sp.id}
              row={sp}
              post={post}
              isHistory={isHistory}
              connector={connectors?.find((c) => c.id === sp.socialConnectionId)}
              onOpen={() => {
                setFocusedConnectionId(sp.socialConnectionId)
                setIsModalOpen(true)
              }}
              onUpdated={onUpdated}
              hideRetry={hideRetry}
            />
          ))}
        </div>
      </div>

      {composerPost && connectors && isModalOpen && (
        <CreatePostModal
          assistantCaller={assistantCaller}
          open={isModalOpen}
          onOpenChange={composerRefresh.onOpenChange}
          connectors={connectors}
          filterConnectionId={composerPost.socialConnectionId}
          onPostCreated={composerRefresh.hold}
          initialPost={composerPost}
          initialActiveConnectionId={focusedConnectionId ?? undefined}
          initialScheduleMode={true}
          initialScheduledPosts={scheduledPosts}
          onScheduledChange={composerRefresh.hold}
        />
      )}
    </>
  )
}
