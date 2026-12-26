"use client"

import * as React from "react"
import { ImageOff, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import type { ChatPhoto } from "@/types/session"
import { Hint } from "@/components/ui/tooltip"
import { ElementsIcon } from "@/components/layout/app-nav"
import { useAddAsElement } from "@/components/elements/useAddAsElement"
import { BackdropButton } from "@/components/media/backdrop/BackdropButton"
import { ChatPhotoDialog } from "./ChatPhotoDialog"
import { useChatPhotoBackdrop } from "./useChatPhotoBackdrop"
import { ChatAudioThumb } from "./ChatAudioThumb"
import { chatPhotoLabel, chatPhotoName } from "./chatPhotoLabel"
import { ChatVideoThumb } from "./ChatVideoThumb"

interface MessagePhotosProps {
  photos: ChatPhoto[]
  /** Deletes a photo from its chat (the viewer's Delete); absent, the viewer has none. */
  onDeletePhoto?: (photo: ChatPhoto) => Promise<void>
  /** The agent's turn runs: the viewer's Delete waits for it to end. */
  deleteBlocked?: boolean
}

/**
 * A user message's photos, videos and audio: small frameless thumbnails, right-aligned above its
 * text (ChatGPT-like); their chat number ("Photo 2", the number the agent and the
 * user both say) stamped on the tile, in the tooltip, the label and the viewer's title, with the `@slug` of the
 * element that brought one. Each opens the viewer. One past its 30 days is a placeholder: its file is gone.
 */
export function MessagePhotos({ photos, onDeletePhoto, deleteBlocked = false }: MessagePhotosProps) {
  const intl = useIntl()
  const [open, setOpen] = React.useState<ChatPhoto | null>(null)
  const addAsElement = useAddAsElement("chat_media")
  const backdrop = useChatPhotoBackdrop()
  const [adding, setAdding] = React.useState<string | null>(null)
  if (photos.length === 0) return null

  return (
    <>
      <ul data-testid="message-photos" className="flex flex-wrap justify-end gap-2">
        {photos.map((photo, index) => {
          const label = chatPhotoLabel(photo, intl)
          if (photo.expired || !photo.url) {
            return (
              <li
                key={photo.id}
                data-testid="message-photo-expired"
                className="flex size-16 flex-col items-center justify-center gap-1 rounded-xl border border-dashed sm:size-20 border-line2 p-1 text-center text-[10.5px] leading-tight text-faint"
              >
                <ImageOff className="size-4" aria-hidden />
                <span>{intl.formatMessage({ id: "chat.attach.expired", defaultMessage: "This file was removed" })}</span>
              </li>
            )
          }
          if (photo.preview) {
            return (
              <li key={photo.id} className="size-16 overflow-hidden rounded-xl bg-panel sm:size-20">
                {/* eslint-disable-next-line @next/next/no-img-element -- a library image from storage, shown as it is */}
                <img src={photo.url} alt={label} className="size-full object-cover" />
              </li>
            )
          }
          const stamp = photo.n ? (
            <span aria-hidden data-testid="message-photo-number" className="pointer-events-none absolute left-1 top-1 flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-black/65 px-1 text-[10.5px] font-semibold leading-none text-white tabular-nums backdrop-blur-sm">
              {photo.n}
            </span>
          ) : null
          if (photo.audio) {
            return (
              <li key={`${photo.id}-${index}`} className="relative size-16 overflow-hidden rounded-xl sm:size-20" aria-label={label} data-testid="message-audio">
                <ChatAudioThumb url={photo.url} durationSeconds={photo.seconds ?? null} compact />
                {stamp}
              </li>
            )
          }
          return (
            <li key={`${photo.id}-${index}`} className="group/photo relative size-16 sm:size-20" data-chat-media-id={photo.id}>
              <Hint content={label}>
                <button
                  type="button"
                  onClick={() => setOpen(photo)}
                  aria-label={intl.formatMessage({ id: "chat.attach.open", defaultMessage: "Open {photo}" }, { photo: label })}
                  className="block size-full cursor-pointer overflow-hidden rounded-xl bg-panel transition-opacity hover:opacity-90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {photo.video
                    ? <ChatVideoThumb url={photo.url} compact />
                    // eslint-disable-next-line @next/next/no-img-element -- a chat photo from storage, shown as it is
                    : <img src={photo.url} alt={label} loading="lazy" className="size-full object-cover" />}
                </button>
              </Hint>
              {stamp}
              {/* A pointer's shortcut; on touch the viewer's own "Add as element" does it. */}
              <Hint content={intl.formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" })}>
                <button
                  type="button"
                  onClick={() => {
                    setAdding(photo.id)
                    void addAsElement.start({ chatPhotoId: photo.id }).finally(() => setAdding(null))
                  }}
                  disabled={addAsElement.busy}
                  aria-label={intl.formatMessage({ id: "elements.add_as.action_named", defaultMessage: "Add as element: {photo}" }, { photo: label })}
                  data-testid="message-photo-add-element"
                  className={adding === photo.id
                    ? "absolute right-1 top-1 flex size-6 items-center justify-center rounded-full bg-black/65 text-white backdrop-blur-sm"
                    : "tap-target absolute right-1 top-1 flex size-6 cursor-pointer items-center justify-center rounded-full bg-black/65 text-white opacity-0 backdrop-blur-sm transition-opacity hover:bg-black/80 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover/photo:opacity-100 [@media(hover:none)]:hidden"}
                >
                  {adding === photo.id ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <ElementsIcon className="size-3.5" aria-hidden />}
                </button>
              </Hint>
              {/* Touch sees it too, small enough that a tap on the photo's middle still opens it; the viewer has the full-size one. */}
              {backdrop.inChat && !photo.video && (
                <BackdropButton testId="message-photo-backdrop" onClick={() => backdrop.start(photo)}
                  wrapperClassName="absolute right-1 bottom-1 flex"
                  className="size-6 rounded-full bg-black/65 opacity-0 backdrop-blur-sm transition-opacity hover:bg-black/80 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring group-hover/photo:opacity-100 [@media(hover:none)]:opacity-100" />
              )}
            </li>
          )
        })}
      </ul>
      <ChatPhotoDialog
        photo={open}
        onOpenChange={(next) => { if (!next) setOpen(null) }}
        onDelete={onDeletePhoto}
        deleteBlocked={deleteBlocked}
        siblings={photos.filter((p) => !p.audio)}
        onNavigate={setOpen}
      />
      {addAsElement.dialog}
      {backdrop.dialog}
    </>
  )
}
