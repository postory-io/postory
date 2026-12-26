"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { Loader2, Search, Trash2, Upload, X } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { RiImageAiLine, RiVideoAiLine } from "@/components/ui/reactIconsSubset"
import { apiErrorText } from "@/lib/apiErrorText"
import { ALL_ACCEPT, ALLOWED_AUDIO_TYPES, ALLOWED_IMAGE_TYPES, ALLOWED_VIDEO_TYPES, CHAT_TYPES } from "@/lib/mediaTypes"
import { cn } from "@/lib/utils"
import {
  attachFromLibrary,
  type AttachedMedia,
  type MediaAsset,
  type MediaFolder,
} from "@/services/mediaLibrary"
import type { PartPlacement } from "@/services/media"

import { LibraryDeleteDialog } from "./LibraryDeleteDialog"
import { LibraryDeleteFolderDialog } from "./LibraryFolderActions"
import { LibraryActiveFilters, LibraryFiltersButton, LibrarySortMenu, useLibraryAccounts } from "./LibraryFilters"
import { LibraryBreadcrumb, LibraryCreateFolderDialog, LibraryFolderNav, LibraryMoveMenu } from "./LibraryFolders"
import { MediaFoldersPanel } from "./MediaFoldersPanel"
import { LibraryGridEmpty, LibraryLoadFailed } from "./LibraryGridEmpty"
import { LibraryUploadQueue } from "./LibraryUploadQueue"
import { LibrarySelectionBar } from "./LibrarySelectionBar"
import { LibrarySpacePanel } from "@/components/media/LibrarySpacePanel"
import { useAddAsElement } from "@/components/elements/useAddAsElement"

import { MediaCreateMenu, type MediaCreateActions } from "./MediaCreateMenu"
import { MediaPreviewDialog } from "./MediaPreviewDialog"
import { MediaSettingsButton } from "./MediaSettingsDialog"
import { RenameFileDialog } from "./RenameFileDialog"
import { MediaDragPreview, MediaTile, type SelectHow } from "./MediaTile"
import { anchorAt, keepAnchor, NO_ANCHOR, selectRange, type RangeAnchor } from "./rangeSelection"
import { useLibraryDelete } from "./useLibraryDelete"
import { folderTree, useLibraryFolderCounts, useLibraryFolders } from "./useLibraryFolders"
import { LIBRARY_DRAG_PREVIEW_SIZE, useLibraryOrganization } from "./useLibraryOrganization"
import { useLibraryUploads } from "./useLibraryUploads"
import { useLibraryView } from "./useLibraryView"
import { UpscalePendingTile } from "./UpscalePendingTile"
import { useMediaAiWindows } from "./useMediaAiWindows"
import { useMediaLibrary } from "./useMediaLibrary"

/** A picker range's file the post has no room for (the rest are refused by its media rules, in their words). */
const NO_ROOM = Symbol("no room")

interface Props {
  open: boolean
  onOpenChange?: (open: boolean) => void
  /** Standalone management page: browse/delete/upload without a target post. */
  inline?: boolean
  /** The saved post the picked files are copied onto; null until there is one. */
  postId?: string | null
  /** With no post yet: makes it when the user attaches (null: it could not). */
  ensurePostId?: () => Promise<string | null>
  /** 1-based thread part. */
  part?: number
  /** The composer's part instead (a saved part's segment, or one only the composer has). */
  placement?: PartPlacement
  /** How many files one pick may add (the part's free places). */
  maxSelect?: number
  /** A Studio shadow's session, like the upload routes take. */
  sessionId?: string
  /** Each attached copy, in the order picked. */
  onAttached?: (media: AttachedMedia[]) => void
  /** Why `next` may not join the pick (the composer's media rules), or null. */
  refusePick?: (picked: MediaAsset[], next: MediaAsset) => string | null
  /** How many files the pick may hold given what is picked so far (a video on X takes one); `maxSelect` when absent. */
  capFor?: (picked: MediaAsset[]) => number
  /**
   * Pick-only (the chat's "From library"): images only, and "Add" hands the
   * picked files over in order — nothing is copied onto a post here.
   */
  allowVideoPick?: boolean
  /** Pick-only, videos alone (a video's reference): the gallery opens on videos, its upload takes videos. */
  videosOnly?: boolean
  /** Pick-only, audio alone (a video's reference audio): the gallery opens on audio, its upload takes audio. */
  audioOnly?: boolean
  onPicked?: (assets: MediaAsset[]) => void
  /** The page's Create (a tile's "+", the selection's and the preview's): a post with the files. */
  create?: MediaCreateActions
  /** Bumped by the page after a post was made here: the list and counts are read again. */
  refresh?: number
}

/** The page's Upload and Generate buttons on a phone: the icon over its words, so three fit in one row in any language. */
const PHONE_ADD_BUTTON = "max-sm:h-auto max-sm:min-h-14 max-sm:min-w-0 max-sm:flex-col max-sm:gap-1 max-sm:px-1 max-sm:text-xs max-sm:leading-tight max-sm:whitespace-normal max-sm:has-[>svg]:px-1"

/**
 * The media library (media-library): the
 * user's saved files, newest first, with a file-name search, the space bar
 * ("120 MB / 200 MB", red once full), uploads (a queue: each file on its own),
 * pick-to-attach (picker) or tick-to-delete (page). Every delete is confirmed;
 * a file in posts says so — the preview shows which references will be removed.
 */
export function MediaLibraryDialog({ open, onOpenChange, inline = false, postId = null, ensurePostId, part, placement, maxSelect = 4, sessionId, onAttached, refusePick: postRefusal, capFor, onPicked, allowVideoPick: allowVideos = false, videosOnly = false, audioOnly = false, create, refresh = 0 }: Props) {
  const allowVideoPick = allowVideos || videosOnly
  const intl = useIntl()
  const pickOnly = !!onPicked
  // The Media page's "Add as element" on a photo or video, an audio as a voice.
  const addAsElement = useAddAsElement("library")
  // A picker that takes photos only (a cover, an Element, a Change's photos): the chat takes videos too, never here.
  const imagesOnly = useCallback(
    (_picked: MediaAsset[], next: MediaAsset) => (next.media_type === "image"
      ? null
      : intl.formatMessage({ id: "media_library.images_only", defaultMessage: "Only images can be added here." })),
    [intl],
  )
  // A pick-only caller with its own rule (a YouTube cover: JPEG or PNG) keeps it; the chat's takes any file.
  const refusePick = pickOnly && !audioOnly ? (postRefusal ?? (allowVideoPick ? undefined : imagesOnly)) : postRefusal
  const view = useLibraryView(inline ? "page" : videosOnly ? "videos" : audioOnly ? "audio" : "picker")
  const accounts = useLibraryAccounts(open)
  const library = useMediaLibrary(open, view)
  const folders = useLibraryFolders(open)
  const folderCounts = useLibraryFolderCounts(open)
  const reloadCounts = folderCounts.reload
  // An account filter remembered from before a disconnect would match nothing, unseen: drop it.
  const { filters, setFilters } = view
  useEffect(() => {
    if (!accounts || filters.accountIds.every((id) => accounts.some((account) => account.id === id))) return
    setFilters({ ...filters, accountIds: filters.accountIds.filter((id) => accounts.some((account) => account.id === id)) })
  }, [accounts, filters, setFilters])
  // A picker can collect files across folders, so keep the picked metadata
  // with the selection instead of reading it back from the visible page.
  const [selected, setSelected] = useState<MediaAsset[]>([])
  const [checked, setChecked] = useState<MediaAsset[]>([])
  // Where a Shift+click ranges from (the page's ticks or the picker's picks).
  const [anchor, setAnchor] = useState<RangeAnchor>(NO_ANCHOR)
  const [creatingFolder, setCreatingFolder] = useState(false)
  const [renamingFolder, setRenamingFolder] = useState<MediaFolder | null>(null)
  const [deletingFolder, setDeletingFolder] = useState<MediaFolder | null>(null)
  const [attaching, setAttaching] = useState(false)
  const [preview, setPreview] = useState<MediaAsset | null>(null)
  const [renamingFile, setRenamingFile] = useState<MediaAsset | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const createFolderButton = useRef<HTMLButtonElement>(null)
  const nativeGhost = useRef<HTMLCanvasElement>(null)
  // The pick as of the last change, for upload callbacks; uploads the post had no room for.
  const selectedNow = useRef<MediaAsset[]>([])
  const leftOut = useRef(0)
  useEffect(() => { selectedNow.current = selected }, [selected])

  const { removeLocal, reload, setQuery } = library
  // The page's Generate image / video and a file's AI edits: each result a new file here.
  const aiWindows = useMediaAiWindows({
    enabled: inline,
    onGenerated: useCallback(() => {
      reload()
      reloadCounts()
    }, [reload, reloadCounts]),
    // The new file opens, first in the list beside the original.
    onFramed: useCallback((image: MediaAsset) => {
      reload()
      reloadCounts()
      setPreview(image)
    }, [reload, reloadCounts]),
  })
  // Running 1080p copies, first where their files will land: this folder or All files, when videos are shown.
  const pendingUpscales = inline && (view.filters.type === null || view.filters.type === "video")
    ? aiWindows.upscales.items.filter((u) => library.folderId === null || u.folderId === library.folderId)
    : []
  // A post made from the page: each tile's "in N posts" and the folder counts change.
  useEffect(() => {
    if (refresh === 0) return
    reload()
    reloadCounts()
  }, [refresh, reload, reloadCounts])
  const pickFiles = () => input.current?.click()
  const uploads = useLibraryUploads({
    // In the picker a new file is picked for the post while places are free.
    onUploaded: useCallback((asset: MediaAsset) => {
      if (inline) return
      const prev = selectedNow.current
      if (prev.some(({ id }) => id === asset.id)) return
      if (prev.length >= maxSelect || refusePick?.(prev, asset)) {
        leftOut.current += 1
        return
      }
      selectedNow.current = [...prev, asset]
      setSelected(selectedNow.current)
    }, [inline, maxSelect, refusePick]),
    onBatchDone: useCallback(() => {
      if (leftOut.current > 0) {
        toast.info(pickOnly
          ? intl.formatMessage(
            { id: "media_library.left_unpicked_chat", defaultMessage: "{count, plural, one {# uploaded file wasn't picked} other {# uploaded files weren't picked}}: this message has no room for more. They stay in your library." },
            { count: leftOut.current },
          )
          : intl.formatMessage(
            { id: "media_library.left_unpicked", defaultMessage: "{count, plural, one {# uploaded file wasn't picked} other {# uploaded files weren't picked}}: this post has no room for more. They stay in your library." },
            { count: leftOut.current },
          ))
        leftOut.current = 0
      }
      setQuery("")
      reload()
      reloadCounts()
    }, [intl, pickOnly, reload, reloadCounts, setQuery]),
  })
  const deletion = useLibraryDelete({
    onDeleted: useCallback((assets: MediaAsset[]) => {
      const ids = new Set(assets.map((asset) => asset.id))
      removeLocal(assets)
      reloadCounts()
      setSelected((prev) => prev.filter(({ id }) => !ids.has(id)))
      setChecked((prev) => prev.filter(({ id }) => !ids.has(id)))
      setPreview((prev) => (prev && ids.has(prev.id) ? null : prev))
    }, [removeLocal, reloadCounts]),
  })

  const toggle = (asset: MediaAsset) => {
    if (!selected.some(({ id }) => id === asset.id)) {
      const refusal = refusePick?.(maxSelect === 1 ? [] : selected, asset)
      if (refusal) {
        toast.error(refusal)
        return
      }
    }
    setSelected((prev) => {
      if (prev.some(({ id }) => id === asset.id)) return prev.filter(({ id }) => id !== asset.id)
      if (prev.length >= maxSelect) return maxSelect === 1 ? [asset] : prev
      return [...prev, asset]
    })
  }

  // Shift+click: the range from the anchor; Cmd/Ctrl+click: one tile, the anchor kept.
  const selectWith = (asset: MediaAsset, how: SelectHow) => {
    if (inline) {
      if (how === "toggle") {
        setChecked((prev) => prev.some(({ id }) => id === asset.id) ? prev.filter(({ id }) => id !== asset.id) : [...prev, asset])
        setAnchor(keepAnchor(anchor, asset.id))
        return
      }
      const ranged = selectRange(library.items, checked, anchor, asset)
      setChecked(ranged.selected)
      setAnchor(ranged.anchor)
      return
    }
    if (how === "toggle" || maxSelect === 1) {
      toggle(asset)
      setAnchor(how === "toggle" ? keepAnchor(anchor, asset.id) : anchorAt(asset.id))
      return
    }
    // A range in the picker adds what fits the post: the rest is named, never silently dropped.
    const ranged = selectRange(library.items, selected, anchor, asset, (picked, next) => {
      const rule = refusePick?.(picked, next)
      if (rule) return rule
      return picked.length >= maxSelect ? NO_ROOM : null
    })
    setSelected(ranged.selected)
    setAnchor(ranged.anchor)
    const rule = ranged.refused.find((reason): reason is string => typeof reason === "string")
    if (rule) toast.error(rule)
    const noRoom = ranged.refused.filter((reason) => reason === NO_ROOM).length
    if (noRoom) {
      toast.info(pickOnly
        ? intl.formatMessage(
          { id: "media_library.range_left_out_chat", defaultMessage: "{count, plural, one {# file wasn't picked} other {# files weren't picked}}: this message has no room for more." },
          { count: noRoom },
        )
        : intl.formatMessage(
          { id: "media_library.range_left_out", defaultMessage: "{count, plural, one {# file wasn't picked} other {# files weren't picked}}: this post has no room for more." },
          { count: noRoom },
        ))
    }
  }

  const clearChecked = () => {
    setChecked([])
    setAnchor(NO_ANCHOR)
  }

  const openFolder = (folderId: string | null) => {
    if (folderId !== library.folderId) {
      clearChecked()
      organization.endDrag()
    }
    library.openFolder(folderId)
  }

  // A deleted folder's files are in General now; whoever was inside it goes there too.
  const folderDeleted = (deleted: MediaFolder) => {
    const tree = folderTree(folders.entries, deleted.id)
    folders.removeLocal(tree)
    reloadCounts()
    setDeletingFolder(null)
    if (library.folderId !== null && tree.has(library.folderId)) openFolder(null)
    else library.reload()
    toast.success(intl.formatMessage(
      { id: "media_library.folder_deleted", defaultMessage: "{name} deleted. Its files are in {root}." },
      { name: deleted.name, root: intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" }) },
    ))
  }
  // The chat's picker only picks: managing folders is the page's and the post picker's.
  const folderEdits = pickOnly ? {} : { onRenameFolder: setRenamingFolder, onDeleteFolder: setDeletingFolder }

  const close = (next: boolean) => {
    if (!next) {
      setSelected([])
      setAnchor(NO_ANCHOR)
    }
    onOpenChange?.(next)
  }

  const attach = async () => {
    if (onPicked) {
      onPicked(selected)
      close(false)
      return
    }
    setAttaching(true)
    const attached: AttachedMedia[] = []
    const attachedIds: string[] = []
    try {
      // The draft is made only now, when a file is really attached: opening
      // the library and leaving it must not leave an empty draft behind.
      const target = postId ?? (await ensurePostId?.()) ?? null
      if (!target) return
      for (const { id } of selected) {
        attached.push(await attachFromLibrary(target, id, { part, placement, sessionId }))
        attachedIds.push(id)
      }
      onAttached?.(attached)
      close(false)
    } catch (err) {
      // What made it is on the post: drop it from the pick so a retry adds only the rest.
      // The dialog stays open, so re-read the list: each tile's "in N posts" now counts this post.
      if (attached.length) {
        onAttached?.(attached)
        setSelected((prev) => prev.filter(({ id }) => !attachedIds.includes(id)))
        library.reload()
      }
      toast.error(intl.formatMessage({ id: "media_library.attach_failed", defaultMessage: "Couldn't add that file" }), {
        description: apiErrorText(err, intl),
      })
      throw err
    } finally {
      setAttaching(false)
    }
  }

  const usage = library.usage
  // A room or auto-delete change may have removed files.
  const libraryChanged = () => {
    library.reload()
    reloadCounts()
  }
  const folder = folders.entries.find(({ folder }) => folder.id === library.folderId)?.folder
  const generalOnly = folders.ready && folders.entries.length === 0
  // A name search looks in the open folder alone: once there are folders, the field and an empty result name it.
  const searchedIn = folders.entries.length > 0
    ? folder?.name ?? intl.formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
    : undefined
  const searchLabel = searchedIn
    ? intl.formatMessage({ id: "media_library.search_in", defaultMessage: "Search in {folder}" }, { folder: searchedIn })
    : intl.formatMessage({ id: "media_library.search", defaultMessage: "Search by file name" })
  const checkedIds = new Set(checked.map(({ id }) => id))
  const pickedIds = selected.map(({ id }) => id)
  // A manual order exists only for Newest with nothing filtered out.
  const ownOrder = view.sort === "newest" && !view.filtered
  const organization = useLibraryOrganization({
    library, inline, checkedIds, ownOrder,
    hasFolderDestination: folders.entries.length > 0 || library.folderId !== null,
    onMoved: (ids) => {
      reloadCounts()
      setChecked((prev) => prev.filter(({ id }) => !ids.has(id)))
      setPreview((prev) => (prev && ids.has(prev.id) ? null : prev))
    },
  })
  const deleteSelectedLabel = intl.formatMessage({ id: "media_library.delete_selected", defaultMessage: "Delete selected ({count})" }, { count: checked.length })
  const clearSelectionLabel = intl.formatMessage({ id: "media_library.clear_selection", defaultMessage: "Clear selection" })
  const Container = inline ? "section" : DialogContent
  // Over its room the library takes no new file: the button says so instead of failing per file.
  const uploadsPaused = usage?.over_limit === true
  const content = (
        <Container className={cn("flex min-w-0 flex-col gap-4", inline ? "w-full px-4 py-6 md:pl-[var(--side-panel-inset,1rem)]" : "h-[92dvh] max-h-[92dvh] sm:max-w-5xl md:h-[min(832px,94vh)] md:max-h-[94vh] short:h-[97dvh] short:max-h-[97dvh] short:gap-2 short:py-3")}
          data-testid={inline ? "media-library-page" : "media-library-dialog"}
          onDragOver={inline ? organization.trackDrag : undefined} onDragLeave={inline ? organization.leavePage : undefined}
          onDragEnd={inline ? organization.endDrag : undefined}>
          {inline && <canvas ref={nativeGhost} width={1} height={1} aria-hidden
            className="pointer-events-none fixed top-0 left-0 size-px" data-testid="library-native-ghost" />}
          {organization.dragPreview && <MediaDragPreview {...organization.dragPreview} size={LIBRARY_DRAG_PREVIEW_SIZE} />}
          {/* The standalone page's title is in the shell bar. The picker keeps its own heading. */}
          {!inline && (
            <DialogHeader className="short:flex-row short:items-baseline short:gap-3">
              <DialogTitle>{intl.formatMessage({ id: "media_library.title", defaultMessage: "Media library" })}</DialogTitle>
              <DialogDescription className="text-sm text-dim">
                {intl.formatMessage({ id: "media_library.subtitle", defaultMessage: "Files you uploaded, ready to reuse" })}
              </DialogDescription>
            </DialogHeader>
          )}

          {usage && <LibrarySpacePanel usage={usage} inline={inline} onChanged={libraryChanged} />}

          <div className={cn("flex flex-wrap items-center gap-2", inline && "@container/toolbar")} data-testid="library-toolbar">
            <input ref={input} type="file" multiple accept={videosOnly ? ALLOWED_VIDEO_TYPES.join(",") : audioOnly ? ALLOWED_AUDIO_TYPES.join(",") : pickOnly ? (allowVideoPick ? CHAT_TYPES : ALLOWED_IMAGE_TYPES).join(",") : ALL_ACCEPT} className="hidden" data-testid="library-file-input"
              onChange={(event) => {
                const files = Array.from(event.target.files ?? [])
                event.target.value = ""
                if (files.length) uploads.add(files, library.folderId)
              }} />
            {/* The page's three ways to add a file: one even row on a phone, a row of their own on a narrow page, and on a
                wide one (where all fits) in line with the search and its tools. */}
            <div className={inline ? "grid w-full grid-cols-3 gap-2 sm:flex @min-[58rem]/toolbar:contents" : "contents"}>
            <Button variant="accent" size={inline ? "default" : "sm"} className={cn("rounded-[11px]", inline && PHONE_ADD_BUTTON)} onClick={pickFiles}
              disabled={uploadsPaused} aria-describedby={uploadsPaused ? "library-uploads-paused" : undefined}>
              {uploads.busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Upload className="size-4" aria-hidden />}
              {intl.formatMessage({ id: "media_library.upload", defaultMessage: "Upload files" })}
            </Button>
            {inline && (
              <Button variant="outline" className={cn("rounded-[11px]", PHONE_ADD_BUTTON)} data-testid="library-generate-image"
                disabled={uploadsPaused} aria-describedby={uploadsPaused ? "library-uploads-paused" : undefined}
                onClick={() => void aiWindows.generateImage(checked)}>
                <RiImageAiLine className="size-4" aria-hidden />
                {intl.formatMessage({ id: "media_library.generate_image", defaultMessage: "Generate image" })}
              </Button>
            )}
            {inline && (
              <Button variant="outline" className={cn("rounded-[11px]", PHONE_ADD_BUTTON)} data-testid="library-generate-video"
                disabled={uploadsPaused} aria-describedby={uploadsPaused ? "library-uploads-paused" : undefined}
                onClick={() => aiWindows.generateVideo(checked)}>
                <RiVideoAiLine className="size-4" aria-hidden />
                {intl.formatMessage({ id: "media_library.generate_video", defaultMessage: "Generate video" })}
              </Button>
            )}
            </div>
            <div className={cn("relative min-w-0 sm:min-w-44 sm:flex-1 sm:basis-0", inline ? "flex-1" : "order-last basis-full sm:order-none")}>
              <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-dim" aria-hidden />
              <Input
                value={library.query}
                onChange={(e) => library.setQuery(e.target.value)}
                placeholder={searchLabel}
                aria-label={searchLabel}
                aria-describedby={inline && organization.reorderHint ? "library-reorder-hint" : undefined}
                className={cn("rounded-[11px] pl-9 text-ellipsis", !inline && "h-8")}
                maxLength={120}
              />
            </div>
            <LibraryFiltersButton view={view} accounts={accounts ?? []} compact={!inline} />
            <LibrarySortMenu view={view} compact={!inline} />
            {inline && usage && <MediaSettingsButton onChanged={libraryChanged} className="rounded-[11px] bg-transparent shadow-none" />}
          </div>
          <LibraryActiveFilters view={view} accounts={accounts ?? []} />
          {inline && organization.reorderHint && <p id="library-reorder-hint" className="-mt-2 text-xs text-dim">
            {organization.reorderHint === "search"
              ? intl.formatMessage({ id: "media_library.reorder_search_hint", defaultMessage: "Clear search to reorder files." })
              : intl.formatMessage({ id: "media_library.reorder_view_hint", defaultMessage: "Sort by Newest with no filters to reorder files." })}
          </p>}
          {uploadsPaused && (
            <p id="library-uploads-paused" className="-mt-2 text-sm text-dim" data-testid="library-uploads-paused">
              {intl.formatMessage({ id: "media_library.uploads_paused", defaultMessage: "Uploads are paused until your library fits." })}
            </p>
          )}
          <LibraryUploadQueue items={uploads.items} busy={uploads.busy} onRetry={uploads.retry} onRemove={uploads.remove} onCancel={uploads.cancel} onCancelQueued={uploads.cancelQueued} onClear={uploads.clearFinished} />
          {!!folders.error && (
            <p className="flex flex-wrap items-center gap-2 text-sm text-dim" role="alert">
              {intl.formatMessage({ id: "media_library.folders_load_failed", defaultMessage: "Couldn't load your folders." })}
              <Button variant="outline" size="sm" onClick={folders.reload}>
                {intl.formatMessage({ id: "media_library.retry", defaultMessage: "Try again" })}
              </Button>
            </p>
          )}
          {!!library.error && !library.loading && (library.items.length > 0 || pendingUpscales.length > 0) && <LibraryLoadFailed library={library} />}

          {inline && library.folderId !== null && <LibraryBreadcrumb entries={folders.entries} activeId={library.folderId} onOpen={openFolder} />}

          {/* The page's folders are its side panel (MediaFoldersPanel); the picker keeps its folder column. */}
          <div className={cn(
            "grid min-h-0 flex-1 items-start gap-3",
            !inline && "grid-rows-[auto_minmax(0,1fr)] sm:grid-cols-[minmax(0,10rem)_minmax(0,1fr)] sm:grid-rows-1",
          )}>
            {!inline && <LibraryFolderNav entries={folders.entries} activeId={library.folderId} counts={folderCounts.counts}
              onOpen={openFolder} dropTarget={organization.dropFolder} {...folderEdits}
              onDropAssets={organization.canMoveToFolder ? organization.dropOnFolder : undefined} />}
            <div className="min-h-0 min-w-0 max-h-full overflow-y-auto">
              {library.items.length === 0 && pendingUpscales.length === 0 && (library.error || !library.loading) ? (
                <LibraryGridEmpty library={library} view={view} generalOnly={generalOnly} searchedIn={searchedIn} uploadsPaused={uploadsPaused}
                  onUpload={pickFiles} />
              ) : (
                <ul
                  // The page and the picker, as big as the Skills window, take their width in more
                  // columns of the same size, never wider tiles.
                  className={cn("grid grid-cols-2 gap-2.5", inline
                    ? "sm:grid-cols-[repeat(auto-fill,minmax(200px,1fr))]"
                    : "sm:grid-cols-[repeat(auto-fill,minmax(170px,1fr))]")} data-testid="media-library-grid">
                  {pendingUpscales.map((u) => (
                    <UpscalePendingTile key={u.id} upscale={u} onDismiss={() => aiWindows.upscales.dismiss(u.id)} />
                  ))}
                  {library.items.map((asset) => (
                    <MediaTile
                      key={asset.id}
                      asset={asset}
                      selected={!inline && pickedIds.includes(asset.id)}
                      unavailable={!inline && asset.media_type === "audio" && !pickedIds.includes(asset.id) && !!refusePick?.([], asset)}
                      order={pickedIds.indexOf(asset.id) + 1}
                      checked={inline ? checkedIds.has(asset.id) : undefined}
                      selecting={inline && checked.length > 0}
                      onCheck={inline ? (next) => {
                        setChecked((prev) => next ? [...prev, asset] : prev.filter(({ id }) => id !== asset.id))
                        setAnchor(anchorAt(asset.id))
                      } : undefined}
                      onSelectWith={(how) => selectWith(asset, how)}
                      deleting={deletion.busy.has(asset.id)}
                      deleteFailed={deletion.failed.has(asset.id)}
                      onToggle={() => {
                        if (inline) {
                          setPreview(asset)
                          return
                        }
                        toggle(asset)
                        setAnchor(anchorAt(asset.id))
                      }}
                      // The chat's picker only picks: managing the library is its page's.
                      onDelete={pickOnly ? undefined : () => deletion.request([asset])}
                      onRename={inline ? () => setRenamingFile(asset) : undefined}
                      onPutOnBackground={inline ? () => aiWindows.handlers.putOnBackground?.(asset) : undefined}
                      onRetryDelete={() => void deletion.retry(asset).catch(() => undefined)}
                      onDragStart={organization.canDrag ? (event) => {
                        if (nativeGhost.current) event.dataTransfer.setDragImage(nativeGhost.current, 0, 0)
                        organization.startDrag(event, asset)
                      } : undefined}
                      dropPlacement={organization.insertion?.id === asset.id ? organization.insertion.placement : undefined}
                      dragging={organization.draggedIds.has(asset.id)}
                      linkPosts={inline}
                      create={inline && create ? {
                        canCreatePost: create.canCreatePost,
                        onCreatePost: () => create.createPost([asset], "tile"),
                        onCreateInStudio: () => create.createInStudio([asset], "tile"),
                        onAddAsElement: () => void addAsElement.start({ asset }),
                      } : undefined}
                      onDragOver={organization.canReorder ? (event) => organization.dragOverTile(event, asset.id) : undefined}
                      onDrop={organization.canReorder ? (event) => organization.dropOnTile(event, asset.id) : undefined}
                    />
                  ))}
                </ul>
              )}
              {library.loading && (
                <div className="flex justify-center py-3 text-dim">
                  <Loader2 className="size-5 animate-spin" aria-label={intl.formatMessage({ id: "media_library.loading", defaultMessage: "Loading" })} />
                </div>
              )}
              {library.hasMore && !library.loading && (
                <div className="flex justify-center pt-3">
                  <Button variant="outline" size="sm" onClick={library.loadMore}>
                    {intl.formatMessage({ id: "media_library.load_more", defaultMessage: "Show more" })}
                  </Button>
                </div>
              )}
            </div>
          </div>

          {!inline && <DialogFooter className="items-center gap-2 sm:justify-between">
            <span className="text-sm text-dim" aria-live="polite">
              {intl.formatMessage(
                { id: "media_library.selected", defaultMessage: "{count, plural, =0 {Pick up to {max}} other {# of {max} picked}}" },
                { count: selected.length, max: capFor ? Math.max(1, selected.length, Math.min(maxSelect, capFor(selected))) : maxSelect },
              )}
            </span>
            <Button onClick={() => void attach().catch(() => undefined)} disabled={!selected.length || attaching}>
              {attaching && <Loader2 className="size-4 animate-spin" aria-hidden />}
              {intl.formatMessage(
                { id: "media_library.add", defaultMessage: "{count, plural, =0 {Add} one {Add # file} other {Add # files}}" },
                { count: selected.length },
              )}
            </Button>
          </DialogFooter>}
          {/* Under the grid, so the first tick moves no tile; it stays at the bottom of the screen while the page scrolls. */}
          {inline && checked.length > 0 && <LibrarySelectionBar>
            {create && <MediaCreateMenu variant="bar" count={checked.length} canCreatePost={create.canCreatePost}
              disabled={create.isPreparingPost}
              onCreatePost={() => create.createPost(checked, "bar")} onCreateInStudio={() => create.createInStudio(checked, "bar")} />}
            <LibraryMoveMenu entries={folders.entries} activeId={library.folderId} count={checked.length}
              busy={organization.busy || library.loading} onMove={(id, name) => organization.move([...checkedIds], id, name)}
              onMoveEarlier={organization.moveEarlier} onMoveLater={organization.moveLater} />
            {/* A phone has room for the icons only: one row. */}
            <Button variant="danger" disabled={organization.busy} aria-label={deleteSelectedLabel} onClick={() => deletion.request(checked)}>
              <Trash2 className="size-4" aria-hidden />
              <span className="max-sm:hidden">{deleteSelectedLabel}</span>
            </Button>
            <Button variant="ghost" className="xl:has-[>svg]:px-5" aria-label={clearSelectionLabel} onClick={clearChecked}>
              <X className="size-4 xl:hidden" aria-hidden />
              <span className="max-xl:hidden">{clearSelectionLabel}</span>
            </Button>
          </LibrarySelectionBar>}
        </Container>
  )
  return (
    <>
      {inline ? (
        <MediaFoldersPanel entries={folders.entries} activeId={library.folderId} onOpen={openFolder}
          dropTarget={organization.dropFolder}
          onDropAssets={organization.canMoveToFolder ? organization.dropOnFolder : undefined}
          onDragOver={organization.trackDrag}
          onCreateFolder={() => setCreatingFolder(true)} createFolderRef={createFolderButton}
          createFolderDisabled={!folders.ready} folderDialogOpen={creatingFolder || !!renamingFolder || !!deletingFolder}
          counts={folderCounts.counts} {...folderEdits}>
          {content}
        </MediaFoldersPanel>
      ) : <Dialog open={open} onOpenChange={close}>{content}</Dialog>}
      {creatingFolder && <LibraryCreateFolderDialog parentId={library.folderId} parentName={folder?.name}
        onClose={() => setCreatingFolder(false)}
        restoreFocus={() => createFolderButton.current?.focus()}
        onSaved={(created) => { folders.addLocal(created); openFolder(created.id) }} />}
      {renamingFolder && <LibraryCreateFolderDialog parentId={renamingFolder.parent_id} renaming={renamingFolder}
        onClose={() => setRenamingFolder(null)} restoreFocus={() => undefined} onSaved={folders.addLocal} />}
      <LibraryDeleteFolderDialog folder={deletingFolder} onCancel={() => setDeletingFolder(null)} onDeleted={folderDeleted}
        tree={deletingFolder ? folderTree(folders.entries, deletingFolder.id) : null} />
      <MediaPreviewDialog
        asset={preview}
        onClose={() => setPreview(null)}
        onChanged={(asset) => {
          library.replaceLocal(asset)
          setPreview(asset)
        }}
        onDelete={(asset) => deletion.request([asset])}
        onRename={setRenamingFile}
        onAdded={() => { reload(); reloadCounts() }}
        create={inline && create ? {
          canCreatePost: create.canCreatePost,
          onCreatePost: (asset) => { setPreview(null); create.createPost([asset], "preview") },
          onCreateInStudio: (asset) => { setPreview(null); create.createInStudio([asset], "preview") },
          onAddAsElement: (asset) => { setPreview(null); void addAsElement.start({ asset }) },
        } : undefined}
        ai={inline ? {
          putOnBackground: (asset) => { setPreview(null); aiWindows.handlers.putOnBackground?.(asset) },
          editImage: (asset) => { setPreview(null); aiWindows.handlers.editImage(asset) },
          animate: (asset) => { setPreview(null); aiWindows.handlers.animate(asset) },
          editVideo: (asset, made) => { setPreview(null); aiWindows.handlers.editVideo(asset, made) },
          likeVideo: (asset) => { setPreview(null); aiWindows.handlers.likeVideo(asset) },
          upscale: (asset) => { setPreview(null); aiWindows.handlers.upscale?.(asset) },
          change: (asset) => { setPreview(null); aiWindows.handlers.change?.(asset) },
          continueVideo: (asset) => { setPreview(null); aiWindows.handlers.continueVideo?.(asset) },
        } : undefined}
      />
      {renamingFile && <RenameFileDialog key={renamingFile.id} asset={renamingFile} onClose={() => setRenamingFile(null)}
        onRenamed={(asset) => {
          library.replaceLocal(asset)
          setPreview((open) => (open?.id === asset.id ? asset : open))
        }} />}
      {inline && create && addAsElement.dialog}
      <LibraryDeleteDialog
        ask={deletion.ask}
        busy={deletion.ask !== null && deletion.ask.assets.some((asset) => deletion.busy.has(asset.id))}
        onCancel={deletion.cancel}
        onConfirm={(held) => void deletion.confirm(held).catch(() => undefined)}
      />
      {inline && aiWindows.dialogs}
    </>
  )
}

