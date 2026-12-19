"use client"

import { useRef, useState, type DragEvent } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { moveLibraryAssets, reorderLibraryAssets, type MediaAsset, type MediaPlacement } from "@/services/mediaLibrary"

import type { MediaLibraryState } from "./useMediaLibrary"

export const LIBRARY_DRAG_TYPE = "application/x-postory-library-assets"
export const LIBRARY_DRAG_PREVIEW_SIZE = 64
const PREVIEW_GAP = 12
const VIEWPORT_MARGIN = 8

interface Insertion {
  id: string
  placement: MediaPlacement
}

interface DraggedFiles {
  ids: string[]
  asset: MediaAsset
}

interface DragPreview {
  asset: MediaAsset
  count: number
  x: number
  y: number
}

function clampPreview(position: number, viewportSize: number) {
  return Math.max(VIEWPORT_MARGIN, Math.min(position, viewportSize - LIBRARY_DRAG_PREVIEW_SIZE - VIEWPORT_MARGIN))
}

function beside(bounds: DOMRect, x: number, y: number) {
  const farX = window.innerWidth - VIEWPORT_MARGIN - LIBRARY_DRAG_PREVIEW_SIZE
  const farY = window.innerHeight - VIEWPORT_MARGIN - LIBRARY_DRAG_PREVIEW_SIZE
  const left = bounds.left - PREVIEW_GAP - LIBRARY_DRAG_PREVIEW_SIZE
  const right = bounds.right + PREVIEW_GAP
  const above = bounds.top - PREVIEW_GAP - LIBRARY_DRAG_PREVIEW_SIZE
  const below = bounds.bottom + PREVIEW_GAP
  if (right <= farX) return { x: right, y: clampPreview(y, window.innerHeight) }
  if (left >= VIEWPORT_MARGIN) return { x: left, y: clampPreview(y, window.innerHeight) }
  if (below <= farY) return { x: clampPreview(x, window.innerWidth), y: below }
  if (above >= VIEWPORT_MARGIN) return { x: clampPreview(x, window.innerWidth), y: above }
  return null
}

function previewPosition(event: DragEvent, navigation: Element | null, folder: Element | null) {
  const x = (event.clientX || 0) + PREVIEW_GAP
  const y = (event.clientY || 0) + PREVIEW_GAP
  if (navigation) {
    // Desktop has a side column. A full-width layout needs space above or below.
    return beside(navigation.getBoundingClientRect(), x, y)
      ?? (folder ? beside(folder.getBoundingClientRect(), x, y) : null)
  }
  return { x: clampPreview(x, window.innerWidth), y: clampPreview(y, window.innerHeight) }
}

interface Options {
  library: MediaLibraryState
  inline: boolean
  hasFolderDestination: boolean
  checkedIds: Set<string>
  /** The list shows the folder's own order (Newest, nothing filtered out): only then can it be reordered. */
  ownOrder?: boolean
  onMoved: (ids: Set<string>) => void
}

export function useLibraryOrganization({ library, inline, hasFolderDestination, checkedIds, ownOrder = true, onMoved }: Options) {
  const intl = useIntl()
  const [busy, setBusy] = useState(false)
  const [dragPreview, setDragPreview] = useState<DragPreview | null>(null)
  const [draggedIds, setDraggedIds] = useState<Set<string>>(() => new Set())
  const [insertion, setInsertion] = useState<Insertion | null>(null)
  const [dropFolder, setDropFolder] = useState<string | null>(null)
  const running = useRef(false)
  const activeDrag = useRef<DraggedFiles | null>(null)
  const canMoveToFolder = inline && !busy && !library.loading && hasFolderDestination
  const canReorder = inline && !busy && !library.loading && !library.searching && ownOrder && library.items.length > 1
  // Why the files cannot be reordered right now, when the user could change it.
  // Only where there is something to reorder: one file or none needs no hint.
  const reorderHint: "search" | "view" | null = library.items.length < 2 ? null : library.searching ? "search" : !ownOrder ? "view" : null

  async function organize(action: () => Promise<void>, onSuccess: () => void, errorMessage: string) {
    if (running.current) return
    running.current = true
    setBusy(true)
    try {
      await action()
      onSuccess()
    } catch (error) {
      toast.error(errorMessage)
      throw error
    } finally {
      running.current = false
      setBusy(false)
      library.refreshVisible()
    }
  }

  function move(ids: string[], folderId: string | null, folderName: string) {
    if (!ids.length || folderId === library.folderId) return
    void organize(
      () => moveLibraryAssets(ids, folderId),
      () => {
        onMoved(new Set(ids))
        toast.success(intl.formatMessage(
          { id: "media_library.move_done", defaultMessage: "{count, plural, one {Moved # file to {folder}} other {Moved # files to {folder}}}" },
          { count: ids.length, folder: folderName },
        ))
      },
      intl.formatMessage({ id: "media_library.move_failed", defaultMessage: "Couldn't move the files. Try again." }),
    ).catch(() => undefined)
  }

  function reorder(ids: string[], anchorId: string, placement: MediaPlacement) {
    if (!canReorder || !ids.length || ids.includes(anchorId)) return
    void organize(
      () => reorderLibraryAssets(ids, library.folderId, anchorId, placement),
      () => toast.success(intl.formatMessage({ id: "media_library.order_saved", defaultMessage: "File order saved" })),
      intl.formatMessage({ id: "media_library.reorder_failed", defaultMessage: "Couldn't save the file order. Try again." }),
    ).catch(() => undefined)
  }

  function startDrag(event: DragEvent, asset: MediaAsset) {
    const ids = checkedIds.has(asset.id) ? [...checkedIds] : [asset.id]
    activeDrag.current = { ids, asset }
    setDraggedIds(new Set(ids))
    event.dataTransfer.effectAllowed = "move"
    event.dataTransfer.setData(LIBRARY_DRAG_TYPE, "move")
    trackDrag(event)
  }

  function endDrag() {
    const ids = activeDrag.current?.ids ?? []
    activeDrag.current = null
    setDraggedIds(new Set())
    clearDragFeedback()
    return ids
  }

  function clearDragFeedback() {
    setDragPreview(null)
    setInsertion(null)
    setDropFolder(null)
  }

  function trackDrag(event: DragEvent) {
    const dragged = activeDrag.current
    if (!dragged) return
    const target = event.target instanceof Element ? event.target : null
    const navigation = target?.closest("[data-library-folder-navigation]") ?? null
    const overFolder = target?.closest("[data-library-folder]") ?? null
    if (navigation || !event.defaultPrevented) setInsertion(null)
    setDropFolder(overFolder && event.defaultPrevented ? overFolder.getAttribute("data-library-folder") : null)
    const position = previewPosition(event, navigation, overFolder)
    setDragPreview(position ? { ...position, asset: dragged.asset, count: dragged.ids.length } : null)
  }

  function leavePage(event: DragEvent) {
    if (!activeDrag.current) return
    if (event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget)) return
    clearDragFeedback()
  }

  function insertionAt(event: DragEvent, id: string): Insertion | null {
    const dragged = activeDrag.current
    if (!dragged || dragged.ids.includes(id)) return null
    const { left, width } = event.currentTarget.getBoundingClientRect()
    return { id, placement: event.clientX < left + width / 2 ? "before" : "after" }
  }

  function dragOverTile(event: DragEvent, id: string) {
    const next = insertionAt(event, id)
    if (!next) return
    event.preventDefault()
    event.dataTransfer.dropEffect = "move"
    setInsertion((prev) => prev?.id === next.id && prev.placement === next.placement ? prev : next)
  }

  function dropOnTile(event: DragEvent, id: string) {
    const next = insertionAt(event, id)
    if (!next) return
    event.preventDefault()
    reorder(endDrag(), id, next.placement)
  }

  function dropOnFolder(id: string | null, name: string) {
    move(endDrag(), id, name)
  }

  const checkedPositions = library.items.flatMap((asset, index) => checkedIds.has(asset.id) ? [index] : [])
  const canReorderChecked = canReorder && checkedPositions.length > 0 && checkedPositions.length === checkedIds.size
  const earlier = canReorderChecked ? library.items[checkedPositions[0] - 1] : undefined
  const later = canReorderChecked ? library.items[checkedPositions[checkedPositions.length - 1] + 1] : undefined

  return {
    busy,
    canDrag: canMoveToFolder || canReorder,
    canMoveToFolder,
    canReorder,
    reorderHint,
    dragPreview,
    draggedIds,
    insertion,
    dropFolder,
    move,
    moveEarlier: earlier ? () => reorder([...checkedIds], earlier.id, "before") : undefined,
    moveLater: later ? () => reorder([...checkedIds], later.id, "after") : undefined,
    startDrag,
    trackDrag,
    leavePage,
    endDrag,
    dragOverTile,
    dropOnTile,
    dropOnFolder,
  }
}
