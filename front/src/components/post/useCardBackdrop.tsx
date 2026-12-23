"use client"

import { useCallback, useRef, type ReactNode } from "react"
import { useIntl } from "react-intl"

import { BackdropButton } from "@/components/media/backdrop/BackdropButton"
import { useBackdropWindow } from "@/components/media/backdrop/useBackdropWindow"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"

/**
 * "Put on a background" on the images of a chat's post card, read or edited, one post or a thread's parts. The post
 * takes the new picture at once, as the card's other media edits do; the attachment stays the same one.
 */
export function useCardBackdrop({ off, busy, putPicture }: {
  /** The shown media are not the card's to change (read-only, an account's own version). */
  off: boolean
  /** The agent's turn runs: the icon stays, greyed, saying why. */
  busy: boolean
  putPicture: (mediaId: string, assetId: string) => Promise<PostMedia>
}): {
  /** The icon; `onChanged` for a host with its own copy of the media (the thread's editor). */
  button: (item: PostMedia, onChanged?: (item: PostMedia) => void) => ReactNode
  /** The same, placed on a tile's corner. */
  badge: (item: PostMedia, onChanged?: (item: PostMedia) => void) => ReactNode
  dialog: ReactNode
} {
  const { formatMessage } = useIntl()
  const changed = useRef<((item: PostMedia) => void) | undefined>(undefined)
  const { start, dialog } = useBackdropWindow("chat_post", async (image, target) => {
    const saved = await putPicture(target.imageId, image.id)
    changed.current?.(saved)
  })
  const button = useCallback((item: PostMedia, onChanged?: (item: PostMedia) => void) =>
    off || item.mediaType !== "image" || item.status !== "uploaded" ? null : (
      <BackdropButton
        testId="media-put-on-background"
        disabledReason={busy ? formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" }) : null}
        onClick={() => {
          changed.current = onChanged
          start({ imageId: item.id, url: item.publicUrl, width: item.width, height: item.height })
        }}
        // "Edit with AI"'s look, its neighbour on the tile.
        className={cn(
          "size-9 bg-black/60 transition-opacity hover:bg-black/80 disabled:bg-black/40 disabled:text-white/60",
          "sm:size-6 sm:opacity-0 sm:group-hover/media:opacity-100 sm:group-hover/picture:opacity-100 sm:focus-visible:opacity-100 sm:[@media(hover:none)]:size-9 sm:[@media(hover:none)]:opacity-100 @max-[10rem]:size-6",
        )}
      />
    ), [off, busy, formatMessage, start])
  const badge = useCallback((item: PostMedia, onChanged?: (item: PostMedia) => void) => {
    const shown = button(item, onChanged)
    return shown && <span className="absolute right-1 bottom-1 z-[2] flex">{shown}</span>
  }, [button])
  return { button, badge, dialog }
}
