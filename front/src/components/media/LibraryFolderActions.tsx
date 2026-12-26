"use client"

import { useEffect, useState } from "react"
import { Loader2, MoreHorizontal, Pencil, Trash2 } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Button, buttonVariants } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { apiErrorText } from "@/lib/apiErrorText"
import { cn } from "@/lib/utils"
import { deleteLibraryFolder, getLibrarySettings, type MediaFolder } from "@/services/mediaLibrary"

interface LibraryFolderMenuProps {
  folder: MediaFolder
  /** The row is the open folder: its colours are inverted in the side panel. */
  inverted: boolean
  onRename: (folder: MediaFolder) => void
  onDelete: (folder: MediaFolder) => void
  /** The menu opened (true) or closed (false): it portals outside the side panel, which holds its peek open meanwhile. */
  onLayerOpenChange?: (open: boolean) => void
}

/** A folder row's Rename / Delete menu, as a chat row's in the Studio panel (shown on hover, focus, phones and touch screens). */
export function LibraryFolderMenu({ folder, inverted, onRename, onDelete, onLayerOpenChange }: LibraryFolderMenuProps) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open || !onLayerOpenChange) return
    onLayerOpenChange(true)
    return () => onLayerOpenChange(false)
  }, [open, onLayerOpenChange])

  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-xs"
          data-testid="library-folder-menu"
          aria-label={intl.formatMessage({ id: "media_library.folder_actions", defaultMessage: "Folder actions for {name}" }, { name: folder.name })}
          className={cn(
            "absolute top-1/2 right-1 size-7 -translate-y-1/2 rounded-[8px] opacity-0 group-hover:opacity-100 focus-visible:opacity-100 data-[state=open]:opacity-100 max-md:opacity-100 [@media(hover:none)]:opacity-100",
            inverted ? "text-background hover:bg-background/15 hover:text-background" : "text-dim hover:bg-foreground/[0.08] hover:text-foreground",
          )}
        >
          <MoreHorizontal className="size-4" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" collisionPadding={12}>
        <DropdownMenuItem onSelect={() => onRename(folder)}>
          <Pencil className="size-4" aria-hidden />
          {intl.formatMessage({ id: "media_library.rename_folder", defaultMessage: "Rename" })}
        </DropdownMenuItem>
        <DropdownMenuItem className="text-block-text" onSelect={() => onDelete(folder)}>
          <Trash2 className="size-4" aria-hidden />
          {intl.formatMessage({ id: "media_library.delete_folder", defaultMessage: "Delete" })}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

interface LibraryDeleteFolderDialogProps {
  folder: MediaFolder | null
  /** Its id and every folder's inside it (deleted with it). */
  tree: Set<string> | null
  onCancel: () => void
  onDeleted: (folder: MediaFolder) => void
}

/** The confirm a folder delete passes: it says the files stay and move to General, and so do new files when it held the default folder. */
export function LibraryDeleteFolderDialog({ folder, tree, onCancel, onDeleted }: LibraryDeleteFolderDialogProps) {
  const intl = useIntl()
  const [busy, setBusy] = useState(false)
  // The default folder as read when this folder's confirm opened.
  const [defaultRead, setDefaultRead] = useState<{ for: string; id: string | null } | null>(null)
  const rootName = intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
  const nestedCount = tree ? tree.size - 1 : 0
  const defaultFolderId = defaultRead && defaultRead.for === folder?.id ? defaultRead.id : null
  const holdsDefault = !!defaultFolderId && !!tree?.has(defaultFolderId)

  // Read on open: the settings dialog may have changed the default since the page loaded.
  const folderId = folder?.id
  useEffect(() => {
    if (!folderId) return
    let live = true
    getLibrarySettings().then(
      (settings) => { if (live) setDefaultRead({ for: folderId, id: settings.default_folder_id ?? null }) },
      () => undefined,
    )
    return () => { live = false }
  }, [folderId])

  const confirm = async () => {
    if (!folder) return
    setBusy(true)
    try {
      await deleteLibraryFolder(folder.id)
      onDeleted(folder)
    } catch (err) {
      toast.error(intl.formatMessage({ id: "media_library.folder_delete_failed", defaultMessage: "Couldn't delete this folder" }), {
        description: apiErrorText(err, intl),
      })
      throw err
    } finally {
      setBusy(false)
    }
  }

  return (
    <AlertDialog open={folder !== null} onOpenChange={(next) => { if (!next && !busy) onCancel() }}>
      <AlertDialogContent data-testid="library-delete-folder-dialog">
        <AlertDialogHeader>
          <AlertDialogTitle className="[overflow-wrap:anywhere]">
            {intl.formatMessage({ id: "media_library.delete_folder_title", defaultMessage: "Delete {name}?" }, { name: folder?.name ?? "" })}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {nestedCount > 0
              ? intl.formatMessage(
                  {
                    id: "media_library.delete_folder_body_nested",
                    defaultMessage: "{count, plural, one {The folder inside it is deleted too.} other {The # folders inside it are deleted too.}} Every file in them moves to {root}; no file is deleted.",
                  },
                  { count: nestedCount, root: rootName },
                )
              : intl.formatMessage(
                  { id: "media_library.delete_folder_body", defaultMessage: "Its files move to {root}; no file is deleted." },
                  { root: rootName },
                )}
            {holdsDefault && ` ${intl.formatMessage(
              { id: "media_library.delete_folder_default", defaultMessage: "New files from posts, chat and AI will go to {root} instead." },
              { root: rootName },
            )}`}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={busy}>{intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}</AlertDialogCancel>
          <AlertDialogAction
            className={buttonVariants({ variant: "danger" })}
            disabled={busy}
            onClick={(event) => {
              event.preventDefault()
              void confirm().catch(() => undefined)
            }}
          >
            {busy && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {intl.formatMessage({ id: "media_library.delete_folder_confirm", defaultMessage: "Delete folder" })}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
