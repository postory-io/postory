"use client"

import { useEffect, useRef, useState, type RefObject } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { containsLink } from "@/lib/xLinks"
import { updatePost } from "@/services/posts"
import { assistantEdit } from "@/services/assistant"
import { isLimitError } from "@/services/api"
import { studioMutationError } from "@/lib/studioMutationError"
import { isPostChangedElsewhere, postChangedText } from "@/components/post/composerApiMessage"
import { ASSISTANT_QUICK_ACTIONS } from "@/components/post/AssistantQuickActions"
import { useAuth } from "@/hooks/useAuth"
import type { Post } from "@/types/post"

// The assistant's own "Fix & format" (its `quick_action` key: the server adds the
// user's format rules), so the list card's one-tap Format formats posts identically to the
// in-modal assistant chip. Metered the same way (POST /api/assistant/edit).
const FIX_FORMAT = ASSISTANT_QUICK_ACTIONS.find((a) => a.key === "fix-format")!

export interface PostCardBodyOptions {
  post: Post
  isArchived: boolean
  displayPlatform: string | null
  editedContent: string
  setEditedContent: (value: string) => void
  lastSavedContentRef: RefObject<string>
  singleDeliveryConnectionId: string | null
  singleDeliveryPartsOverride: string[] | null
  effectiveConnectionId: string | null
  xLinkNeedsAcknowledgement?: () => boolean
  setXLinkBlockOpen: (open: boolean) => void
  setIsSaving: (saving: boolean) => void
  mergeSettingsFromServer: (next: Post) => void
  saveFailedMessage?: string
  /** The copy the card last read or wrote (`Post.editVersion`): the save sends
   *  it, so a card left open on an older copy is refused. */
  editVersionRef?: RefObject<string | undefined>
  /** Re-read the post: the Reload of the "changed elsewhere" toast. */
  onReload?: () => void
}

/**
 * PostCard's body text: the inline-edit save on blur and the one-tap
 * "Fix & format". The posts list's card only — the chat card formats by a chat turn.
 */
export function usePostCardBody({
  post,
  isArchived,
  displayPlatform,
  editedContent,
  setEditedContent,
  lastSavedContentRef,
  singleDeliveryConnectionId,
  singleDeliveryPartsOverride,
  effectiveConnectionId,
  setXLinkBlockOpen,
  xLinkNeedsAcknowledgement,
  setIsSaving,
  mergeSettingsFromServer,
  saveFailedMessage: saveFailedOverride,
  editVersionRef,
  onReload,
}: PostCardBodyOptions) {
  const { formatMessage } = useIntl()
  const saveFailedMessage = saveFailedOverride ??
    formatMessage({ id: "post_studio.post.save_failed", defaultMessage: "Couldn't save post. Try again." })
  const { refreshUser } = useAuth()
  const [isFormatting, setIsFormatting] = useState(false)
  const bodySavePromiseRef = useRef<Promise<boolean> | null>(null)
  const latestContentRef = useRef(editedContent)
  useEffect(() => { latestContentRef.current = editedContent }, [editedContent])

  /**
   * Where the body text on this card lives. A single-delivery card edits THAT
   * account's version — its parts override when it has one (the publisher
   * ignores a text override while parts exist), else its text override. With no
   * single delivery account it edits the Original. Inline edits and Fix & format
   * both go through here so they can never write different fields.
   */
  const bodyTextPatch = (text: string) => {
    if (!singleDeliveryConnectionId) return { content: text }
    if (singleDeliveryPartsOverride) {
      const parts = [text, ...singleDeliveryPartsOverride.slice(1)]
      return {
        connectionPartsOverrides: {
          [singleDeliveryConnectionId]: parts.map((content) => ({ content })),
        },
      }
    }
    return { connectionContentOverrides: { [singleDeliveryConnectionId]: text } }
  }

  const changedElsewhere = () => toast.error(postChangedText(formatMessage), {
    duration: 15000,
    ...(onReload ? {
      action: {
        label: formatMessage({ id: "composer.toast.reload", defaultMessage: "Reload" }),
        onClick: onReload,
      },
    } : {}),
  })

  /** `editedFrom`: the copy this text was made from (Fix & format's, read before its model call); else the card's latest. */
  const flushBody = (persistNew = true, editedFrom?: string): Promise<boolean> => {
    if (bodySavePromiseRef.current) {
      const inFlight = bodySavePromiseRef.current
      return inFlight.then((ok) => {
        if (!ok) return false
        if (bodySavePromiseRef.current === inFlight) bodySavePromiseRef.current = null
        return flushBody(persistNew, editedFrom)
      })
    }
    const latestContent = latestContentRef.current
    if (!persistNew || latestContent === lastSavedContentRef.current || isArchived) return Promise.resolve(true)

    // A root URL is allowed once its publication price is acknowledged.
    if (displayPlatform === "x" && !post.replyTo && containsLink(latestContent) && xLinkNeedsAcknowledgement?.()) {
      setXLinkBlockOpen(true)
      return Promise.resolve(false)
    }

    const contentToSave = latestContent
    const previousSavedContent = lastSavedContentRef.current
    lastSavedContentRef.current = contentToSave
    setIsSaving(true)

    const task = (async () => {
      try {
        const expected = editedFrom ?? editVersionRef?.current
        const updated = await updatePost(post.id, {
          ...bodyTextPatch(contentToSave),
          ...(expected ? { expectEditVersion: expected } : {}),
        })
        mergeSettingsFromServer(updated)
        return true
      } catch (error) {
        // The user's text stays in the card either way; only the saved mark goes back.
        lastSavedContentRef.current = previousSavedContent
        if (isPostChangedElsewhere(error)) {
          changedElsewhere()
        } else {
          toast.error(studioMutationError(error, saveFailedMessage, formatMessage))
        }
        return false
      } finally {
        setIsSaving(false)
      }
    })()
    bodySavePromiseRef.current = task
    void task.then(() => {
      if (bodySavePromiseRef.current === task) bodySavePromiseRef.current = null
    })
    return task
  }

  const handleBlur = () => { void flushBody() }

  // One-tap "Fix & format": fixes grammar + reformats the post via the metered
  // post-assistant, then persists the result (same as a manual edit + blur).
  const handleFixFormat = async () => {
    if (isFormatting) return
    const text = editedContent.trim()
    if (!text) return
    // The copy the model formats: its answer saves against it, never against a newer
    // copy the card read while the model ran (the composer's save, a list reload).
    const formattedFrom = editVersionRef?.current
    setIsFormatting(true)
    try {
      const { new_post_text } = await assistantEdit({
        ai_source: "api",
        post_text: editedContent,
        instruction: FIX_FORMAT.instruction,
        quick_action: FIX_FORMAT.key,
        social_connection_id: effectiveConnectionId ?? null,
        caller: "drafts_card",
      })
      refreshUser().catch(() => {})
      if (!new_post_text || new_post_text === editedContent) {
        toast(formatMessage({ id: "posts.card.format_no_changes", defaultMessage: "Looks clean already — no changes needed." }))
        return
      }
      // Saved elsewhere meanwhile: the newer copy stays, the answer is dropped.
      if (editVersionRef && editVersionRef.current !== formattedFrom) {
        changedElsewhere()
        return
      }
      setEditedContent(new_post_text)
      latestContentRef.current = new_post_text
      // Surface changed root-link pricing before persisting formatted text.
      if (displayPlatform === "x" && !post.replyTo && containsLink(new_post_text) && xLinkNeedsAcknowledgement?.()) {
        setXLinkBlockOpen(true)
        return
      }
      await flushBody(true, formattedFrom)
    } catch (err) {
      // 429 fires the global upgrade dialog automatically; only toast others.
      if (!isLimitError(err)) toast(formatMessage({ id: "posts.card.format_failed", defaultMessage: "Couldn't format, please try again." }))
    } finally {
      setIsFormatting(false)
    }
  }

  return { isFormatting, handleBlur, flushBody, handleFixFormat }
}
