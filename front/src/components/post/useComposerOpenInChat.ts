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
 *
 * Files with no words yet are a post too, whatever its channels need to publish: "write a caption for this video" is
 * asked before there is any text.
 */
export function useComposerOpenInChat(c: ComposerView): ComposerOpenInChat {
  const { formatMessage } = useIntl()
  // A saved post with nothing unsaved has nothing to write: only files on their way hold it.
  const untouched = c.isEditMode && !c.hasPendingEdits
  const filesOnly = !c.isThread && !c.newPostContent.trim() && Object.keys(c.partsOverrides).length === 0
    && c.newPostMedia.some((item) => item.status === "uploaded")
  const blockedReason = (untouched || filesOnly ? c.mediaIsUploading : c.saveDraftDisabled)
    ? c.saveDraftReason ?? formatMessage({ id: "composer.footer.reason_no_text", defaultMessage: "Write your post first" })
    : null
  // The chat the window was opened in: its card's, or its Plan's.
  const chatId = c.sessionId ?? (c.assistantCaller === "studio_modal" ? c.assistantRefId : null) ?? null

  /** Nothing of the user's is in the window: no words, in any version, and no file. */
  const isEmpty = () => !c.hasMedia
    && ![...c.canonicalParts(), ...Object.values(c.partsOverrides).flat()]
      .some((part) => part.content.trim() || part.mediaIds?.length)
    && !Object.values(c.contentOverrides).some((text) => text.trim())

  const start: ComposerOpenInChat["start"] = async (source, ask) => {
    if (c.isBusy) return
    if (blockedReason) {
      if (!ask || c.isEditMode || c.mediaIsUploading || !isEmpty()) {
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
