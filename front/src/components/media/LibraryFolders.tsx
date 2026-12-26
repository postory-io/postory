"use client"

import { useId, useState, type DragEvent, type Ref } from "react"
import { ArrowDown, ArrowUp, Check, ChevronDown, ChevronRight, Folder, FolderInput, FolderOpen, FolderPlus, Images, Loader2 } from "lucide-react"
import { useForm } from "react-hook-form"
import { useIntl } from "react-intl"

import { SIDE_PANEL_LIST_CLASS, sidePanelRowClass } from "@/components/layout/side-panel/sidePanelRow"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Hint, Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import { ApiError } from "@/services/api"
import { createLibraryFolder, renameLibraryFolder, type MediaFolder, type MediaFolderCounts } from "@/services/mediaLibrary"

import { LibraryFolderMenu } from "./LibraryFolderActions"
import { LIBRARY_DRAG_TYPE } from "./useLibraryOrganization"
import type { FolderEntry } from "./useLibraryFolders"

interface Destinations {
  entries: FolderEntry[]
  activeId: string | null
}

interface LibraryFolderNavProps extends Destinations {
  onOpen: (folderId: string | null) => void
  onDropAssets?: (folderId: string | null, name: string) => void
  dropTarget: string | null
  /** "panel": the Media page's side panel list (its look, no box of its own); "box": the picker dialog's column. */
  variant?: "box" | "panel"
  /** Each folder row's Rename / Delete menu (General has none). */
  onRenameFolder?: (folder: MediaFolder) => void
  onDeleteFolder?: (folder: MediaFolder) => void
  onLayerOpenChange?: (open: boolean) => void
  /** The files each row shows when opened, at its right; none while loading. */
  counts?: MediaFolderCounts | null
}

/** A row's file count: muted, or the pill's own ink on the open row; nothing at 0. Its row's label says it ("General, 3 files"). */
function FolderCount({ count, inverted, className }: { count: number | undefined; inverted?: boolean; className?: string }) {
  const intl = useIntl()
  if (!count) return null
  return (
    <span data-testid="library-folder-count" aria-hidden
      className={cn("pointer-events-none ml-auto shrink-0 pl-1 text-xs font-normal tabular-nums", inverted ? "text-background/60" : "text-dim", className)}>
      {intl.formatNumber(count)}
    </span>
  )
}

/** The Media page's New folder button, in its Folders panel's head (and its phone Sheet's). */
export function LibraryNewFolderButton({ onClick, buttonRef, disabled }: {
  onClick: () => void
  buttonRef?: Ref<HTMLButtonElement>
  disabled?: boolean
}) {
  const intl = useIntl()
  const addFolderLabel = intl.formatMessage({ id: "media_library.add_new_folder", defaultMessage: "Add new folder" })
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button ref={buttonRef} type="button" variant="ghost" size="icon-sm" className="size-8 text-dim hover:text-foreground"
          aria-label={addFolderLabel} disabled={disabled} onClick={onClick} data-testid="library-new-folder">
          <FolderPlus className="size-4" aria-hidden />
        </Button>
      </TooltipTrigger>
      <TooltipContent>{addFolderLabel}</TooltipContent>
    </Tooltip>
  )
}

export function LibraryFolderNav({
  entries, activeId, onOpen, onDropAssets, dropTarget, variant = "box", onRenameFolder, onDeleteFolder, onLayerOpenChange, counts,
}: LibraryFolderNavProps) {
  const intl = useIntl()
  const rootName = intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
  const destinations: { id: string | null; name: string; depth: number; folder?: MediaFolder }[] = [
    { id: null, name: rootName, depth: 0 },
    ...entries.map(({ folder, depth }) => ({ id: folder.id, name: folder.name, depth, folder })),
  ]
  const panel = variant === "panel"
  const editable = !!(onRenameFolder && onDeleteFolder)
  const countOf = (id: string | null) => (counts ? (id === null ? counts.root : counts.folders[id]) : undefined)
  const labelOf = (id: string | null, name: string) => {
    const count = countOf(id)
    return count
      ? intl.formatMessage({ id: "media_library.folder_with_count", defaultMessage: "{name}, {count, plural, one {# file} other {# files}}" }, { name, count })
      : undefined
  }

  function acceptsDrop(event: DragEvent, id: string | null) {
    return onDropAssets && id !== activeId && event.dataTransfer.types.includes(LIBRARY_DRAG_TYPE)
  }

  const foldersLabel = intl.formatMessage({ id: "media_library.folders", defaultMessage: "Folders" })

  const nav = (
    <nav data-library-folder-navigation aria-label={foldersLabel}
      className={panel ? cn(SIDE_PANEL_LIST_CLASS, "space-y-0.5") : "min-h-0 min-w-0 overflow-y-auto p-1.5"}>
      {destinations.map(({ id, name, depth, folder }) => {
        const current = id === activeId
        const isDropTarget = dropTarget === (id ?? "root")
        const Icon = id === null ? Images : current ? FolderOpen : Folder
        const withMenu = editable && folder !== undefined
        return (
          <div key={id ?? "root"} className="group relative min-w-0 shrink-0">
            <Hint content={name} clipped>
              <button
                type="button"
                data-library-folder={id ?? "root"}
                aria-label={labelOf(id, name)}
                data-drop-target={isDropTarget ? "true" : undefined}
                aria-current={current ? "true" : undefined}
                className={cn(
                  panel
                    ? cn(sidePanelRowClass(current && !isDropTarget), "h-9 shrink-0 pointer-coarse:h-11")
                    : cn(
                      "flex w-full min-w-0 items-center gap-2 rounded-lg py-2 pr-2 text-left text-sm pointer-coarse:min-h-11 outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                      current && "bg-muted font-semibold",
                    ),
                  isDropTarget && "bg-spot/30 font-semibold ring-2 ring-spot-text ring-inset",
                  // The menu takes the count's place on hover, focus and while open (always shown below md and on touch: room for both).
                  withMenu && "max-md:pr-9 [@media(hover:none)]:pr-9 md:group-hover:pr-9 md:group-has-[[aria-haspopup]:focus-visible]:pr-9 md:group-has-data-[state=open]:pr-9",
                  // General has no menu: there its count lines up with the folders' beside theirs.
                  editable && !withMenu && "max-md:pr-9 [@media(hover:none)]:pr-9",
                )}
                style={{ paddingInlineStart: 8 + Math.min(depth, 5) * (panel ? 14 : 10) }}
                onClick={() => onOpen(id)}
                onDragOver={(event) => {
                  if (!acceptsDrop(event, id)) return
                  event.preventDefault()
                  event.dataTransfer.dropEffect = "move"
                }}
                onDrop={(event) => {
                  if (!acceptsDrop(event, id)) return
                  event.preventDefault()
                  onDropAssets?.(id, name)
                }}
              >
                <Icon className={cn("pointer-events-none size-4 shrink-0", !(panel && current && !isDropTarget) && "text-dim")} aria-hidden />
                <span className="pointer-events-none truncate">{name}</span>
                <FolderCount count={countOf(id)} inverted={panel && current && !isDropTarget}
                  className={withMenu ? "md:group-hover:hidden md:group-has-[[aria-haspopup]:focus-visible]:hidden md:group-has-data-[state=open]:hidden" : undefined} />
              </button>
            </Hint>
            {folder && onRenameFolder && onDeleteFolder && <LibraryFolderMenu folder={folder} inverted={panel && current && !isDropTarget}
              onRename={onRenameFolder} onDelete={onDeleteFolder} onLayerOpenChange={onLayerOpenChange} />}
          </div>
        )
      })}
    </nav>
  )
  if (panel) return nav
  const active = destinations.find(({ id }) => id === activeId) ?? destinations[0]
  return (
    <>
      {/* On a phone the tree would take the dialog's height from the grid: one folder picker instead. */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button type="button" variant="outline" size="sm" data-testid="library-folder-select"
            aria-label={`${foldersLabel}: ${active.name}`}
            className="w-full min-w-0 justify-start rounded-[11px] bg-transparent shadow-none sm:hidden">
            {active.id === null ? <Images className="size-4 text-dim" aria-hidden /> : <FolderOpen className="size-4 text-dim" aria-hidden />}
            <span className="min-w-0 flex-1 truncate text-left">{active.name}</span>
            <ChevronDown className="size-4 text-dim" aria-hidden />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" collisionPadding={12} className="max-h-72 w-(--radix-dropdown-menu-trigger-width) overflow-y-auto">
          {destinations.map(({ id, name, depth }) => (
            <DropdownMenuItem key={id ?? "root"} onSelect={() => onOpen(id)} aria-label={labelOf(id, name)}
              style={{ paddingInlineStart: 8 + Math.min(depth, 5) * 10 }}>
              {id === null ? <Images className="size-4 text-dim" aria-hidden /> : <Folder className="size-4 text-dim" aria-hidden />}
              <span className="min-w-0 flex-1 truncate">{name}</span>
              <FolderCount count={countOf(id)} />
              {/* Every row keeps the tick's room, so the counts line up. */}
              <Check className={cn("size-4", id !== activeId && "invisible")} aria-hidden />
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <div className="flex max-h-96 min-w-0 flex-col rounded-xl border border-line2 max-sm:hidden">{nav}</div>
    </>
  )
}

/** "General › Campaign › Final" above a folder's files: where it sits, each step opens. */
export function LibraryBreadcrumb({ entries, activeId, onOpen }: Destinations & { onOpen: (folderId: string | null) => void }) {
  const intl = useIntl()
  const byId = new Map(entries.map(({ folder }) => [folder.id, folder]))
  const path: MediaFolder[] = []
  for (let id: string | null = activeId; id && path.length < 50; id = byId.get(id)?.parent_id ?? null) {
    const folder = byId.get(id)
    if (!folder) break
    path.unshift(folder)
  }
  if (!path.length) return null
  const rootName = intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
  const steps: { id: string | null; name: string }[] = [{ id: null, name: rootName }, ...path.map(({ id, name }) => ({ id, name }))]
  return (
    <nav aria-label={intl.formatMessage({ id: "media_library.folder_path", defaultMessage: "Folder path" })} data-testid="library-breadcrumb"
      className="-mt-1 flex min-w-0 items-center gap-1 text-sm">
      {steps.map((step, index) => {
        const last = index === steps.length - 1
        return (
          <span key={step.id ?? "root"} className={cn("flex min-w-0 items-center gap-1", last ? "shrink" : "shrink-[2]")}>
            {index > 0 && <ChevronRight className="size-3.5 shrink-0 text-dim" aria-hidden />}
            {last ? (
              <span aria-current="page" className="flex min-w-0 items-center gap-1.5 font-semibold">
                <FolderOpen className="size-4 shrink-0 text-dim" aria-hidden />
                <span className="truncate">{step.name}</span>
              </span>
            ) : (
              <button type="button" onClick={() => onOpen(step.id)}
                className="truncate rounded-md px-1 text-dim pointer-coarse:-my-2.5 pointer-coarse:py-2.5 outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
                {step.name}
              </button>
            )}
          </span>
        )
      })}
    </nav>
  )
}

interface LibraryMoveMenuProps extends Destinations {
  count: number
  busy: boolean
  onMove: (folderId: string | null, name: string) => void
  onMoveEarlier?: () => void
  onMoveLater?: () => void
}

export function LibraryMoveMenu({ entries, activeId, count, busy, onMove, onMoveEarlier, onMoveLater }: LibraryMoveMenuProps) {
  const intl = useIntl()
  const rootName = intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
  const hasFolderDestination = activeId !== null || entries.length > 0
  const showReorder = !!(onMoveEarlier || onMoveLater)
  const label = intl.formatMessage({ id: "media_library.move_selected", defaultMessage: "Move selected ({count})" }, { count })
  if (!hasFolderDestination && !showReorder) return null

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" disabled={busy} aria-label={label}>
          {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <FolderInput className="size-4" aria-hidden />}
          <span className="max-sm:hidden">{label}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" collisionPadding={12} className="max-w-[min(75vw,20rem)]">
        {activeId !== null && <DropdownMenuItem onSelect={() => onMove(null, rootName)}><Images aria-hidden />{rootName}</DropdownMenuItem>}
        {entries.filter(({ folder }) => folder.id !== activeId).map(({ folder, depth }) => (
          <DropdownMenuItem key={folder.id} style={{ paddingInlineStart: 12 + Math.min(depth, 5) * 10 }}
            onSelect={() => onMove(folder.id, folder.name)}>
            <Folder aria-hidden />
            <Hint content={folder.name} clipped tapToOpen={false}>
              <span className="truncate">{folder.name}</span>
            </Hint>
          </DropdownMenuItem>
        ))}
        {showReorder && <>
          {hasFolderDestination && <DropdownMenuSeparator />}
          <DropdownMenuItem disabled={!onMoveEarlier} onSelect={onMoveEarlier}>
            <ArrowUp aria-hidden />{intl.formatMessage({ id: "media_library.move_earlier", defaultMessage: "Move earlier" })}
          </DropdownMenuItem>
          <DropdownMenuItem disabled={!onMoveLater} onSelect={onMoveLater}>
            <ArrowDown aria-hidden />{intl.formatMessage({ id: "media_library.move_later", defaultMessage: "Move later" })}
          </DropdownMenuItem>
        </>}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

interface LibraryCreateFolderDialogProps {
  parentId: string | null
  parentName?: string
  /** Rename this folder instead of creating one. */
  renaming?: MediaFolder
  onClose: () => void
  restoreFocus: () => void
  onSaved: (folder: MediaFolder) => void
}

/** New folder, or Rename one (`renaming`): one name field, the same sibling rule. */
export function LibraryCreateFolderDialog({ parentId, parentName, renaming, onClose, restoreFocus, onSaved }: LibraryCreateFolderDialogProps) {
  const intl = useIntl()
  const nameId = useId()
  const errorId = useId()
  const [error, setError] = useState<string | null>(null)
  const { register, handleSubmit, formState } = useForm<{ name: string }>({ defaultValues: { name: renaming?.name ?? "" } })
  const { isSubmitting } = formState
  const nameError = error ?? formState.errors.name?.message
  const submit = handleSubmit(async ({ name }) => {
    setError(null)
    if (renaming && name.trim() === renaming.name) return onClose()
    try {
      const folder = renaming ? await renameLibraryFolder(renaming.id, name.trim()) : await createLibraryFolder(name.trim(), parentId)
      onSaved(folder)
      onClose()
    } catch (err) {
      setError(err instanceof ApiError && err.code === "media_folder_exists"
        ? intl.formatMessage({ id: "media_library.folder_exists", defaultMessage: "A folder with that name already exists here." })
        : renaming
          ? intl.formatMessage({ id: "media_library.folder_rename_failed", defaultMessage: "Couldn't rename this folder. Try again." })
          : intl.formatMessage({ id: "media_library.folder_create_failed", defaultMessage: "Couldn't create this folder. Try again." }))
      throw err
    }
  })

  return (
    <Dialog open onOpenChange={(open) => { if (!open && !isSubmitting) onClose() }}>
      <DialogContent className="sm:max-w-sm" {...(!parentName || renaming ? { "aria-describedby": undefined } : {})}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          restoreFocus()
        }}>
        <DialogHeader>
          <DialogTitle>{renaming
            ? intl.formatMessage({ id: "media_library.rename_folder_title", defaultMessage: "Rename folder" })
            : intl.formatMessage({ id: "media_library.new_folder", defaultMessage: "New folder" })}</DialogTitle>
          {parentName && !renaming && <DialogDescription>
            {intl.formatMessage({ id: "media_library.new_folder_in", defaultMessage: "Create inside {folder}" }, { folder: parentName })}
          </DialogDescription>}
        </DialogHeader>
        <form onSubmit={(event) => void submit(event).catch(() => undefined)} className="grid gap-4">
          <label htmlFor={nameId} className="grid gap-1.5 text-sm">
            {intl.formatMessage({ id: "media_library.folder_name", defaultMessage: "Folder name" })}
            <Input id={nameId} required maxLength={100} disabled={isSubmitting} aria-invalid={!!nameError}
              aria-describedby={nameError ? errorId : undefined}
              {...register("name", { validate: (name) => !!name.trim() || intl.formatMessage({ id: "media_library.folder_name_required", defaultMessage: "Enter a folder name." }) })} />
          </label>
          {nameError && <p id={errorId} role="alert" className="text-sm text-danger">{nameError}</p>}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={isSubmitting}>
              {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
            </Button>
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {renaming
                ? intl.formatMessage({ id: "media_library.rename_folder_save", defaultMessage: "Save name" })
                : intl.formatMessage({ id: "media_library.create_folder", defaultMessage: "Create folder" })}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
