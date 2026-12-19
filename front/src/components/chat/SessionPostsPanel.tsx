"use client"

import type { ReactNode } from "react"
import { useIntl } from "react-intl"
import { SessionPostCard } from "@/components/post/SessionPostCard"
import type { SessionPostUpdateOptions } from "@/components/post/useSessionPostSchedule"
import type { SessionPost, SessionDetail, SessionPostPlacingActions, SessionPostPublishSnapshot } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"
import type { AIModelItem, DropdownOption } from "@/types/reference"

export interface SessionPostsPanelProps {
  posts: SessionPost[]
  /** The ticked posts (`boardSelection`: none on a board of fewer than two). */
  selectedPostIds: readonly string[]
  isProcessing?: boolean
  /** A card's checkbox; none: no checkbox (a read-only chat). */
  onToggleSelect?: (postId: string) => void
  /** None: no Delete on the cards (a read-only chat). */
  onRemovePost?: (postId: string) => void
  onRemoveOtherPosts?: () => void
  onActionsClick?: (postId: string) => void
  onAddToPost?: (postId: string) => void | Promise<void>
  onRegenerate?: (postId: string) => void
  onRegenerateWithModel?: (postId: string, model: DropdownOption) => void
  models?: AIModelItem[]
  onPostToSocial?: (postId: string, connectionId: string, expected: SessionPostPublishSnapshot) => Promise<void>
  onPostUpdate?: (session: SessionDetail, options?: SessionPostUpdateOptions) => void
  onQuoteText?: (text: string) => void
  sessionId?: string
  className?: string
  userName?: string
  userAvatarUrl?: string | null
  platform?: string | null
  connectors?: ConnectorResponse[]
  boundConnectionId?: string | null
  onShadowCreated?: (postId: string, dbPostId: string) => void
  onLogin?: () => void
  /** Studio: a card's placing button ("Queue ▾"), given its post and the card's actions. */
  renderPlacing?: (postId: string, actions: SessionPostPlacingActions) => ReactNode
  /** Studio: a card not saved yet saves as a draft (its top icon), after the card's edits are flushed. */
  saveDraft?: (postId: string, flush: () => Promise<boolean>) => void
  /** Studio: a card's Format, after the card's edits are flushed. */
  formatPost?: (postId: string, flush: () => Promise<boolean>) => void
  /** Another user's chat (a read-only view): the cards change nothing. */
  readOnly?: boolean
}

/** The board's SessionPostCards: the Studio work panel's Posts tab (column and sheet). */
export function SessionPostsCardList({
  posts,
  selectedPostIds,
  isProcessing,
  onToggleSelect,
  onRemovePost,
  onActionsClick,
  onAddToPost,
  onRegenerate,
  onRegenerateWithModel,
  models,
  onPostToSocial,
  onPostUpdate,
  onQuoteText,
  sessionId,
  userName,
  userAvatarUrl,
  platform,
  connectors,
  boundConnectionId,
  onShadowCreated,
  onLogin,
  renderPlacing,
  saveDraft,
  formatPost,
  readOnly,
}: Omit<SessionPostsPanelProps, "className">) {
  const { formatMessage } = useIntl()
  if (posts.length === 0) {
    return (
      <div className="flex items-center justify-center py-12 text-sm text-muted-foreground">
        {formatMessage({ id: "post_studio.posts.empty", defaultMessage: "No posts yet" })}
      </div>
    )
  }

  // A checkbox on each card from two posts on: one post is the chat's target with no
  // choice to make. The others are never greyed out or locked: an unticked card stays editable.
  const selectable = posts.length > 1 && !!onToggleSelect
  const selected = new Set(selectedPostIds)

  return (
    <div className="flex flex-col gap-3">
      {posts.map((post, index) => {
        return (
          <SessionPostCard
            key={post.id}
            post={post}
            postNumber={index + 1}
            selectable={selectable}
            isSelected={selected.has(post.id)}
            onToggleSelect={onToggleSelect ? () => onToggleSelect(post.id) : undefined}
            onRemove={onRemovePost ? () => onRemovePost(post.id) : undefined}
            onActionsClick={onActionsClick ? () => onActionsClick(post.id) : undefined}
            onAddToPost={onAddToPost ? () => onAddToPost(post.id) : undefined}
            isProcessing={isProcessing}
            onRegenerate={onRegenerate ? () => onRegenerate(post.id) : undefined}
            onRegenerateWithModel={onRegenerateWithModel ? (model: DropdownOption) => onRegenerateWithModel(post.id, model) : undefined}
            models={models}
            onPostToSocial={onPostToSocial ? (connectionId, expected) => onPostToSocial(post.id, connectionId, expected) : undefined}
            onPostUpdate={onPostUpdate}
            onQuoteText={onQuoteText}
            sessionId={sessionId}
            userName={userName}
            userAvatarUrl={userAvatarUrl}
            platform={platform}
            connectors={connectors}
            boundConnectionId={boundConnectionId}
            onShadowCreated={onShadowCreated}
            onLogin={onLogin}
            renderPlacing={renderPlacing ? (actions) => renderPlacing(post.id, actions) : undefined}
            onSaveDraft={saveDraft ? (flush) => saveDraft(post.id, flush) : undefined}
            onFormat={formatPost ? (flush) => formatPost(post.id, flush) : undefined}
            readOnly={readOnly}
          />
        )
      })}
    </div>
  )
}
