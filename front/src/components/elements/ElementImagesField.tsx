"use client"

import { useEffect, useId, useRef, useState } from "react"
import { ChevronLeft, ChevronRight, ImagePlus, Images, Loader2, RotateCcw, Smartphone, X } from "lucide-react"
import { useIntl } from "react-intl"

import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog"
import type { useLibraryUploads } from "@/components/media/useLibraryUploads"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Label } from "@/components/ui/label"
import { ALLOWED_IMAGE_TYPES, VISUAL_TYPES } from "@/lib/mediaTypes"
import { cn } from "@/lib/utils"
import type { MediaAsset } from "@/services/mediaLibrary"
import { ELEMENT_FILES_MAX, type ElementFile } from "@/types/elements"

import { ElementFilesViewer, viewableFiles } from "./ElementFilesViewer"
import { ElementImage } from "./ElementImage"

interface ElementImagesFieldProps {
  images: ElementFile[]
  onChange: (images: ElementFile[]) => void
  uploads: ReturnType<typeof useLibraryUploads>
  /** Files picked in Media, in their order. */
  onPicked: (assets: MediaAsset[]) => void
  /** The server's refusal of an image. */
  error?: string
  /** The device's file input, for a host that opens it at once ("Create from a photo"). */
  fileRef?: React.RefObject<HTMLInputElement | null>
  /** Why it takes photos only (its category is a character, prop or location); null: videos too. */
  photosOnly?: string | null
  /** What files this kind of element wants (its category's, ``categoryPrompts``). */
  hint?: string
  /** The element's name, the viewer's title. */
  name?: string
}

// Large enough to see who or what it is ("…"); a click opens it whole.
const TILE = "relative h-28 w-40 shrink-0 overflow-hidden rounded-lg"
const CONTROL = "tap-target flex size-6 cursor-pointer items-center justify-center rounded-full bg-black/60 text-white outline-none transition-colors hover:bg-black/80 focus-visible:ring-2 focus-visible:ring-ring"

/**
 * An item's pictures (up to 4): a tile each with its × and, with more than one, the
 * arrows that move it; "Add image or video" takes them from the device (into Media) or from Media. A click on a tile
 * opens the files in the media viewer.
 */
export function ElementImagesField({ images, onChange, uploads, onPicked, error, fileRef: hostFileRef, photosOnly = null, hint, name }: ElementImagesFieldProps) {
  const intl = useIntl()
  const { formatMessage } = intl
  const labelId = useId()
  const ownFileRef = useRef<HTMLInputElement>(null)
  const fileRef = hostFileRef ?? ownFileRef
  const addRef = useRef<HTMLButtonElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const [libraryOpen, setLibraryOpen] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  // The file open in the viewer, its place among the files still in Media; null: none.
  const [viewing, setViewing] = useState<number | null>(null)
  const viewable = viewableFiles(images)

  const pending = uploads.items.filter((item) => item.status === "queued" || item.status === "uploading")
  const failed = uploads.items.filter((item) => item.status === "failed")
  const gone = images.filter((image) => !image.available).length
  const room = ELEMENT_FILES_MAX - images.length - pending.length
  const tooMany = formatMessage({ id: "elements.images.max", defaultMessage: "Up to {max}, the first is the cover" }, { max: ELEMENT_FILES_MAX })

  const noRoom = formatMessage(
    { id: "elements.images.too_many", defaultMessage: "Up to {max} files. The rest were not added." },
    { max: ELEMENT_FILES_MAX },
  )

  /** A control that goes as it is used hands the focus to "Add image or video", or to the last picture's × when there is no room. */
  const keepFocus = () => {
    window.requestAnimationFrame(() => {
      const removes = listRef.current?.querySelectorAll<HTMLButtonElement>("[data-remove]")
      ;(addRef.current ?? removes?.[removes.length - 1])?.focus()
    })
  }

  // The Media picker closed, the last free place was taken or an upload ended: what held the focus is gone with it.
  const full = room <= 0
  const uploading = pending.length
  const before = useRef({ full, libraryOpen, uploading })
  useEffect(() => {
    const was = before.current
    before.current = { full, libraryOpen, uploading }
    if (libraryOpen || (was.libraryOpen === libraryOpen && was.full === full && was.uploading === uploading)) return
    const timer = setTimeout(() => {
      const active = document.activeElement
      if (active && active !== document.body && active.getAttribute("role") !== "dialog") return
      const removes = listRef.current?.querySelectorAll<HTMLButtonElement>("[data-remove]")
      ;(addRef.current ?? removes?.[removes.length - 1])?.focus()
    }, 100)
    return () => clearTimeout(timer)
  }, [full, libraryOpen, uploading])

  const addFiles = (files: File[]) => {
    // Images and videos (an AI video follows an item's video); a character, prop or location photos only.
    const pictures = files.filter((file) => (photosOnly ? ALLOWED_IMAGE_TYPES : VISUAL_TYPES).includes(file.type))
    if (photosOnly && files.some((file) => file.type.startsWith("video/"))) {
      setNotice(photosOnly)
    } else if (pictures.length < files.length) {
      setNotice(formatMessage({ id: "elements.files.types", defaultMessage: "Only JPEG, PNG, WebP and GIF images or MP4 and MOV videos can be added" }))
    } else {
      setNotice(pictures.length > room ? noRoom : null)
    }
    if (room > 0 && pictures.length) uploads.add(pictures.slice(0, room), null)
  }

  const move = (index: number, by: -1 | 1) => {
    const next = [...images]
    const [image] = next.splice(index, 1)
    next.splice(index + by, 0, image)
    onChange(next)
    // At an end its arrow is gone: the focus stays on the moved tile, on the arrow it still has.
    window.requestAnimationFrame(() => {
      const tile = listRef.current?.children[index + by]
      const same = tile?.querySelector<HTMLButtonElement>(`[data-move="${by}"]`)
      ;(same ?? tile?.querySelector<HTMLButtonElement>("[data-move]"))?.focus()
    })
  }

  return (
    <div className="space-y-2" data-testid="element-images">
      <Label asChild>
        <span id={labelId}>{formatMessage({ id: "elements.form.images", defaultMessage: "Files" })} <span className="font-normal text-muted-foreground">{tooMany}</span></span>
      </Label>
      {hint && <p className="text-xs text-muted-foreground" data-testid="element-files-hint">{hint}</p>}
      <ul ref={listRef} aria-labelledby={labelId} className="flex flex-wrap gap-2">
        {images.map((image, i) => (
          <li key={image.assetId} className={TILE} data-testid="element-image">
            <ElementImage
              image={image}
              fallbackAlt={formatMessage({ id: "elements.images.nth", defaultMessage: "File {n}" }, { n: i + 1 })}
              className="size-full"
            />
            {image.available && image.url && (
              <button
                type="button"
                onClick={() => setViewing(viewable.findIndex((file) => file.assetId === image.assetId))}
                aria-label={formatMessage({ id: "elements.images.open_nth", defaultMessage: "Open file {n}" }, { n: i + 1 })}
                className="absolute inset-0 cursor-zoom-in rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                data-testid="element-image-open"
              />
            )}
            {i === 0 && images.length > 1 && (
              <span className="pointer-events-none absolute left-1 top-1 rounded-full bg-black/60 px-1.5 text-[10.5px] font-medium leading-[18px] text-white" data-testid="element-image-cover">
                {formatMessage({ id: "elements.images.cover", defaultMessage: "Cover" })}
              </span>
            )}
            <button
              type="button"
              onClick={() => {
                setNotice(null)
                onChange(images.filter((other) => other.assetId !== image.assetId))
                keepFocus()
              }}
              aria-label={formatMessage({ id: "elements.images.remove_nth", defaultMessage: "Remove file {n}" }, { n: i + 1 })}
              className={cn(CONTROL, "absolute right-1 top-1")}
              data-remove
              data-testid="element-image-remove"
            >
              <X className="size-3.5" aria-hidden />
            </button>
            {i > 0 && (
              <button
                type="button"
                data-move="-1"
                onClick={() => move(i, -1)}
                aria-label={formatMessage({ id: "elements.images.move_left", defaultMessage: "Move file {n} left" }, { n: i + 1 })}
                className={cn(CONTROL, "absolute bottom-1 left-1")}
              >
                <ChevronLeft className="size-3.5" aria-hidden />
              </button>
            )}
            {i < images.length - 1 && (
              <button
                type="button"
                data-move="1"
                onClick={() => move(i, 1)}
                aria-label={formatMessage({ id: "elements.images.move_right", defaultMessage: "Move file {n} right" }, { n: i + 1 })}
                className={cn(CONTROL, "absolute bottom-1 right-1")}
              >
                <ChevronRight className="size-3.5" aria-hidden />
              </button>
            )}
          </li>
        ))}
        {pending.map((item) => (
          <li key={item.key} className={cn(TILE, "flex items-center justify-center border border-line2 bg-panel")} data-testid="element-image-uploading">
            <Loader2 className="size-5 animate-spin text-dim" aria-hidden />
            <span
              role="progressbar"
              aria-valuenow={item.progress}
              aria-label={formatMessage({ id: "chat.attach.uploading", defaultMessage: "Uploading {percent}%" }, { percent: item.progress })}
              className="absolute bottom-1.5 text-xs tabular-nums text-dim"
            >
              {intl.formatNumber(item.progress / 100, { style: "percent" })}
            </span>
            <button
              type="button"
              onClick={() => {
                uploads.cancel(item.key)
                keepFocus()
              }}
              aria-label={formatMessage({ id: "elements.images.cancel", defaultMessage: "Cancel upload of {name}" }, { name: item.name })}
              className={cn(CONTROL, "absolute right-1 top-1")}
              data-remove
            >
              <X className="size-3.5" aria-hidden />
            </button>
          </li>
        ))}
        {room > 0 && (
          <li>
            <DropdownMenu modal={false}>
              <DropdownMenuTrigger asChild>
                <button
                  ref={addRef}
                  type="button"
                  data-testid="element-add-image"
                  className={cn(
                    TILE,
                    "flex cursor-pointer flex-col items-center justify-center gap-1.5 border border-dashed border-line2 text-xs text-dim outline-none transition-colors hover:bg-panel hover:text-ink focus-visible:ring-2 focus-visible:ring-ring",
                  )}
                >
                  <ImagePlus className="size-5" aria-hidden />
                  {photosOnly
                    ? formatMessage({ id: "elements.images.add_photo", defaultMessage: "Add photo" })
                    : formatMessage({ id: "elements.images.add", defaultMessage: "Add image or video" })}
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                <DropdownMenuItem data-testid="element-image-device" onSelect={() => fileRef.current?.click()}>
                  <Smartphone className="size-4" aria-hidden />
                  {formatMessage({ id: "chat.attach.from_device", defaultMessage: "From device" })}
                </DropdownMenuItem>
                <DropdownMenuItem data-testid="element-image-library" onSelect={() => setLibraryOpen(true)}>
                  <Images className="size-4" aria-hidden />
                  {formatMessage({ id: "chat.attach.from_library", defaultMessage: "From library" })}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </li>
        )}
      </ul>
      {gone > 0 && (
        <p className="text-xs text-wait-text">
          {formatMessage(
            { id: "elements.card.images_gone", defaultMessage: "{count, plural, one {# file was} other {# files were}} deleted from Media" },
            { count: gone },
          )}
        </p>
      )}
      {(error || notice || failed.length > 0) && (
        <ul className="space-y-1 text-xs text-block-text" role="alert" data-testid="element-images-error">
          {error && <li>{error}</li>}
          {notice && <li>{notice}</li>}
          {failed.map((item) => (
            <li key={item.key} className="flex flex-wrap items-center gap-x-3">
              <span className="min-w-0 [overflow-wrap:anywhere]">{item.error}</span>
              {item.retryable && (
                <button
                  type="button"
                  onClick={() => {
                    uploads.retry(item.key)
                    keepFocus()
                  }}
                  className="inline-flex cursor-pointer items-center gap-1 font-medium text-ink hover:underline"
                >
                  <RotateCcw className="size-3" aria-hidden />
                  {formatMessage({ id: "chat.attach.retry", defaultMessage: "Retry" })}
                </button>
              )}
              <button
                type="button"
                onClick={() => {
                  uploads.remove(item.key)
                  keepFocus()
                }}
                className="cursor-pointer font-medium text-ink hover:underline"
              >
                {formatMessage({ id: "elements.images.dismiss", defaultMessage: "Dismiss" })}
              </button>
            </li>
          ))}
        </ul>
      )}
      <input
        ref={fileRef}
        type="file"
        multiple
        accept={(photosOnly ? ALLOWED_IMAGE_TYPES : VISUAL_TYPES).join(",")}
        className="hidden"
        data-testid="element-image-input"
        tabIndex={-1}
        aria-hidden
        onChange={(event) => {
          const files = Array.from(event.target.files ?? [])
          event.target.value = ""
          if (files.length) addFiles(files)
        }}
      />
      <ElementFilesViewer files={images} index={viewing} onIndexChange={setViewing} name={name} />
      {libraryOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setLibraryOpen}
          maxSelect={Math.max(1, room)}
          refusePick={(picked, next) =>
            next.media_type === "audio"
              ? formatMessage({ id: "elements.files.types", defaultMessage: "Only JPEG, PNG, WebP and GIF images or MP4 and MOV videos can be added" })
              : photosOnly && next.media_type === "video"
                ? photosOnly
                : picked.length >= room ? noRoom : null}
          onPicked={(assets) => {
            setNotice(null)
            onPicked(assets)
          }}
        />
      )}
    </div>
  )
}
