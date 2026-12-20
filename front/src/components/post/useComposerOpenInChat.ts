import { useIntl } from "react-intl"
import { toast } from "sonner"

import { openPostInChat } from "@/lib/openPostInChat"
import type { ComposerView } from "@/components/post/composerContext"

export interface ComposerOpenInChat {
  /** Saves what is unsaved, closes the window and opens the post in a chat; `ask` waits in its box. */
  start: (source: "post_window" | "assistant", ask?: string) => Promise<void>
  /** Why it can't now (an empty post, files still uploading); null when it can. */
  blockedReason: string | null
}

/**
 * Open in chat from the post window. A new post becomes a draft, a scheduled one keeps its times (only the text is
 * written). In a chat's own window the post goes back to that chat. An ask about an empty new post goes without one.
 */
export function useComposerOpenInChat(c: ComposerView): ComposerOpenInChat {
  const { formatMessage } = useIntl()
  // A saved post with nothing unsaved has nothing to write: only files on their way hold it.
  const untouched = c.isEditMode && !c.hasPendingEdits
  const blockedReason = (untouched ? c.mediaIsUploading : c.saveDraftDisabled)
    ? c.saveDraftReason ?? formatMessage({ id: "composer.footer.reason_no_text", defaultMessage: "Write your post first" })
    : null
  // The chat the window was opened in: its card's, or its Plan's.
  const chatId = c.sessionId ?? (c.assistantCaller === "studio_modal" ? c.assistantRefId : null) ?? null

  const start: ComposerOpenInChat["start"] = async (source, ask) => {
    if (c.isBusy) return
    if (blockedReason) {
      if (!ask || c.isEditMode || c.mediaIsUploading) {
        toast.info(blockedReason)
        return
      }
      await c.confirmCancelCreate()
      openPostInChat({ postId: null, source, ask, sessionId: chatId })
      return
    }
    if (!untouched && c.xLinkViolation()) {
      c.xLinkPrice.guard(() => void start(source, ask))
      return
    }
    let postId = c.sessionId ? c.savedDraftId ?? null : c.draftPostId ?? c.initialPost?.id ?? null
    if (!untouched) {
      c.setIsCreating(true)
      try {
        const saved = await c.writeContentToServer(false)
        if (!c.sessionId) postId = saved.id
        c.onPostCreated(saved.id)
      } catch (error) {
        c.showSaveError(error, formatMessage({ id: "composer.toast.save_post_failed", defaultMessage: "Failed to save post" }))
        return
      } finally {
        c.setIsCreating(false)
      }
    }
    c.resetState()
    c.onOpenChange(false)
    openPostInChat({ postId, source, ask, sessionId: chatId })
  }

  return { start, blockedReason }
}
