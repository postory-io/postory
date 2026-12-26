"use client"

import { useCallback, useEffect, useId, useRef, useState } from "react"
import { Folder, Images, Loader2, RotateCw, Upload } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { SegmentGroup } from "@/components/chat/composer/settings"
import { SearchField } from "@/components/chat/composer/settings/SearchField"
import { ALL_CATEGORIES, filterElements, type CategoryFilter } from "@/components/elements/ElementFilters"
import { categoryCopy } from "@/components/elements/elementCategories"
import { ElementsIcon } from "@/components/layout/app-nav"
import { LibraryGridEmpty, LibraryLoadFailed } from "@/components/media/LibraryGridEmpty"
import { LibraryUploadQueue } from "@/components/media/LibraryUploadQueue"
import { useLibraryFolders } from "@/components/media/useLibraryFolders"
import { useLibraryUploads } from "@/components/media/useLibraryUploads"
import type { LibraryView } from "@/components/media/useLibraryView"
import { useAiImageGeneration } from "@/components/media/useAiImageGeneration"
import { useMediaLibrary } from "@/components/media/useMediaLibrary"
import { Button } from "@/components/ui/button"
import { EmptyState } from "@/components/ui/empty-state"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { useElements } from "@/hooks/useElements"
import { ALLOWED_IMAGE_TYPES } from "@/lib/mediaTypes"
import { reportClientError } from "@/lib/reportClientError"
import { cn } from "@/lib/utils"
import { ApiError } from "@/services/api"
import { BACKDROP_PRESETS, backdropPresetUrl, type BackdropPreset } from "@/services/backdrops"
import { NO_FILTERS, type MediaAsset } from "@/services/mediaLibrary"
import { ELEMENT_CATEGORIES, ELEMENT_NAME_MAX, type Element } from "@/types/elements"

import { TOUCH_SEGMENTS, type BackdropChoice } from "./backdropChoice"
import { BackdropGenerate, type MadeBackground } from "./BackdropGenerate"
import { BackdropGrid, BackdropGridLoading, type BackdropTile } from "./BackdropGrid"

type BackdropTab = "elements" | "media"

const ROOT = "root"
const ignore = () => undefined
/** The library's images, newest first; its other filters are the Media page's. */
const IMAGES: LibraryView = {
  filters: { ...NO_FILTERS, type: "image" }, sort: "newest", setFilters: ignore, setSort: ignore, clearFilters: ignore, filtered: false, activeCount: 0,
}

const elementTiles = (items: Element[]): BackdropTile[] => items.flatMap((item) => item.images.flatMap((file) =>
  file.available && file.url && file.mediaType !== "video" && file.mediaType !== "audio"
    ? [{ ref: file.assetId, url: file.url, width: file.width, height: file.height, kind: "element" as const, name: item.name }]
    : []))

/** An element's name from its file's: "brand-purple_mesh.png" is "brand purple mesh". */
const brandName = (fileName: string) =>
  fileName.replace(/\.[^.]+$/, "").replace(/[-_\s]+/g, " ").trim().slice(0, ELEMENT_NAME_MAX) || "Background"

const mediaTile = (asset: MediaAsset, kind: "media" | "upload" | "element" = "media"): BackdropTile =>
  ({ ref: asset.id, url: asset.url, width: asset.width, height: asset.height, kind, name: asset.file_name })

/** Where the background comes from: Elements (on Brand, the ready-made ones under the user's own) or Media with its folders. */
export function BackdropPicker({ chosen, onChoose, start, tabsRef }: {
  chosen: string | null
  onChoose: (choice: BackdropChoice) => void
  /** The background the image is on: its tab opens; none, or only the last one used: Elements, on Brand. */
  start: BackdropChoice | null
  /** The tabs: where the focus goes when what held it is gone. */
  tabsRef: React.RefObject<HTMLDivElement | null>
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  const labelId = useId()
  const input = useRef<HTMLInputElement>(null)
  const [picked, setTab] = useState<BackdropTab | null>(null)
  const elements = useElements()
  const own = start?.kind === "kept" ? start : null
  const startElement = own && elements.items.find((item) => item.images.some((file) => file.assetId === own.ref))
  // An Element's image opens on its category; one that is no Element's lies in Media.
  const startTab: BackdropTab = own && !own.ref.startsWith("preset:") && elements.loaded && !startElement ? "media" : "elements"
  const tab = picked ?? startTab
  // Read once Media is opened, then kept: coming back to the tab keeps its folder and its place.
  const [mediaOpened, setMediaOpened] = useState(false)
  const media = mediaOpened || tab === "media"
  const library = useMediaLibrary(media, IMAGES)
  const folders = useLibraryFolders(media)
  const searchedIn = folders.entries.length > 0
    ? folders.entries.find(({ folder }) => folder.id === library.folderId)?.folder.name
      ?? formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })
    : undefined
  const { openFolder, reload, setQuery } = library

  const focusTab = useCallback(() => {
    requestAnimationFrame(() => tabsRef.current?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')?.focus())
  }, [tabsRef])
  const open = useCallback((next: BackdropTab) => {
    if (next === "media") setMediaOpened(true)
    setTab(next)
  }, [])

  // The file was picked on Brand: it becomes a brand element, there the next time too.
  const forBrand = useRef(false)
  const { items: elementItems, create: createElement } = elements
  const keepAsBrand = useCallback(async (assetId: string, name: string): Promise<boolean> => {
    if (elementItems.some((item) => item.category === "brand" && item.images.some((file) => file.assetId === assetId))) return true
    try {
      await createElement({ name: brandName(name), text: "", category: "brand", assetIds: [assetId] })
      return true
    } catch (err) {
      // No room for one more element: the file is in Media all the same.
      if (!(err instanceof ApiError)) reportClientError("keep a background as a brand element", err)
      return false
    }
  }, [createElement, elementItems])
  const uploads = useLibraryUploads({
    // The new file is the choice, shown where it lies: on Brand, else in Media.
    onUploaded: useCallback((asset: MediaAsset) => {
      const brand = forBrand.current
      onChoose(mediaTile(asset, brand ? "element" : "upload"))
      const showInMedia = () => {
        open("media")
        setQuery("")
        openFolder(asset.folder_id ?? null)
      }
      if (!brand) showInMedia()
      else void keepAsBrand(asset.id, asset.file_name).then((kept) => { if (!kept) showInMedia() })
      focusTab()
    }, [focusTab, keepAsBrand, onChoose, open, openFolder, setQuery]),
    onBatchDone: reload,
  })
  // One that made it is chosen in the grid already: nothing left to say about it.
  const going = uploads.items.filter(({ status }) => status !== "done")
  const pickFile = (brand = false) => {
    forBrand.current = brand
    input.current?.click()
  }
  // Made by AI: a file in Media, kept and chosen as an uploaded one is.
  const useMade = useCallback((made: MadeBackground) => {
    onChoose({ ref: made.id, url: made.url, kind: "generated" })
    void keepAsBrand(made.id, made.words).then((kept) => {
      if (kept) return
      reload()
      open("media")
    })
  }, [keepAsBrand, onChoose, open, reload])

  return (
    <section aria-labelledby={labelId} data-testid="backdrop-picker"
      // Never shorter than its rows and one row of tiles: on a low screen the column scrolls, nothing overlaps.
      className={cn("flex min-w-0 flex-1 flex-col gap-2 max-lg:flex-none", going.length ? "lg:min-h-[20rem] lg:pointer-coarse:min-h-[28rem]" : "lg:min-h-[15.25rem] lg:pointer-coarse:min-h-[23rem]")}>
      <h3 id={labelId} className="shrink-0 text-[13px] leading-[18px] font-normal text-faint">
        {formatMessage({ id: "backdrop.background", defaultMessage: "Background" })}
      </h3>
      <input ref={input} type="file" accept={ALLOWED_IMAGE_TYPES.join(",")} className="hidden" data-testid="backdrop-file"
        onChange={(event) => {
          const files = Array.from(event.target.files ?? [])
          event.target.value = ""
          // A file dialog can be told to show every file.
          if (files.some((file) => !ALLOWED_IMAGE_TYPES.includes(file.type))) {
            toast.error(formatMessage({ id: "media_library.images_only", defaultMessage: "Only images can be added here." }))
          } else if (files.length) {
            uploads.add(files, forBrand.current ? null : library.folderId)
          }
        }} />
      <div ref={tabsRef} className="shrink-0">
        <SegmentGroup
          aria-label={formatMessage({ id: "backdrop.source", defaultMessage: "Where the background comes from" })}
          options={[
            { value: "elements", label: formatMessage({ id: "settings.tabs.elements", defaultMessage: "Elements" }) },
            { value: "media", label: formatMessage({ id: "backdrop.tab.media", defaultMessage: "Media" }) },
          ]}
          value={tab}
          onChange={(next) => open(next as BackdropTab)}
          className={TOUCH_SEGMENTS}
          data-testid="backdrop-tabs"
        />
      </div>
      <div className="shrink-0 empty:hidden">
        <LibraryUploadQueue items={going} busy={uploads.busy} onRetry={uploads.retry} onRemove={uploads.remove}
          onCancel={uploads.cancel} onCancelQueued={uploads.cancelQueued} onClear={uploads.clearFinished} />
      </div>
      {tab === "elements" ? (
        <ElementBackgrounds elements={elements} startCategory={startElement?.category ?? "brand"} chosen={chosen} onChoose={onChoose} onUpload={() => pickFile(true)} uploading={uploads.busy} onMade={useMade} />
      ) : (
        <>
          <div className="flex shrink-0 gap-2">
            {folders.entries.length > 0 && (
              <Select value={library.folderId ?? ROOT} onValueChange={(id) => openFolder(id === ROOT ? null : id)}>
                <SelectTrigger className="min-w-0 flex-1 px-3 data-[size=default]:h-9 max-md:data-[size=default]:h-11" data-testid="backdrop-folder"
                  aria-label={formatMessage({ id: "media_library.folders", defaultMessage: "Folders" })}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ROOT}>
                    <Images className="size-4" aria-hidden />
                    {formatMessage({ id: "media_library.folder_root", defaultMessage: "General" })}
                  </SelectItem>
                  {folders.entries.map(({ folder, depth }) => (
                    <SelectItem key={folder.id} value={folder.id} style={{ paddingInlineStart: 8 + Math.min(depth, 5) * 10 }}>
                      <Folder className="size-4" aria-hidden />
                      {folder.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
            <div className="min-w-0 flex-1">
              <SearchField value={library.query} onChange={library.setQuery} data-testid="backdrop-search"
                label={searchedIn
                  ? formatMessage({ id: "media_library.search_in", defaultMessage: "Search in {folder}" }, { folder: searchedIn })
                  : formatMessage({ id: "backdrop.search", defaultMessage: "Search" })} />
            </div>
            {/* aria-disabled while a file goes up: the button keeps the focus. */}
            <Button type="button" variant="outline" size="sm" className="h-9 max-md:h-11" onClick={() => { if (!uploads.busy) pickFile() }}
              aria-disabled={uploads.busy} data-testid="backdrop-upload">
              {uploads.busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Upload className="size-4" aria-hidden />}
              {formatMessage({ id: "backdrop.upload", defaultMessage: "Upload" })}
            </Button>
          </div>
          {!!library.error && !library.loading && library.items.length > 0 && <LibraryLoadFailed library={library} />}
          <Scroller>
            {library.items.length > 0 ? (
              <>
                <BackdropGrid tiles={library.items.map((asset) => mediaTile(asset))} chosen={chosen} onChoose={onChoose}
                  label={formatMessage({ id: "backdrop.grid", defaultMessage: "Backgrounds" })} />
                {library.hasMore && (
                  <div className="flex justify-center py-2">
                    <Button type="button" variant="outline" size="sm" className="max-md:h-11" onClick={() => { if (!library.loading) library.loadMore() }} aria-disabled={library.loading}>
                      {library.loading && <Loader2 className="size-4 animate-spin" aria-hidden />}
                      {formatMessage({ id: "media_library.load_more", defaultMessage: "Show more" })}
                    </Button>
                  </div>
                )}
              </>
            ) : library.loading ? <BackdropGridLoading /> : (
              <div className="px-1 [&>div>div]:py-5 [@media(max-height:810px)]:[&>div>div]:py-2 [@media(max-height:810px)]:[&>div>div>div:first-child]:hidden">
                <LibraryGridEmpty library={library} view={IMAGES} generalOnly={folders.ready && folders.entries.length === 0} searchedIn={searchedIn}
                  uploadsPaused={library.usage?.over_limit === true} onUpload={() => pickFile()} />
              </div>
            )}
          </Scroller>
        </>
      )}
    </section>
  )
}

/** An empty state in the picker's place; on a low screen without its icon, so its buttons stay in sight. */
const EMPTY = cn(
  "mx-1 w-auto shadow-none [&>div]:px-4 [&>div]:py-5",
  "[@media(max-height:810px)]:[&>div]:py-2 [@media(max-height:810px)]:[&_h2]:mt-0 [@media(max-height:810px)]:[&>div>div:first-child]:hidden [@media(max-height:810px)]:[&>div>div:last-child]:mt-3",
)

/** The grid's own scroll beside the preview; on a narrow window it is a short box in the window's scroll. */
function Scroller({ children }: { children: React.ReactNode }) {
  return <div className="-mx-1 min-h-32 flex-1 overflow-y-auto overscroll-contain max-lg:max-h-[22rem] max-lg:flex-none">{children}</div>
}

function ElementBackgrounds({ elements, startCategory, chosen, onChoose, onUpload, uploading, onMade }: {
  elements: ReturnType<typeof useElements>
  startCategory: CategoryFilter
  chosen: string | null
  onChoose: (choice: BackdropChoice) => void
  onUpload: () => void
  uploading: boolean
  onMade: (made: MadeBackground) => void
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  const { items, isLoading, failed, refresh } = elements
  const [picked, setCategory] = useState<CategoryFilter | null>(null)
  const category = picked ?? startCategory
  const group = useRef<HTMLDivElement>(null)
  const brand = category === "brand"
  const ai = useAiImageGeneration(true)
  const askedRef = useRef("")
  const handedRef = useRef<string | null>(null)
  const [generating, setGenerating] = useState(false)
  const canGenerate = !!ai.models?.models.length
  const tiles = elementTiles(filterElements(items, category, ""))
  // Brand always; another category only while it holds an image (a voice or a text has none).
  const categories = ELEMENT_CATEGORIES.filter((value) => value === "brand" || elementTiles(filterElements(items, value, "")).length > 0)

  // The chosen tab stands in view when the row is wider than its place.
  useEffect(() => {
    group.current?.querySelector('[aria-checked="true"]')?.scrollIntoView?.({ block: "nearest", inline: "nearest" })
  }, [category, categories.length])

  return (
    <>
      <div ref={group} className="shrink-0 overflow-x-auto">
        <div className="w-max min-w-full">
          <SegmentGroup
            aria-label={formatMessage({ id: "elements.gallery.category", defaultMessage: "Category" })}
            // Each tab at least its word, sharing the spare room, as in the Elements gallery.
            className={cn("grid-flow-col auto-cols-auto grid-cols-none [&>button]:px-2.5", TOUCH_SEGMENTS)}
            columns={1}
            options={[
              { value: ALL_CATEGORIES, label: formatMessage({ id: "elements.gallery.all", defaultMessage: "All" }) },
              ...categories.map((value) => ({ value, label: categoryCopy(intl, value).label })),
            ]}
            value={category}
            onChange={(next) => setCategory(next as CategoryFilter)}
            data-testid="backdrop-categories"
          />
        </div>
      </div>
      <Scroller>
        {isLoading ? <BackdropGridLoading /> : failed ? (
          <EmptyState size="compact" icon={ElementsIcon} className={EMPTY} data-testid="backdrop-elements-failed"
            title={formatMessage({ id: "elements.load_failed", defaultMessage: "Couldn’t load your elements" })}
            action={(
              <Button type="button" variant="outline" size="sm" onClick={() => void refresh()}>
                <RotateCw className="size-4" aria-hidden />
                {formatMessage({ id: "elements.retry", defaultMessage: "Retry" })}
              </Button>
            )} />
        ) : (
          <>
            {brand && (
              <div className="flex flex-col gap-2 px-1 pb-1">
                <p className="text-[13px] leading-[18px] text-pretty text-dim" data-testid="backdrop-own-hint">
                  {canGenerate
                    ? formatMessage({ id: "backdrop.own_hint", defaultMessage: "Upload your own background or generate one with AI. It stays here for next time." })
                    : formatMessage({ id: "backdrop.own_hint_upload", defaultMessage: "Upload your own background. It stays here for next time." })}
                </p>
                {generating && canGenerate && <BackdropGenerate ai={ai} askedRef={askedRef} handedRef={handedRef} onMade={onMade} />}
              </div>
            )}
            {(brand || tiles.length > 0) && (
              <BackdropGrid tiles={tiles} chosen={chosen} onChoose={onChoose} label={formatMessage({ id: "backdrop.grid", defaultMessage: "Backgrounds" })}
                onUpload={brand ? onUpload : undefined} uploading={uploading}
                onGenerate={brand && canGenerate ? () => setGenerating((was) => !was) : undefined} generating={generating} />
            )}
          </>
        )}
        {brand && !isLoading && <PresetBackgrounds chosen={chosen} onChoose={onChoose} />}
      </Scroller>
    </>
  )
}

function PresetBackgrounds({ chosen, onChoose }: { chosen: string | null; onChoose: (choice: BackdropChoice) => void }) {
  const { formatMessage } = useIntl()
  const names: Record<BackdropPreset, string> = {
    dusk: formatMessage({ id: "backdrop.preset.dusk", defaultMessage: "Dusk" }),
    ocean: formatMessage({ id: "backdrop.preset.ocean", defaultMessage: "Ocean" }),
    sunset: formatMessage({ id: "backdrop.preset.sunset", defaultMessage: "Sunset" }),
    mint: formatMessage({ id: "backdrop.preset.mint", defaultMessage: "Mint" }),
    lilac: formatMessage({ id: "backdrop.preset.lilac", defaultMessage: "Lilac" }),
    peach: formatMessage({ id: "backdrop.preset.peach", defaultMessage: "Peach" }),
    candy: formatMessage({ id: "backdrop.preset.candy", defaultMessage: "Candy" }),
    aurora: formatMessage({ id: "backdrop.preset.aurora", defaultMessage: "Aurora" }),
    forest: formatMessage({ id: "backdrop.preset.forest", defaultMessage: "Forest" }),
    midnight: formatMessage({ id: "backdrop.preset.midnight", defaultMessage: "Midnight" }),
    graphite: formatMessage({ id: "backdrop.preset.graphite", defaultMessage: "Graphite" }),
    paper: formatMessage({ id: "backdrop.preset.paper", defaultMessage: "Paper" }),
  }
  const title = formatMessage({ id: "backdrop.tab.presets", defaultMessage: "Ready-made" })
  return (
    <div className="pt-2">
      <h4 className="px-1 text-[13px] leading-[18px] font-normal text-faint">{title}</h4>
      <BackdropGrid chosen={chosen} onChoose={onChoose} label={title}
        tiles={BACKDROP_PRESETS.map((name) => ({ ref: `preset:${name}`, url: backdropPresetUrl(name), kind: "preset", name: names[name] }))} />
    </div>
  )
}
