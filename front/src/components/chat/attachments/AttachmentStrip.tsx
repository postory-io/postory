"use client"

import { AlertCircle, ImageOff, Loader2, RotateCcw, X } from "lucide-react"
import { useRef, useState } from "react"
import { useIntl } from "react-intl"
import { BackdropButton } from "@/components/media/backdrop/BackdropButton"
import { useBackdropWindow } from "@/components/media/backdrop/useBackdropWindow"
import { cn } from "@/lib/utils"
import { AttachmentPreviewDialog, canPutOnBackground } from "./AttachmentPreviewDialog"
import { ChatAudioThumb } from "./ChatAudioThumb"
import { ChatVideoThumb } from "./ChatVideoThumb"
import { DocumentFormatIcon } from "./DocumentFormatIcon"
import { chatFileKind, chatFileName } from "./chatPhotoLabel"
import type { AttachmentItem, ChatAttachmentsController } from "./useChatAttachments"

type StripProps = Pick<ChatAttachmentsController, "items" | "notice" | "remove" | "retry"> & Partial<Pick<ChatAttachmentsController, "putPicture">> & {
  /** The number the chat gives the next file it numbers (`next_attachment_n`): a new tile shows its own before the send. */
  nextN?: number | null
}

/**
 * Each tile's chat number: a numbered file its own, a new one the next free in the strip's order — the
 * order the server numbers a message's files in, so "Photo 5" in the words is the tile that says it. None before the
 * chat's next number is known; a failed tile takes none.
 */
export function stripNumbers(items: readonly AttachmentItem[], nextN: number | null | undefined): Map<string, number> {
  const out = new Map<string, number>()
  let next = nextN ?? null
  for (const item of items) {
    // An element's file is sent by its `@slug`; a document has its own count, shown by none.
    if (item.element || item.document) continue
    if (item.photo?.n) out.set(item.key, item.photo.n)
    else if (item.status !== "error" && next != null) out.set(item.key, next++)
  }
  return out
}

/** A long file name cut in its middle, its end (the type) kept: "notes-really-a…name.png". */
function shortName(name: string): string {
  return name.length > 32 ? `${name.slice(0, 20)}…${name.slice(-10)}` : name
}

/**
 * A tile's picture, or the neutral placeholder: for a failed photo (its reason is
 * in the list below) and for one the browser cannot draw — never a broken-image
 * icon with the file name spilling out of the tile.
 */
function TilePreview({ url, name, dim }: { url?: string | null; name: string; dim: boolean }) {
  const [broken, setBroken] = useState<string | null>(null)
  if (!url || broken === url) {
    return (
      <span data-testid="chat-attachment-placeholder" className="flex size-full items-center justify-center text-faint">
        <ImageOff className="size-5" aria-hidden />
      </span>
    )
  }
  return (
    // eslint-disable-next-line @next/next/no-img-element -- a local blob or a storage URL, not an optimisable asset
    <img
      src={url}
      alt={name}
      onError={() => setBroken(url)}
      className={cn("size-full truncate object-cover text-[0px]", dim && "opacity-60")}
    />
  )
}

/**
 * The photos after the composer's attach tile, at its size, in the tile's own wrapping row (the
 * host's: this renders into it): a frameless rounded tile each (a click opens
 * it full size, a video shows its own frame) with its upload progress — none for a
 * library file, already stored — a round × in its corner (on hover, focus or touch) that removes it (and its file), and for a failed one its reason and,
 * when trying again may help, Retry. Tiles wrap rather than scroll, so nothing
 * of a tile hangs outside a scrolling box.
 */
export function AttachmentStrip({ items, notice, remove, retry, putPicture, nextN = null }: StripProps) {
  const intl = useIntl()
  const [viewing, setViewing] = useState<string | null>(null)
  // The tile being put on a background: the result takes its place, before the message is sent.
  const framing = useRef<string | null>(null)
  const backdrop = useBackdropWindow("message_box", (image) => {
    if (framing.current) putPicture?.(framing.current, image)
  })
  const putOnBackground = (item: AttachmentItem) => {
    if (!item.photo || !item.previewUrl) return
    framing.current = item.key
    setViewing(null)
    backdrop.start({ imageId: item.photo.id, url: item.previewUrl, width: item.photo.width, height: item.photo.height })
  }
  const numbers = stripNumbers(items, nextN)
  const kindOf = (item: AttachmentItem) => chatFileKind({ video: item.video || item.photo?.video, audio: item.audio || item.photo?.audio })
  /** "Photo 5", "Audio 7": the name the words use for it, stamped on the tile. */
  const numberLabel = (item: AttachmentItem) => {
    const n = numbers.get(item.key)
    return n ? chatFileName(kindOf(item), n, intl) : null
  }
  const tileLabel = (item: AttachmentItem) =>
    item.element ? `@${item.element.slug} · ${item.element.name}` : numberLabel(item) ?? (item.name || undefined)
  if (items.length === 0 && !notice) return null
  const failed = items.filter((item) => item.status === "error")
  const noted = items.filter((item) => item.status !== "error" && item.note)

  return (
    <div data-testid="chat-attachments" className="contents">
      {items.length > 0 && (
        <ul role="list" className="contents">
          {items.map((item) => {
            const removeLabel = item.element
              ? intl.formatMessage({ id: "chat.attach.remove_element", defaultMessage: "Remove @{slug}" }, { slug: item.element.slug })
              : item.document
              ? intl.formatMessage({ id: "chat.attach.remove_document", defaultMessage: "Remove document" })
              : kindOf(item) === "photo"
              ? intl.formatMessage({ id: "chat.attach.remove", defaultMessage: "Remove photo" })
              : kindOf(item) === "video"
              ? intl.formatMessage({ id: "chat.attach.remove_video", defaultMessage: "Remove video" })
              : intl.formatMessage({ id: "chat.attach.remove_audio", defaultMessage: "Remove audio" })
            const uploadingLabel = intl.formatMessage(
              { id: "chat.attach.uploading", defaultMessage: "Uploading {percent}%" },
              { percent: item.progress },
            )
            return (
              <li
                key={item.key}
                data-testid="chat-attachment"
                data-status={item.status}
                aria-label={tileLabel(item)}
                // eslint-disable-next-line no-restricted-syntax -- its tests read the label from title; to a Hint with them
                title={tileLabel(item)}
                className={cn(
                  "group/tile relative size-16 shrink-0 overflow-hidden rounded-xl bg-line2",
                  item.status === "error" && "ring-1 ring-inset ring-block/60",
                )}
              >
                {item.document ? (
                  // A document: its icon and name, nothing to open (what was read opens under the sent message).
                  <span data-testid="chat-attachment-document" className={cn("flex size-full flex-col items-center justify-center gap-1 px-1.5 text-dim", item.status === "uploading" && "opacity-60")}>
                    <DocumentFormatIcon name={item.name} className="h-9 w-[29px]" />
                    <span className="w-full truncate text-center text-[10px] leading-tight">{item.name}</span>
                  </span>
                ) : item.status !== "error" && kindOf(item) === "audio" ? (
                  <ChatAudioThumb url={item.previewUrl ?? item.photo?.url ?? null} durationSeconds={item.durationSeconds} dim={item.status !== "ready" && !item.linking} />
                ) : item.previewUrl && item.status !== "error" ? (
                  // The tile opens the full-size preview; its × (below) stays its own button.
                  <button
                    type="button"
                    onClick={() => setViewing(item.key)}
                    aria-label={intl.formatMessage({ id: "chat.attach.open", defaultMessage: "Open {photo}" }, { photo: tileLabel(item) ?? "" })}
                    className="block size-full cursor-zoom-in focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                    data-testid="chat-attachment-open"
                  >
                    {item.video || item.photo?.video
                      ? <ChatVideoThumb url={item.previewUrl} durationSeconds={item.durationSeconds} dim={item.status !== "ready" && !item.linking} />
                      : <TilePreview url={item.previewUrl} name={item.name} dim={item.status !== "ready" && !item.linking} />}
                  </button>
                ) : <TilePreview url={undefined} name={item.name} dim={false} />}
                {item.status === "uploading" && !item.linking && (
                  <span
                    role="progressbar"
                    aria-label={uploadingLabel}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={item.progress}
                    className="absolute inset-0 flex items-center justify-center bg-background/40"
                  >
                    <Loader2 className="size-5 animate-spin text-ink" aria-hidden />
                    <span className="absolute inset-x-0 bottom-0 h-[3px] bg-line2">
                      <span className="block h-full bg-spot" style={{ width: `${item.progress}%` }} />
                    </span>
                  </span>
                )}
                {/* Its number alone (a 64 px tile has no room for "Video 6"): the name is the tile's hint. */}
                {numbers.get(item.key) && (
                  <span aria-hidden data-testid="chat-attachment-number" className="pointer-events-none absolute left-1 top-1 flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-black/65 px-1 text-[10.5px] font-semibold leading-none text-white tabular-nums backdrop-blur-sm">
                    {numbers.get(item.key)}
                  </span>
                )}
                {/* An element's file: its @ where a number goes — it is the item's, sent by its @slug, numbered by none. */}
                {item.element && (
                  <span aria-hidden data-testid="chat-attachment-element" className="pointer-events-none absolute left-1 top-1 flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-black/65 px-1 text-[10.5px] font-semibold leading-none text-white backdrop-blur-sm">
                    @
                  </span>
                )}
                {item.status === "error" && (
                  <span className="absolute bottom-1 left-1 text-block-text">
                    <AlertCircle className="size-4" aria-hidden />
                  </span>
                )}
                {putPicture && canPutOnBackground(item) && (
                  <BackdropButton testId="chat-attachment-backdrop" onClick={() => putOnBackground(item)}
                    wrapperClassName="absolute right-1 bottom-1 flex"
                    className="size-5 rounded-full bg-black/60 opacity-0 backdrop-blur-sm transition-opacity hover:bg-black/80 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 group-hover/tile:opacity-100 group-focus-within/tile:opacity-100 [@media(hover:none)]:size-6 [@media(hover:none)]:after:absolute [@media(hover:none)]:after:-inset-1 [@media(hover:none)]:opacity-100" />
                )}
                <button
                  type="button"
                  onClick={(event) => {
                    // By keyboard (no pointer detail) the focus goes to the attach tile: this button goes with its photo.
                    const tile = event.detail === 0
                      ? event.currentTarget.closest("[data-attach-row]")?.querySelector<HTMLElement>("[data-testid=chat-attach]")
                      : null
                    remove(item.key)
                    tile?.focus()
                  }}
                  aria-label={removeLabel}
                  className="absolute right-1 top-1 flex size-5 cursor-pointer [@media(hover:none)]:size-6 [@media(hover:none)]:after:absolute [@media(hover:none)]:after:-inset-1 items-center justify-center rounded-full bg-black/60 text-white opacity-0 backdrop-blur-sm transition-opacity hover:bg-black/80 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 group-hover/tile:opacity-100 group-focus-within/tile:opacity-100 [@media(hover:none)]:opacity-100"
                >
                  <X className="size-3.5" aria-hidden />
                </button>
              </li>
            )
          })}
        </ul>
      )}
      {(failed.length > 0 || notice) && (
        <ul className="basis-full space-y-1 text-xs text-block-text" role="alert">
          {failed.map((item) => (
            <li key={item.key} className="flex flex-wrap items-center gap-x-2">
              <span className="min-w-0 [overflow-wrap:anywhere]">
                {item.name ? `${shortName(item.name)}: ${item.error}` : item.error}
              </span>
              {item.retryable && (
                <button
                  type="button"
                  onClick={() => retry(item.key)}
                  className="tap-target inline-flex cursor-pointer items-center gap-1 font-medium text-ink hover:underline"
                >
                  <RotateCcw className="size-3" aria-hidden />
                  {intl.formatMessage({ id: "chat.attach.retry", defaultMessage: "Retry" })}
                </button>
              )}
            </li>
          ))}
          {notice && <li>{notice}</li>}
        </ul>
      )}
      {noted.length > 0 && (
        <ul className="basis-full space-y-1 text-xs text-faint">
          {noted.map((item) => (
            <li key={item.key} className="min-w-0 [overflow-wrap:anywhere]">{(numberLabel(item) ?? shortName(item.name)) + ": " + item.note}</li>
          ))}
        </ul>
      )}
      <AttachmentPreviewDialog items={items} openKey={viewing} onOpenKeyChange={setViewing} remove={remove} putOnBackground={putPicture && putOnBackground} />
      {backdrop.dialog}
    </div>
  )
}
