"use client"

import { StudioPostsHeaderActions, type WorkColumn } from "@/components/chat/session/StudioPostsWorkspace"
import type { IntlShape } from "react-intl"
import type { SessionDetail } from "@/types/session"
import { viaAiAppText } from "@/components/post/ViaAiAppChip"
import { ShareChatButton } from "@/components/studio/ShareChatButton"

export function studioProjectHeading(
  session: SessionDetail,
  projectTitle: string | null | undefined,
  intl: IntlShape,
) {
  const { formatMessage } = intl
  const fallback = session.messages.find((message) => message.type === "user")?.content
    .trim()
    .split("\n")[0]
    .slice(0, 80) || formatMessage({ id: "studio.project.untitled", defaultMessage: "Untitled chat" })
  const sourceLabel = session.studioSource === "link"
    ? formatMessage({ id: "studio.project.source_link", defaultMessage: "From a link" })
    : session.studioSource === "draft"
      ? formatMessage({ id: "studio.project.source_draft", defaultMessage: "From a draft" })
      : session.studioSource === "assist"
        ? formatMessage({ id: "studio.project.source_assist", defaultMessage: "Post assistant" })
        : session.studioSource === "agent"
          ? formatMessage({ id: "studio.project.source_agent", defaultMessage: "Agent chat" })
          : formatMessage({ id: "studio.project.source_idea", defaultMessage: "From an idea" })
  // A chat an AI app started (MCP generate_post) says so, in the chip's words.
  const via = viaAiAppText(intl, session.createdVia)
  // An untitled chat's rail title is empty (studio_projects.py): the fallback labels it.
  return { projectTitle: projectTitle || fallback, sourceLabel: via ? `${sourceLabel} · ${via.text}` : sourceLabel }
}

interface StudioProjectHeaderActionsProps {
  /** The chat to share; none in a read-only view or a chat with no message yet (nothing to show). */
  shareSessionId?: string
  /** A turn runs: the link is read again at its end (the agent can share the chat in one). */
  isProcessing?: boolean
  postCount: number
  sheetOpen: boolean
  onSheetOpenChange: (open: boolean) => void
  column: WorkColumn
  onToggleDesktop: () => void
}

/**
 * The chat's header actions: Share, then the posts column's. No credit balance: Billing is a
 * link in the menu. On phones the Chats button is the shell bar's.
 */
export function StudioProjectHeaderActions({ shareSessionId, isProcessing = false, ...props }: StudioProjectHeaderActionsProps) {
  return (
    <>
      {shareSessionId && <ShareChatButton key={shareSessionId} sessionId={shareSessionId} isProcessing={isProcessing} />}
      <StudioPostsHeaderActions {...props} />
    </>
  )
}
