"use client"

import { Check, Film, Frame, Loader2, Pencil, Trash2 } from "lucide-react"
import { useIntl } from "react-intl"
import { useState, type DragEvent, type MouseEvent } from "react"

import { MediaCheck, MediaRail, MediaRailButton, MediaResultMenu, MediaVideoBadge } from "@/components/chat/cards/MediaResultFrame"
import { Button } from "@/components/ui/button"
import { DropdownMenuItem } from "@/components/ui/dropdown-menu"
import { cn } from "@/lib/utils"
import { mediaSpecs } from "@/components/chat/cards/mediaSpecs"
import type { MediaAsset, MediaPlacement } from "@/services/mediaLibrary"

import { AudioTileFace, AudioTilePlay } from "./audio"
import { MediaCreateMenu } from "./MediaCreateMenu"
import { MediaTileChip } from "./MediaTileChip"
import { MediaTileVideoFrame } from "./MediaTileVideoFrame"
import { formatBytes } from "./useMediaLibrary"

interface Props {
  asset: MediaAsset
  /** Picked for the post (picker) — numbered by `order`. */
  selected: boolean
  order: number
  /** Ticked for a bulk action (page); undefined: no tick box. */
  checked?: boolean
  onCheck?: (checked: boolean) => void
  /** Some tile on the page is ticked: every tick box stays shown, so more can be ticked. */
  selecting?: boolean
  deleting: boolean
  /** Storage refused its delete: it stays, with a retry. */
  deleteFailed: boolean
  onToggle: () => void
  /** Shift+click ranges from the anchor, Cmd/Ctrl+click toggles one; absent: a modified click is a plain one. */
  onSelectWith?: (how: SelectHow) => void
  /** Absent: no delete on the tile (the chat's pick-only picker). */
  onDelete?: () => void
  /** The Media page's Rename; absent in a picker. */
  onRename?: () => void
  /** An image's "Put on a background" (the Media page); absent in a picker. */
  onPutOnBackground?: () => void
  onRetryDelete: () => void
  onDragStart?: (event: DragEvent<HTMLButtonElement>) => void
  onDragOver?: (event: DragEvent<HTMLLIElement>) => void
  onDrop?: (event: DragEvent<HTMLLIElement>) => void
  dropPlacement?: MediaPlacement
  dragging?: boolean
  /** "in N posts" opens the posts (the Media page); false in a picker, where leaving loses the post being made. */
  linkPosts?: boolean
  /** The Media page's "+" beside delete: a post with this file, here or in a new agent chat; absent in a picker. */
  create?: { canCreatePost: boolean; onCreatePost: () => void; onCreateInStudio: () => void; onAddAsElement?: () => void }
  /** A picker's file the post cannot take (an audio file where no destination takes audio): dimmed; a pick says why. */
  unavailable?: boolean
}

export type SelectHow = "range" | "toggle"

/** The modifier a click selects with, or null for a plain click. */
function selectHow(event: MouseEvent): SelectHow | null {
  return event.shiftKey ? "range" : event.metaKey || event.ctrlKey ? "toggle" : null
}

/** Shown on hover or keyboard focus, while the tile's Create menu is open, always on touch screens (the name over the picture). */
const REVEAL = "opacity-0 transition-opacity duration-150 group-hover:opacity-100 group-has-[:focus-visible]:opacity-100 group-has-[[data-state=open]]:opacity-100 [@media(hover:none)]:opacity-100"

/** One library file: its picture (a video's midpoint frame, playing muted under the mouse), its foot chip ("AI · in 1 post", a clock before the cleanup) and, on hover, its name and size; controls show on hover. */
export function MediaTile({ asset, selected, order, checked, onCheck, selecting, deleting, deleteFailed, onToggle, onSelectWith, onDelete, onRename, onPutOnBackground, onRetryDelete, onDragStart, onDragOver, onDrop, dropPlacement, dragging, linkPosts = false, create, unavailable = false }: Props) {
  const intl = useIntl()
  const video = asset.media_type === "video"
  const audio = asset.media_type === "audio"
  // A mouse over a video tile plays it muted; a touch never does.
  const [hovered, setHovered] = useState(false)
  // The badge follows the video itself: a play still loading or refused keeps the play icon.
  const [videoPlaying, setVideoPlaying] = useState(false)
  // The library's length, else the file's own once its metadata loads.
  const [ownSeconds, setOwnSeconds] = useState<number | null>(null)
  const seconds = asset.duration_seconds || ownSeconds
  // Beside the size on hover: "3.6 MB · 480p · 9:16" — a clip by its short side, a picture by its long one.
  const specs = mediaSpecs({ width: asset.width, height: asset.height, video })
  const hasChip = asset.source === "ai" || asset.used_in_posts > 0 || !!asset.auto_delete_at
  // The foot's left corner stacks the clip's badge (or an audio's play) over the chip: the name above them leaves room for both.
  const timed = video || audio
  const background = asset.media_type === "image" ? onPutOnBackground : undefined
  const inMenu = !!(background || onRename)
  const deleteLabel = intl.formatMessage({ id: "media_library.delete_short", defaultMessage: "Delete" })
  // A Shift press selects text and starts a drag on mouse down: a range does neither.
  const holdShift = (event: MouseEvent) => {
    if (event.shiftKey && onSelectWith) event.preventDefault()
  }
  return (
    <li className="group group/tile @container/tile relative" data-delete-failed={deleteFailed || undefined}
      data-drop-placement={dropPlacement} data-dragging={dragging || undefined} onDragOver={onDragOver} onDrop={onDrop}>
      {dropPlacement && <span aria-hidden className={cn(
        "pointer-events-none absolute inset-y-2 z-20 w-1 rounded-full bg-spot-text ring-2 ring-background",
        // Inside the tile's edge: the scroll box clips anything past the grid's left or right edge.
        dropPlacement === "before" ? "left-1" : "right-1",
      )} />}
      <button
        type="button"
        onClick={(event) => {
          const how = onSelectWith ? selectHow(event) : null
          if (how) onSelectWith?.(how)
          else onToggle()
        }}
        onMouseDown={holdShift}
        draggable={!!onDragStart}
        onDragStart={onDragStart}
        aria-pressed={selected}
        onPointerEnter={video ? (event) => setHovered(event.pointerType === "mouse") : undefined}
        onPointerLeave={video ? () => setHovered(false) : undefined}
        className={cn(
          "group/face relative block aspect-square w-full transform-gpu overflow-hidden rounded-xl bg-muted text-left outline-none",
          onDragStart && "cursor-grab active:cursor-grabbing",
          dragging && "opacity-45",
          unavailable && "opacity-45",
        )}
        data-media-thumbnail
        data-unavailable={unavailable || undefined}
      >
        {audio ? (
          <AudioTileFace name={asset.file_name} durationSeconds={asset.duration_seconds} size="grid"
            // Touch keeps the page's round buttons shown at the right: the name stands beside them, never under.
            className={create && "[@media(hover:none)]:pr-10"} />
        ) : video ? (
          <MediaTileVideoFrame url={asset.url} durationSeconds={asset.duration_seconds} playing={hovered && !dragging}
            onPlayingChange={setVideoPlaying} onDuration={setOwnSeconds}
            className="transition-[transform,filter] duration-300 ease-out group-hover:scale-[1.03] group-hover:brightness-105" />
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={asset.url} alt={asset.alt_text || asset.file_name} loading="lazy" draggable={false}
            className="size-full object-cover transition-[transform,filter] duration-300 ease-out group-hover:scale-[1.03] group-hover:brightness-105" />
        )}
        {/* An audio tile names itself on its face. */}
        {!audio && <span className={cn(
          "pointer-events-none absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/70 via-black/35 to-transparent px-2.5 pt-8 text-white",
          timed && hasChip ? "pb-[4.5rem]" : timed || hasChip ? "pb-10" : "pb-2", onCheck ? "pr-9" : "pr-2.5", REVEAL,
        )}>
          <span className="block truncate text-xs font-medium">{asset.file_name}</span>
          <span className="block truncate text-[11px] text-white/70" data-testid="media-tile-specs">
            <bdi dir="ltr">{[formatBytes(intl, asset.file_size), specs.quality, specs.aspect].filter(Boolean).join(" · ")}</bdi>
          </span>
        </span>}
        {selected && (
          <span className="absolute top-2 left-2 flex size-6 items-center justify-center rounded-full bg-spot text-xs font-semibold text-spot-ink shadow-sm">
            {order > 0 ? order : <Check className="size-4" aria-hidden />}
          </span>
        )}
        <span aria-hidden className={cn(
          "pointer-events-none absolute inset-0 rounded-xl ring-1 ring-line2 ring-inset group-focus-visible/face:ring-2 group-focus-visible/face:ring-ring",
          (selected || checked) && "ring-2 ring-spot-text",
          dragging && "border-2 border-dashed border-spot-text/70",
          deleteFailed && "ring-2 ring-danger",
        )} />
      </button>
      {/* The foot's left corner (the Media tab's too): a clip's badge or an audio's play over the chip. */}
      {(timed || hasChip) && (
        <div className="pointer-events-none absolute bottom-2 left-2 z-10 flex max-w-[calc(100%-2.5rem)] flex-col items-start gap-1">
          {video && <MediaVideoBadge seconds={seconds} playing={videoPlaying} />}
          {audio && <AudioTilePlay src={asset.url} name={asset.file_name} durationSeconds={asset.duration_seconds}
            className="pointer-events-auto relative" />}
          <MediaTileChip asset={asset} linked={linkPosts} className="pointer-events-auto" />
        </div>
      )}
      {onCheck && (
        <MediaCheck
          checked={checked ?? false}
          visible={!!selecting}
          onCheckedChange={onCheck}
          onMouseDown={holdShift}
          onClick={(event) => {
            const how = onSelectWith ? selectHow(event) : null
            if (!how) return
            // Radix skips its own toggle on a prevented click.
            event.preventDefault()
            onSelectWith?.(how)
          }}
          label={intl.formatMessage({ id: "media_library.select_file", defaultMessage: "Select {name}" }, { name: asset.file_name })}
        />
      )}
      {/* The rail: Write a post, and the ⋯ menu for the rest, so that on the smallest tile it ends above the tick box. A picker, whose tile can only delete, keeps the button. */}
      {(create || onDelete || onRename || onPutOnBackground) && (
        <MediaRail pinned={deleting}>
          {create && <MediaCreateMenu variant="tile" count={1} name={asset.file_name} canCreatePost={create.canCreatePost}
            onCreatePost={create.onCreatePost} onCreateInStudio={create.onCreateInStudio} onAddAsElement={create.onAddAsElement} />}
          {inMenu && !deleting && (
            <MediaResultMenu name={asset.file_name} testId="media-tile-more">
              {background && (
                <DropdownMenuItem data-testid="media-tile-put-on-background" onSelect={background}>
                  <Frame className="size-4" aria-hidden />{intl.formatMessage({ id: "backdrop.action", defaultMessage: "Put on a background" })}
                </DropdownMenuItem>
              )}
              {onRename && (
                <DropdownMenuItem data-testid="media-tile-rename" onSelect={onRename}>
                  <Pencil className="size-4" aria-hidden />{intl.formatMessage({ id: "media_library.rename_folder", defaultMessage: "Rename" })}
                </DropdownMenuItem>
              )}
              {onDelete && (
                <DropdownMenuItem data-testid="media-tile-delete" variant="destructive" onSelect={onDelete}>
                  <Trash2 className="size-4" aria-hidden />{deleteLabel}
                </DropdownMenuItem>
              )}
            </MediaResultMenu>
          )}
          {onDelete && (!inMenu || deleting) && (
            <MediaRailButton
              label={deleteLabel}
              ariaLabel={intl.formatMessage({ id: "media_library.delete", defaultMessage: "Delete {name} from your library" }, { name: asset.file_name })}
              testId="media-tile-delete"
              onClick={onDelete}
              disabled={deleting}
            >
              {deleting ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Trash2 className="size-4" aria-hidden />}
            </MediaRailButton>
          )}
        </MediaRail>
      )}
      {deleteFailed && (
        <div className="flex items-center justify-between gap-1 px-1 pt-1 text-[11px] text-danger" role="status">
          <span>{intl.formatMessage({ id: "media_library.not_deleted", defaultMessage: "Not deleted" })}</span>
          <Button type="button" variant="ghost" size="sm" className="h-6 px-1.5" onClick={onRetryDelete} disabled={deleting}
            aria-label={intl.formatMessage({ id: "media_library.retry_delete", defaultMessage: "Try deleting {name} again" }, { name: asset.file_name })}>
            {intl.formatMessage({ id: "media_library.retry", defaultMessage: "Try again" })}
          </Button>
        </div>
      )}
    </li>
  )
}

interface MediaDragPreviewProps {
  asset: MediaAsset
  count: number
  x: number
  y: number
  size: number
}

/** A small, fixed-size image of the picked file, with a count for a stack. */
export function MediaDragPreview({ asset, count, x, y, size }: MediaDragPreviewProps) {
  const intl = useIntl()
  const grouped = count > 1
  return (
    <span aria-hidden data-testid="library-drag-preview"
      className="pointer-events-none fixed z-[60] block"
      style={{ left: x, top: y, width: size, height: size }}>
      {grouped && <>
        <span className="absolute inset-0.5 rounded-[11px] border border-card bg-muted shadow-float" />
        <span className="absolute inset-1 -translate-x-0.5 -translate-y-0.5 rounded-[10px] border border-card bg-muted" />
      </>}
      <span className={cn(
        "absolute inset-0 overflow-hidden rounded-[10px] border-2 border-card bg-muted shadow-float",
        grouped && "right-2 bottom-2",
      )}>
        {asset.media_type === "audio" ? (
          <AudioTileFace name={asset.file_name} durationSeconds={asset.duration_seconds} size="mark" />
        ) : asset.media_type === "video" ? (
          <span className="flex size-full items-center justify-center text-dim" data-testid="library-drag-video">
            <Film className="size-5" aria-hidden />
          </span>
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={asset.url} alt="" draggable={false} className="size-full object-cover" />
        )}
      </span>
      {grouped && <span data-testid="library-drag-count"
        className="absolute right-0 bottom-0 min-w-5 rounded-full border-2 border-card bg-spot px-1 text-center text-[11px] leading-4 font-semibold text-spot-ink tabular-nums">
        {intl.formatNumber(count)}
      </span>}
    </span>
  )
}
