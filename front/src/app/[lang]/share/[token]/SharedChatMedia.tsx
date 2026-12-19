"use client"

import { useState, type CSSProperties, type ReactNode } from "react"
import { ImageOff, Play } from "lucide-react"
import { useIntl } from "react-intl"
import { chatFileName, type ChatFileKind } from "@/components/chat/attachments/chatPhotoLabel"
import { AudioRow } from "@/components/media/audio"
import { MediaTileVideoFrame } from "@/components/media/MediaTileVideoFrame"
import { MediaViewerDialog } from "@/components/media/MediaViewer"
import { ViewerPrompt } from "@/components/media/viewerParts"
import { formatDuration } from "@/components/post/media/mediaLayout"
import { cn } from "@/lib/utils"
import type { SharedChatMedia } from "@/services/chatShareLinks"
import type { SharedVisual } from "./sharedChatMessages"

const FILE_KIND: Record<SharedChatMedia["kind"], ChatFileKind> = { image: "photo", video: "video", audio: "audio" }

function useMediaName() {
  const intl = useIntl()
  return (media: SharedChatMedia) => chatFileName(FILE_KIND[media.kind], media.number, intl)
}

/** Rem: the tallest a file stands in the conversation. A sent one is a thumbnail, several side by side a smaller one; a made one is the reply's point. */
const SENT_HEIGHT = 11
const SENT_MANY_HEIGHT = 8.5
const MADE_HEIGHT = 32

/** A box of the file's own shape, at most that tall: held before the file loads, so nothing below it jumps. */
function fit(ratio: number, height: number): CSSProperties {
  return { aspectRatio: String(ratio), width: `${(height * ratio).toFixed(2)}rem` }
}

const CHIP = "flex h-6 items-center rounded-full bg-black/60 px-2 text-xs font-semibold leading-none text-white tabular-nums backdrop-blur-sm"

/** A picture or a video: opens in the viewer. Its number is the one the messages call it by. */
function VisualTile({ media, sentHeight, onOpen }: { media: SharedVisual; sentHeight: number; onOpen: (url: string) => void }) {
  const intl = useIntl()
  const name = useMediaName()(media)
  const height = media.made ? MADE_HEIGHT : sentHeight
  const video = media.kind === "video"
  // A made picture comes without its size: a square holds its place until the picture itself tells its shape.
  const [seen, setSeen] = useState<number | null>(null)
  const known = media.width && media.height ? media.width / media.height : null
  const measure = (img: HTMLImageElement | null) => {
    if (!known && img?.complete && img.naturalWidth) setSeen(img.naturalWidth / img.naturalHeight)
  }
  const cover = video ? media.poster_url : media.url
  return (
    <button
      type="button"
      data-testid="shared-chat-media"
      data-kind={media.kind}
      onClick={() => onOpen(media.url)}
      aria-label={intl.formatMessage({ id: "shared_chat.open_media", defaultMessage: "Open {name}" }, { name })}
      style={fit(known ?? seen ?? (video ? 16 / 9 : 1), height)}
      className={cn(
        "relative block max-w-full cursor-pointer overflow-hidden rounded-2xl bg-panel outline-none transition-opacity hover:opacity-95 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background",
        media.made && "sm:max-w-xl",
      )}
    >
      {cover ? (
        // eslint-disable-next-line @next/next/no-img-element -- a chat file from storage, shown as it is
        <img
          ref={measure}
          src={cover}
          alt=""
          loading="lazy"
          onLoad={(event) => measure(event.currentTarget)}
          className="size-full object-cover"
        />
      ) : (
        <MediaTileVideoFrame url={media.url} durationSeconds={media.seconds} />
      )}
      <span aria-hidden className="pointer-events-none absolute inset-0 rounded-2xl ring-1 ring-inset ring-line2/70" />
      {media.number ? <span aria-hidden className={cn(CHIP, "absolute left-2 top-2 min-w-6 justify-center px-1.5")}>{media.number}</span> : null}
      {video && (
        <>
          <span aria-hidden className="absolute left-1/2 top-1/2 flex size-12 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full bg-black/55 text-spot">
            <Play className="ml-0.5 size-6 fill-current" />
          </span>
          {media.seconds ? <span aria-hidden className={cn(CHIP, "absolute bottom-2 left-2 font-medium")}>{formatDuration(media.seconds)}</span> : null}
        </>
      )}
    </button>
  )
}

/** A file past its 30 days: what it was, and that it is gone. */
function GoneTile({ media }: { media: SharedChatMedia }) {
  const intl = useIntl()
  return (
    <div
      data-testid="shared-chat-media-gone"
      className="flex h-14 max-w-full items-center gap-2.5 rounded-xl border border-dashed border-line2 px-4 text-sm text-dim"
    >
      <ImageOff className="size-4 shrink-0" aria-hidden />
      <span className="min-w-0">
        {intl.formatMessage(
          { id: "shared_chat.media_gone", defaultMessage: "{name} is no longer available" },
          { name: useMediaName()(media) },
        )}
      </span>
    </div>
  )
}

/** A message's photos, videos and audio: the sent ones on its right side, the made ones large under the reply. */
export function SharedMediaRow({ media, end = false, onOpen }: {
  media: SharedChatMedia[]
  /** A user's message: to the right, above its words. */
  end?: boolean
  onOpen: (url: string) => void
}) {
  const name = useMediaName()
  if (media.length === 0) return null
  return (
    <div data-testid="shared-chat-media-row" className={cn("flex flex-wrap gap-2", end ? "justify-end" : "my-3")}>
      {media.map((item, index) => {
        if (!item.url) return <GoneTile key={index} media={item} />
        if (item.kind === "audio") {
          return (
            <AudioRow
              key={index}
              src={item.url}
              name={[item.number || !item.name?.trim() ? name(item) : null, item.name?.trim()].filter(Boolean).join(" · ")}
              durationSeconds={item.seconds}
              className="max-w-sm"
            />
          )
        }
        return <VisualTile key={index} media={{ ...item, url: item.url }} sentHeight={media.length > 1 ? SENT_MANY_HEIGHT : SENT_HEIGHT} onOpen={onOpen} />
      })}
    </div>
  )
}

/** The chat's files full size, one after another; one made here shows the words it was made from. */
export function SharedChatViewer({ visuals, url, onUrlChange }: {
  visuals: SharedVisual[]
  /** The open file, or null while closed. */
  url: string | null
  onUrlChange: (url: string | null) => void
}) {
  const intl = useIntl()
  const name = useMediaName()
  // The last one open stays drawn while the window closes.
  const [last, setLast] = useState(url)
  if (url && url !== last) setLast(url)
  const at = visuals.findIndex((media) => media.url === (url ?? last))
  const shown = visuals[at]
  if (!shown) return null
  const prompt: ReactNode = shown.prompt ? (
    <ViewerPrompt
      key={shown.url}
      text={shown.prompt}
      label={intl.formatMessage({ id: "shared_chat.prompt", defaultMessage: "Prompt" })}
      testId="shared-chat-prompt"
    />
  ) : null
  return (
    <MediaViewerDialog
      open={url !== null}
      onOpenChange={(open) => { if (!open) onUrlChange(null) }}
      title={name(shown)}
      description={intl.formatMessage({ id: "shared_chat.viewer_description", defaultMessage: "A file from this chat, full size" })}
      items={visuals.map((media) => ({
        key: media.url, url: media.url, alt: name(media), video: media.kind === "video", poster: media.poster_url,
        width: media.width, height: media.height,
      }))}
      index={at}
      onIndexChange={(next) => onUrlChange(visuals[next].url)}
      autoPlay
      noCapture
      details={prompt}
      testId="shared-chat-viewer"
    />
  )
}
