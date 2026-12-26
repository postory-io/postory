"use client"

import { useEffect, useRef, useState, type ReactNode } from "react"
import { ChevronLeft, ChevronRight, X, AlertTriangle, RotateCcw, Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { localeDir, type Locale } from "@/lib/i18n/config"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"
import type { UploadItem } from "@/hooks/useMediaUpload"
import { ExpiredMediaTile, type LibraryRestore } from "@/components/post/ExpiredMediaTile"
import { SaveToLibraryButton } from "@/components/post/SaveToLibraryButton"
import { useMediaSizes } from "@/components/post/useMediaSizes"
import { MediaLightbox } from "@/components/post/media/MediaLightbox"
import { MediaTile } from "@/components/post/media/MediaTile"
import { PostMediaLayout, type TileContext } from "@/components/post/media/PostMediaLayout"
import { layoutMedia, placeholderRatio, presetFor, type MediaDensity } from "@/components/post/media/mediaLayout"
import { Hint } from "@/components/ui/tooltip"

interface MediaGalleryProps {
  media: PostMedia[]
  uploads?: UploadItem[]
  onDelete?: (mediaId: string) => void
  onReorder?: (mediaIds: string[]) => void
  onRetry?: (uploadId: string) => void
  onCancel?: (uploadId: string) => void
  onReupload?: (expiredMediaId: string) => void
  /**
   * Remove an expired attachment where the gallery is otherwise read only (a
   * scheduled card). An editable gallery's expired tile removes through onDelete.
   */
  onRemoveExpired?: (expiredMediaId: string) => void
  /** Restore an expired attachment from its library file (it has one: assetId). */
  restore?: LibraryRestore
  isEditable?: boolean
  /** Drawn over each item's corner (the composer's alt text badge). */
  renderBadge?: (item: PostMedia) => ReactNode
  /** The post's one network: its feed's layout (`mediaLayout` presets). Several or none: X's. */
  platform?: string | null
  /** card: every box capped for a list; full: the network's own size (a preview). */
  density?: MediaDensity
  /** The still the post's video shows until it plays (a YouTube cover). */
  videoPoster?: string
}

// A small tile (a mosaic's corner on a phone) takes the small controls, so its arrows and X never overlap.
const CONTROL = "flex shrink-0 size-9 sm:pointer-fine:size-6 @max-[10rem]:size-6 items-center justify-center bg-black/60 text-white hover:bg-black/80 cursor-pointer"
const ICON = "size-4 sm:pointer-fine:size-3.5 @max-[10rem]:size-3.5"
// A move arrow's hit zone: 44px on a phone or a tablet (it may shrink on a narrow tile), the chip alone on a pointer.
const ARROW = "group/arrow pointer-events-auto flex h-full w-11 min-w-0 cursor-pointer items-start pt-1 [@media(max-width:639px),(pointer:coarse)]:@max-[6rem]:justify-center sm:pointer-fine:size-auto sm:pointer-fine:p-0"
const ON_HOVER = "opacity-100 sm:opacity-0 transition-opacity sm:group-hover/media:opacity-100 focus-visible:opacity-100 sm:[@media(hover:none)]:opacity-100"

function UploadProgressItem({
  item,
  onRetry,
  onCancel,
}: {
  item: UploadItem
  onRetry?: (id: string) => void
  onCancel?: (id: string) => void
}) {
  const { formatMessage } = useIntl()
  return (
    <div
      data-testid="media-upload"
      data-status={item.status}
      className="relative flex size-full items-center justify-center overflow-hidden border border-border bg-muted/50"
    >
      {item.status === "uploading" ? (
        <div className="flex flex-col items-center gap-2">
          <Loader2 className="size-5 animate-spin text-muted-foreground" />
          {/* No byte sent yet: the file is still read (its MD5, an image's resize). */}
          {item.progress > 0 ? (
            <>
              <div className="w-16 h-[3px] bg-line2 overflow-hidden">
                <div
                  className="h-full bg-spot transition-all"
                  style={{ width: `${item.progress}%` }}
                />
              </div>
              <span className="text-[10px] text-muted-foreground">{item.progress}%</span>
            </>
          ) : (
            <span className="text-[10px] text-muted-foreground">
              {formatMessage({ id: "media_library.upload_preparing", defaultMessage: "Preparing…" })}
            </span>
          )}
        </div>
      ) : (
        <div className="flex min-w-0 flex-col items-center gap-2">
          <AlertTriangle className="size-5 text-block-text" />
          <Hint content={item.error} clipped>
            <span
              data-testid="media-upload-error"
              className="text-[10px] text-block-text text-center px-2 line-clamp-4 break-words"
            >
              {item.error || formatMessage({ id: "composer.media.upload_failed", defaultMessage: "Failed" })}
            </span>
          </Hint>
          <div className="flex gap-1">
            {/* A final refusal (too large, damaged, empty) fails again on every try: remove only. */}
            {onRetry && item.retryable !== false && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onRetry(item.id)}
                className="h-6 text-xs px-2"
                aria-label={formatMessage({ id: "composer.media.retry_upload", defaultMessage: "Retry upload" })}
              >
                <RotateCcw className="size-3" />
              </Button>
            )}
            {onCancel && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => onCancel(item.id)}
                className="h-6 text-xs px-2"
                aria-label={formatMessage({ id: "composer.media.cancel_upload", defaultMessage: "Cancel upload" })}
              >
                <X className="size-3" />
              </Button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

type Entry = { kind: "media"; item: PostMedia } | { kind: "upload"; upload: UploadItem }

/**
 * A post's media as its network's feed shows them: one item at
 * its own shape, two to four as a mosaic, more as "+N" or a strip, by the
 * post's network (`mediaLayout` presets). Editing puts the controls on the
 * tiles and, past what the grid shows, a strip, so no item hides. A tile opens
 * the full-screen preview; a post's one video plays in place.
 */
export function MediaGallery({
  media,
  uploads = [],
  onDelete,
  onReorder,
  onRetry,
  onCancel,
  onReupload,
  onRemoveExpired,
  restore,
  isEditable = false,
  renderBadge,
  platform,
  density = "card",
  videoPoster,
}: MediaGalleryProps) {
  const { formatMessage, locale } = useIntl()
  // Saved to the library here: the item's own assetId comes with the next read.
  const [savedAssets, setSavedAssets] = useState<Record<string, string>>({})
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null)
  // An expired tile shows wherever it can be acted on (a scheduled card too);
  // a file the media settings removed shows everywhere, so the post says why.
  const expiredActionable = isEditable || !!onReupload || !!onRemoveExpired || !!restore
  const activeMedia = media
    .filter((m) => m.status !== "removed" || expiredActionable || m.removedReason === "retention")
    .map((m) => (savedAssets[m.id] && !m.assetId ? { ...m, assetId: savedAssets[m.id] } : m))
  const sizeOf = useMediaSizes(activeMedia)
  const viewable = activeMedia.filter((m) => m.status !== "removed")
  const showArrows = isEditable && activeMedia.length > 1 && !!onReorder
  const entries: Entry[] = [
    ...activeMedia.map((item): Entry => ({ kind: "media", item })),
    ...uploads.map((upload): Entry => ({ kind: "upload", upload })),
  ]
  const ratios = entries.map((entry) => {
    if (entry.kind === "upload") return placeholderRatio(entry.upload.isVideo ? "video" : entry.upload.isAudio ? "audio" : "image")
    const size = sizeOf(entry.item)
    if (size) return size.width / size.height
    // A removed file's note needs width, not a tall empty square.
    return entry.item.status === "removed" ? 16 / 9 : placeholderRatio(entry.item.mediaType)
  })
  const preset = presetFor(platform)
  const layout = layoutMedia(preset, ratios, { editable: isEditable, density })

  // A restored or re-uploaded file takes its expired tile's slot, as that tile
  // promises: the server numbers a new file last, so once it has landed (and the
  // expired row is gone) the gallery saves the order with it in that slot.
  const slot = useRef<{ expiredId: string; index: number; known: Set<string>; sawUpload: boolean } | null>(null)
  const holdSlot = (expiredId: string) => {
    const index = media.findIndex((m) => m.id === expiredId)
    if (index < 0 || !onReorder) return
    slot.current = { expiredId, index, known: new Set(media.map((m) => m.id)), sawUpload: false }
  }
  const mediaKey = media.map((m) => `${m.id}:${m.status}`).join(",")
  const uploading = uploads.some((u) => u.status === "uploading")
  useEffect(() => {
    const held = slot.current
    if (!held || !onReorder) return
    if (uploading) held.sawUpload = true
    if (media.some((m) => m.id === held.expiredId) || uploading) return
    const fresh = media.filter((m) => !held.known.has(m.id) && m.status === "uploaded").map((m) => m.id)
    if (fresh.length === 0) {
      // The upload was cancelled or failed: nothing takes the slot.
      if (held.sawUpload) slot.current = null
      return
    }
    slot.current = null
    const rest = media.map((m) => m.id).filter((id) => !fresh.includes(id))
    const order = [...rest.slice(0, held.index), ...fresh, ...rest.slice(held.index)]
    if (order.some((id, i) => id !== media[i]?.id)) onReorder(order)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs on the list's ids and states
  }, [mediaKey, uploading])

  // The row runs from the right in Arabic and Hebrew: the arrow to the earlier place is the one on the right there.
  const rtl = localeDir(locale as Locale) === "rtl"
  const moveLeft = formatMessage({ id: "composer.media.move_left", defaultMessage: "Move left" })
  const moveRight = formatMessage({ id: "composer.media.move_right", defaultMessage: "Move right" })

  const handleMove = (index: number, direction: "left" | "right") => {
    if (!onReorder) return
    const ids = activeMedia.map((m) => m.id)
    const newIds = [...ids]
    const len = ids.length
    const targetIndex = direction === "left" ? (index === 0 ? len - 1 : index - 1) : (index === len - 1 ? 0 : index + 1)
    newIds.splice(index, 1)
    newIds.splice(targetIndex, 0, ids[index])
    onReorder(newIds)
  }

  if (!layout) return null

  const renderTile = (index: number, context: TileContext) => {
    const entry = entries[index]
    if (entry.kind === "upload") {
      return <UploadProgressItem item={entry.upload} onRetry={onRetry} onCancel={onCancel} />
    }
    const item = entry.item
    if (item.status === "removed") {
      const remove = onRemoveExpired ?? (isEditable ? onDelete : undefined)
      return (
        <ExpiredMediaTile
          item={item}
          onRemove={remove && ((id) => { slot.current = null; remove(id) })}
          onReupload={onReupload && ((id) => { holdSlot(id); onReupload(id) })}
          restore={restore && {
            ...restore,
            onRestored: (restored, expiredId) => {
              holdSlot(expiredId)
              return restore.onRestored(restored, expiredId)
            },
          }}
          className="size-full overflow-auto rounded-none p-2"
        />
      )
    }
    const video = item.mediaType === "video"
    const single = context.mode === "single"
    // A video is never cropped where it stands alone; a tile crops it like a photo.
    const contain = context.contain || (video && (single || context.mode === "frame"))
    const player = video && single
    const unsaved = isEditable && !item.assetId && item.status === "uploaded"
    return (
      <div
        data-testid="media-item"
        data-media-id={item.id}
        data-media-type={item.mediaType}
        className="group/media @container relative size-full"
      >
        <MediaTile
          item={item}
          fit={contain ? "contain" : "cover"}
          player={player}
          poster={item.mediaType === "video" ? videoPoster : undefined}
          controls={showArrows}
          className="size-full"
          onOpen={player ? undefined : (e) => {
            e.stopPropagation()
            setLightboxIndex(viewable.findIndex((m) => m.id === item.id))
          }}
        />
        {showArrows && (
          // On a touch screen each arrow is a 44px touch target around the same chip, in the row left of the save and
          // remove zones; a tile narrower than its zones (8.25rem for three, 11rem for four) splits the row evenly,
          // one too narrow for four chips (7rem) drops the save zone there (arrows and remove come first), and
          // under 6rem each chip sits centred in its third, down to the 72px a phone's smallest tile has.
          <div
            className={cn(
              "pointer-events-none absolute top-0 left-0 flex h-11 sm:pointer-fine:top-1 sm:pointer-fine:left-1 sm:pointer-fine:right-auto sm:pointer-fine:h-auto sm:pointer-fine:gap-0.5 sm:has-[:focus-visible]:opacity-100",
              unsaved ? "right-22 [@media(max-width:639px),(pointer:coarse)]:@max-[11rem]:right-1/2 [@media(max-width:639px),(pointer:coarse)]:@max-[7rem]:right-1/3" : "right-11 [@media(max-width:639px),(pointer:coarse)]:@max-[8.25rem]:right-1/3",
              ON_HOVER,
            )}
          >
            <button
              type="button"
              onClick={(e) => { e.stopPropagation(); handleMove(index, "left") }}
              aria-label={rtl ? moveRight : moveLeft}
              className={cn(ARROW, "pl-1 [@media(max-width:639px),(pointer:coarse)]:@max-[6rem]:pl-0")}
            >
              <span className={cn(CONTROL, "group-hover/arrow:bg-black/80")}>
                <ChevronLeft className={ICON} />
              </span>
            </button>
            <button
              type="button"
              onClick={(e) => { e.stopPropagation(); handleMove(index, "right") }}
              aria-label={rtl ? moveLeft : moveRight}
              className={ARROW}
            >
              <span className={cn(CONTROL, "group-hover/arrow:bg-black/80")}>
                <ChevronRight className={ICON} />
              </span>
            </button>
          </div>
        )}
        {isEditable && onDelete && (
          // A 44px touch target on a touch screen around the same chip; a pointer's tile keeps its small one.
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); onDelete(item.id) }}
            aria-label={formatMessage({ id: "composer.media.remove", defaultMessage: "Remove media" })}
            className={cn(
              "group/remove absolute top-0 right-0 flex size-11 cursor-pointer items-start justify-end p-1 [@media(max-width:639px),(pointer:coarse)]:@max-[6rem]:justify-center [@media(max-width:639px),(pointer:coarse)]:@max-[6rem]:px-0 sm:pointer-fine:top-1 sm:pointer-fine:right-1 sm:pointer-fine:size-auto sm:pointer-fine:p-0",
              showArrows && (unsaved ? "[@media(max-width:639px),(pointer:coarse)]:@max-[11rem]:w-1/4 [@media(max-width:639px),(pointer:coarse)]:@max-[7rem]:w-1/3" : "[@media(max-width:639px),(pointer:coarse)]:@max-[8.25rem]:w-1/3"),
              ON_HOVER,
            )}
          >
            <span className={cn(CONTROL, "group-hover/remove:bg-black/80")}>
              <X className={ICON} />
            </span>
          </button>
        )}
        {unsaved && (
          <SaveToLibraryButton
            item={item}
            onSaved={(assetId) => setSavedAssets((prev) => ({ ...prev, [item.id]: assetId }))}
            className={cn(
              "absolute top-0 right-11 size-11 sm:pointer-fine:top-1 sm:pointer-fine:right-8 sm:pointer-fine:size-auto",
              showArrows && "[@media(max-width:639px),(pointer:coarse)]:@max-[11rem]:right-1/4 [@media(max-width:639px),(pointer:coarse)]:@max-[11rem]:w-1/4 [@media(max-width:639px),(pointer:coarse)]:@max-[7rem]:hidden",
            )}
          />
        )}
        {renderBadge?.(item)}
      </div>
    )
  }

  // The editor lists attachments as small thumbnails, as the chat's input does;
  // the preview pane shows them at the network's own size.
  if (density === "editor") {
    return (
      <>
        <div
          data-testid="media-gallery"
          data-layout="thumbs"
          data-preset={preset.id}
          className="flex min-w-0 select-none flex-wrap gap-2"
          onClick={(e) => e.stopPropagation()}
        >
          {entries.map((entry, index) => (
            <div
              key={entry.kind === "media" ? entry.item.id : `upload-${entry.upload.id}`}
              className="relative size-28 shrink-0 overflow-hidden rounded-xl bg-line2"
            >
              {renderTile(index, { mode: "grid", contain: false })}
            </div>
          ))}
        </div>
        <MediaLightbox items={viewable} index={lightboxIndex} onIndexChange={setLightboxIndex} />
      </>
    )
  }

  return (
    <>
      <div
        data-testid="media-gallery"
        data-layout={layout.mode}
        data-preset={preset.id}
        className="min-w-0 select-none"
        onClick={(e) => e.stopPropagation()}
      >
        <PostMediaLayout
          layout={layout}
          count={entries.length}
          radius={preset.radius}
          gap={preset.gap}
          renderTile={renderTile}
          keyOf={(index) => {
            const entry = entries[index]
            return entry.kind === "media" ? entry.item.id : `upload-${entry.upload.id}`
          }}
        />
      </div>
      <MediaLightbox items={viewable} index={lightboxIndex} onIndexChange={setLightboxIndex} />
    </>
  )
}
