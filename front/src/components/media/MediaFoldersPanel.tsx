"use client"

import { useCallback, useEffect, type DragEvent, type ReactNode, type Ref } from "react"
import { useIntl } from "react-intl"

import { SidePanel, SidePanelButton } from "@/components/layout/side-panel/SidePanel"
import { useSidePanelState } from "@/components/layout/side-panel/useSidePanelState"
import { AppTopBar } from "@/components/layout/topbar/AppTopBar"

import { LibraryFolderNav, LibraryNewFolderButton } from "./LibraryFolders"
import type { MediaFolder, MediaFolderCounts } from "@/services/mediaLibrary"

import type { FolderEntry } from "./useLibraryFolders"

/** "1" pinned, "0" collapsed by the user; absent: pinned (the folders are the page's navigation). */
const MEDIA_PANEL_KEY = "postory-media-panel-pinned"

interface MediaFoldersPanelProps {
  entries: FolderEntry[]
  activeId: string | null
  onOpen: (folderId: string | null) => void
  dropTarget: string | null
  onDropAssets?: (folderId: string | null, name: string) => void
  /** The page's drag tracking (the drop target, the drag preview): the panel lies outside the page's box. */
  onDragOver: (event: DragEvent) => void
  onCreateFolder: () => void
  createFolderRef: Ref<HTMLButtonElement>
  createFolderDisabled: boolean
  /** A folder dialog (New, Rename, Delete) is open: it holds a peek open (it portals outside the panel). */
  folderDialogOpen: boolean
  onRenameFolder?: (folder: MediaFolder) => void
  onDeleteFolder?: (folder: MediaFolder) => void
  /** Each row's file count. */
  counts?: MediaFolderCounts | null
  children: ReactNode
}

/**
 * The Media page's Folders, in the app's one side panel (
 * "the same structure across the pages", as Calendar's Channels): General
 * and the nested folders, files dropped onto a folder move there, the open
 * folder inverted, each folder's Rename / Delete menu; New folder at the panel's head. Pinned open from lg until
 * the user collapses it; on phones its Sheet, from the bar's Folders button.
 * Also declares the page's bar ("Media"), which carries that button.
 */
export function MediaFoldersPanel({
  entries, activeId, onOpen, dropTarget, onDropAssets, onDragOver,
  onCreateFolder, createFolderRef, createFolderDisabled, folderDialogOpen, onRenameFolder, onDeleteFolder, counts, children,
}: MediaFoldersPanelProps) {
  const intl = useIntl()
  const panel = useSidePanelState(MEDIA_PANEL_KEY, { defaultPinned: true })
  const { lock, unlock, closePeek, setSheetOpen } = panel
  const title = intl.formatMessage({ id: "media_library.folders", defaultMessage: "Folders" })
  const toggleLabels = {
    expand: intl.formatMessage({ id: "side_panel.folders_expand", defaultMessage: "Expand folders" }),
    pin: intl.formatMessage({ id: "side_panel.folders_pin", defaultMessage: "Keep folders open" }),
    collapse: intl.formatMessage({ id: "side_panel.folders_collapse", defaultMessage: "Collapse folders" }),
  }

  useEffect(() => {
    if (!folderDialogOpen) return
    lock("layer")
    return () => unlock("layer")
  }, [folderDialogOpen, lock, unlock])
  // A folder row's menu portals outside the panel too.
  const menuLayer = useCallback((open: boolean) => (open ? lock("layer") : unlock("layer")), [lock, unlock])

  const open = (folderId: string | null) => {
    onOpen(folderId)
    // A peek or the Sheet gives way to the folder it opened; a pin stays.
    closePeek()
    setSheetOpen(false)
  }

  return (
    <SidePanel
      state={panel}
      title={title}
      toggleLabels={toggleLabels}
      testId="media-panel"
      headEnd={<LibraryNewFolderButton onClick={onCreateFolder} buttonRef={createFolderRef} disabled={createFolderDisabled} />}
      renderBody={() => (
        <div className="flex min-h-0 flex-1 flex-col" onDragOver={onDragOver}>
          <LibraryFolderNav variant="panel" entries={entries} activeId={activeId} onOpen={open}
            dropTarget={dropTarget} onDropAssets={onDropAssets} onRenameFolder={onRenameFolder}
            onDeleteFolder={onDeleteFolder} onLayerOpenChange={menuLayer} counts={counts} />
        </div>
      )}
    >
      {/* The page's title is the rail's name for it, "Media", in the shell's bar. */}
      <AppTopBar
        title={intl.formatMessage({ id: "nav.media_library", defaultMessage: "Media" })}
        start={<SidePanelButton label={title} onClick={() => setSheetOpen(true)} iconBelowSm />}
      />
      {children}
    </SidePanel>
  )
}
