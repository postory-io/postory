"use client"

import { useRouter } from "next/navigation"
import { useRef, type ReactNode } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { useChatVideoActions } from "@/components/chat/cards/ChatVideoActionsContext"
import { useBackdropWindow } from "@/components/media/backdrop/useBackdropWindow"
import { chatPhotoFromLibrary, confirmedToChatPhoto } from "@/services/chatAttachments"
import type { ChatPhoto } from "@/types/session"

/**
 * "Put on a background" on a photo of the chat: the new picture waits in the message box, as Save frame's does, to be
 * sent or put on a post; it is in Media either way. The sent photo stays as it was.
 */
export function useChatPhotoBackdrop(): {
  /** The chat's message box can take the result: an icon on the photo itself is worth showing. */
  inChat: boolean
  /** `onPlaced`: once the result waits in the message box (a viewer closes then). */
  start: (photo: ChatPhoto, onPlaced?: () => void) => void
  dialog: ReactNode
} {
  const intl = useIntl()
  const router = useRouter()
  const compose = useChatVideoActions()?.compose
  const placed = useRef<(() => void) | undefined>(undefined)
  const backdrop = useBackdropWindow("chat", async (image) => {
    if (compose) {
      compose({ photos: [{ kind: "chat_photo", photo: confirmedToChatPhoto(await chatPhotoFromLibrary(image.id)) }] })
      placed.current?.()
      return
    }
    toast.success(intl.formatMessage({ id: "chat.attach.saved_to_library", defaultMessage: "Saved to your library" }), {
      action: {
        label: intl.formatMessage({ id: "chat.attach.open_library", defaultMessage: "Open library" }),
        onClick: () => router.push("/media-library"),
      },
    })
  })
  return {
    inChat: !!compose,
    start: (photo, onPlaced) => {
      if (!photo.url) return
      placed.current = onPlaced
      backdrop.start({ imageId: photo.id, url: photo.url, width: photo.width, height: photo.height })
    },
    dialog: backdrop.dialog,
  }
}
