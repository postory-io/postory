"use client"

import { useCallback, useRef, useState, type ClipboardEvent, type DragEvent } from "react"

/** Whether a drag carries files (not text or a link being dragged). */
function carriesFiles(e: DragEvent): boolean {
  return Array.from(e.dataTransfer?.types ?? []).includes("Files")
}

/**
 * Paste and drop for the composer: files pasted from the clipboard (a screenshot
 * with Cmd+V) or dropped on it go to `addFiles`; pasted text stays a normal
 * paste, told to `onPastedText` too (a link may become a tile). `isDragging` lights the drop target while files hover over it.
 * Off (`enabled: false`), nothing is caught and a drop is the browser's.
 */
export function useAttachmentDrop(addFiles: (files: File[]) => void, enabled: boolean, onPastedText?: (text: string) => void) {
  const [isDragging, setIsDragging] = useState(false)
  // dragenter/dragleave fire for every child crossed: count them.
  const depthRef = useRef(0)

  const onDragEnter = useCallback((e: DragEvent) => {
    if (!enabled || !carriesFiles(e)) return
    e.preventDefault()
    depthRef.current += 1
    setIsDragging(true)
  }, [enabled])

  const onDragOver = useCallback((e: DragEvent) => {
    if (!enabled || !carriesFiles(e)) return
    // Without this the browser opens the file instead of dropping it here.
    e.preventDefault()
    e.dataTransfer.dropEffect = "copy"
  }, [enabled])

  const onDragLeave = useCallback((e: DragEvent) => {
    if (!enabled || !carriesFiles(e)) return
    depthRef.current = Math.max(0, depthRef.current - 1)
    if (depthRef.current === 0) setIsDragging(false)
  }, [enabled])

  const onDrop = useCallback((e: DragEvent) => {
    depthRef.current = 0
    setIsDragging(false)
    if (!enabled || !carriesFiles(e)) return
    e.preventDefault()
    const files = Array.from(e.dataTransfer.files ?? [])
    if (files.length) addFiles(files)
  }, [enabled, addFiles])

  const onPaste = useCallback((e: ClipboardEvent) => {
    if (!enabled) return
    const files = Array.from(e.clipboardData?.files ?? [])
    const text = e.clipboardData?.getData("text/plain") ?? ""
    if (text.trim()) onPastedText?.(text)
    // Cells copied from a sheet or a doc also carry a picture of themselves:
    // with words on the clipboard, the words are what was meant.
    if (files.length === 0 || text.trim()) return
    e.preventDefault()
    addFiles(files)
  }, [enabled, addFiles, onPastedText])

  return { isDragging, handlers: { onDragEnter, onDragOver, onDragLeave, onDrop, onPaste } }
}
