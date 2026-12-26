"use client"

import * as React from "react"
import { useIntl } from "react-intl"
import { ChatInput, type ChatInputOptions } from "@/components/chat/ChatInput"
import { SelectedPostBadge } from "@/components/chat/SelectedPostBadge"
import { selectionNumbers } from "@/components/chat/boardSelection"
import { useChatAttachments, type ChatAttachmentsController } from "@/components/chat/attachments/useChatAttachments"
import type { ComposerImageSettings } from "@/components/chat/imageMode/useComposerImageSettings"
import type { UnsentComposer } from "@/hooks/chat/useUnsentDraft"
import type { ChatInputStateResult } from "@/hooks/useChatInputState"
import type { SessionPost } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"

const PLACEHOLDER_SELECTED = { id: "chat.input.placeholder_selected", defaultMessage: "Applies to the selected post unless you name another" }
const PLACEHOLDER_SELECTED_SEVERAL = { id: "chat.input.placeholder_selected_several", defaultMessage: "Applies to the selected posts unless you name another" }
const PLACEHOLDER_DEFAULT = { id: "chat.input.placeholder_session", defaultMessage: "Ask to refine, rewrite, or generate a new post..." }
const PLACEHOLDER_ASSIST = { id: "chat.input.placeholder_assist", defaultMessage: "Ask for advice, ideas or feedback — or say \"write it\" when ready..." }

/**
 * What the composer's Recreate… replaces: the one ticked post, the ticked posts (their
 * words a plain message), the board's only post, else every post (null, 0).
 */
export function composerRecreateTarget(selectedPostIds: readonly string[], posts: SessionPost[]): { postId: string | null; postNumber: number; postNumbers?: number[] } {
  const numbers = selectionNumbers(posts, selectedPostIds)
  if (numbers.length > 1) return { postId: null, postNumber: 0, postNumbers: numbers }
  if (numbers.length === 1) return { postId: posts[numbers[0] - 1].id, postNumber: numbers[0] }
  if (posts.length === 1) return { postId: posts[0].id, postNumber: 1 }
  return { postId: null, postNumber: 0 }
}

export interface ChatInputAreaProps {
  /** The ticked posts (`boardSelection`: none on a board of fewer than two). */
  selectedPostIds: readonly string[]
  posts: SessionPost[]
  /** The chip's ×: nothing selected. */
  onClearSelection: () => void
  chatInputState: ChatInputStateResult
  chatMessage: string
  setChatMessage: (v: string) => void
  onSubmit: (options: ChatInputOptions) => void | boolean | Promise<void | boolean>
  isLoading?: boolean
  modeSlug?: string | null
  /** Extra content rendered after the badge (e.g. mobile drawer button) */
  badgeExtra?: React.ReactNode
  /** Called when user clicks stop button during loading */
  onStop?: () => void
  /** Stop was pressed and the turn is still closing. */
  isStopping?: boolean
  /** Connected social accounts */
  connectors?: ConnectorResponse[]
  /** Post-assistant projects are a conversation first; the placeholder says so */
  assistMode?: boolean
  /**
   * Overrides the composer placeholder for a surface that is not about posts.
   *
   * The selected-post placeholder still wins, because it describes a state the
   * user just put the composer into; on a surface with no posts that branch is
   * unreachable anyway. Omitted, the existing selected/assist/default chain is
   * used unchanged.
   */
  placeholder?: string
  /** The composer's photos, when the page needs them too (the failed bubble's Retry); else its own. */
  attachments?: ChatAttachmentsController
  /** The composer's image settings (the chat's). */
  imageSettings?: ComposerImageSettings
  /** Drawn at the top of the composer box (a shared source the first send carries). */
  header?: React.ReactNode
  /** Whose unsent message this composer keeps (ChatInput's `unsent`). */
  unsent?: UnsentComposer
}

export function ChatInputArea({
  selectedPostIds,
  posts,
  onClearSelection,
  chatInputState,
  chatMessage,
  setChatMessage,
  onSubmit,
  isLoading,
  modeSlug,
  onStop,
  isStopping,
  badgeExtra,
  connectors,
  assistMode,
  placeholder,
  attachments: attachmentsFromPage,
  imageSettings,
  header,
  unsent,
}: ChatInputAreaProps) {
  const { formatMessage } = useIntl()
  const numbers = selectionNumbers(posts, selectedPostIds)
  // Every Studio chat takes photos (ChatInput disables them for a read-only account).
  const ownAttachments = useChatAttachments({ enabled: !attachmentsFromPage, videos: true, documents: true, posts: true })
  const attachments = attachmentsFromPage ?? ownAttachments
  // The chip's × takes the chip away: focus goes to the box the next message is typed in.
  const inputRowRef = React.useRef<HTMLDivElement>(null)
  const clearSelection = () => {
    onClearSelection()
    inputRowRef.current?.querySelector("textarea")?.focus()
  }

  return (
    <div data-toast-reserve="">
      {/* Badge row */}
      <div className="mb-2 flex items-center gap-2">
        {numbers.length > 0 && (
          <SelectedPostBadge
            postIndex={numbers}
            onDeselect={clearSelection}
            disabled={isLoading}
          />
        )}
        {badgeExtra && (
          <>
            <div className="flex-1" />
            {badgeExtra}
          </>
        )}
      </div>
      <div ref={inputRowRef} className="flex items-end gap-2">
        <div className="min-w-0 flex-1">
          <ChatInput
            {...chatInputState}
            simple
            rows={2}
            placeholder={
              numbers.length > 0
                ? formatMessage(numbers.length > 1 ? PLACEHOLDER_SELECTED_SEVERAL : PLACEHOLDER_SELECTED)
                : placeholder ?? formatMessage(assistMode ? PLACEHOLDER_ASSIST : PLACEHOLDER_DEFAULT)
            }
            onSubmit={onSubmit}
            isLoading={isLoading}
            onStop={onStop}
            isStopping={isStopping}
            recreateTarget={composerRecreateTarget(selectedPostIds, posts)}
            value={chatMessage}
            onValueChange={setChatMessage}
            modeSlug={modeSlug}
            connectors={connectors}
            attachments={attachments}
            imageSettings={imageSettings}
            hideQuickActions={posts.length === 0}
            header={header}
            unsent={unsent}
          />
        </div>
      </div>
    </div>
  )
}
