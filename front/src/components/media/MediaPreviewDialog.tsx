"use client"

import { Pencil, Pin, PinOff, Plus, Trash2 } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { useIntl, type IntlShape } from "react-intl"

import { useFeatureOnSite } from "@/components/showcase/FeatureOnSite"
import { SaveFrameMenu } from "@/components/chat/cards/SaveFrameMenu"
import { Button } from "@/components/ui/button"
import { DropdownMenuSeparator } from "@/components/ui/dropdown-menu"
import { formatDuration } from "@/components/post/media/mediaLayout"
import { apiErrorText } from "@/lib/apiErrorText"
import { getRetention, setLibraryKeep, updateLibraryAlt, type MediaAsset, type MediaRetention } from "@/services/mediaLibrary"

import { AltTextEditor } from "./AltTextEditor"
import { isVideoChange } from "./aiVideoText"
import { MediaAiMenuItems, type MediaAiHandlers } from "./MediaAiActions"
import { referenceRefusal, type MediaAiDetail } from "./mediaAiEdit"
import { MediaCreateMenu } from "./MediaCreateMenu"
import { MediaPreviewInfo, useMediaAssetDetail } from "./MediaPreviewInfo"
import { ViewerDownloadTool } from "./ViewerDownloadTool"
import { MediaViewerDialog, ViewerMenuItem, ViewerTool } from "./MediaViewer"
import { formatBytes } from "./useMediaLibrary"

/** "208 KB" and "800×1000" keep their order inside a right-to-left line. */
const isolateLtr = (text: string) => `\u2066${text}\u2069`

interface Props {
  asset: MediaAsset | null
  onClose: () => void
  /** The file with its new alt text, or kept / let go. */
  onChanged: (asset: MediaAsset) => void
  onDelete: (asset: MediaAsset) => void
  onRename?: (asset: MediaAsset) => void
  /** The Media page's Create, for this file. */
  create?: { canCreatePost: boolean; onCreatePost: (asset: MediaAsset) => void; onCreateInStudio: (asset: MediaAsset) => void; onAddAsElement?: (asset: MediaAsset) => void }
  /** The Media page's AI windows for this file: a made video's Edit gets what made it. */
  ai?: Omit<MediaAiHandlers, "editVideo"> & { editVideo: (asset: MediaAsset, made: MediaAiDetail) => void }
  /** A video's Save frame put a new file in the library. */
  onAdded?: () => void
}

/**
 * What the switch puts the file under, true to `media_retention`: a kept file goes by the library's period, a let go
 * one by the two post-file periods (0: never); undefined until they are read.
 */
function autoDeleteHint(intl: IntlShape, kept: boolean, periods: MediaRetention | null): string | undefined {
  if (!periods) return undefined
  if (!kept) {
    return periods.library
      ? intl.formatMessage({ id: "media_library.auto_delete_library", defaultMessage: "Deleted after {days, plural, one {# day} other {# days}} unused, never while a draft uses it." }, { days: periods.library })
      : intl.formatMessage({ id: "media_library.auto_delete_library_off", defaultMessage: "Library auto-delete is off: it stays until you delete it." })
  }
  const { published, drafts } = periods
  if (published && drafts) {
    return intl.formatMessage({
      id: "media_library.auto_delete_post", defaultMessage: "Deleted after {published, plural, one {# day} other {# days}} unused, or {drafts, plural, one {# day} other {# days}} after its draft was last edited.",
    }, { published, drafts })
  }
  if (published) return intl.formatMessage({ id: "media_library.auto_delete_library", defaultMessage: "Deleted after {days, plural, one {# day} other {# days}} unused, never while a draft uses it." }, { days: published })
  if (drafts) return intl.formatMessage({ id: "media_library.auto_delete_post_drafts", defaultMessage: "Deleted only {days, plural, one {# day} other {# days}} after its draft was last edited." }, { days: drafts })
  return intl.formatMessage({ id: "media_library.auto_delete_post_off", defaultMessage: "Post auto-delete is off: it stays until you delete it." })
}

/** One library file at full size beside everything about it (type, size, source, AI model and
 * prompt, folder, cleanup date, alt text, every post it is on): keep, download, delete. */
export function MediaPreviewDialog({ asset, onClose, onChanged, onDelete, onRename, create, ai, onAdded }: Props) {
  const intl = useIntl()
  const player = useRef<HTMLVideoElement>(null)
  // The file's record (folder, posts, what made it): read here for the info column and a made video's Edit.
  const loaded = useMediaAssetDetail(asset?.id ?? null)
  const detailAi = loaded.state?.status === "ready" ? loaded.state.detail.ai ?? null : null
  // A changed video shows its words and changer, but no model makes it again: no Edit.
  const made = detailAi && !isVideoChange(detailAi.model_id) ? detailAi : null
  const [keeping, setKeeping] = useState(false)
  const [keepError, setKeepError] = useState<{ id: string; text: string } | null>(null)
  async function toggleKeep(target: MediaAsset) {
    setKeeping(true)
    setKeepError(null)
    try {
      onChanged(await setLibraryKeep(target.id, target.keep_in_library === false))
    } catch (err) {
      setKeepError({ id: target.id, text: apiErrorText(err, intl) || intl.formatMessage({ id: "media_library.keep_failed", defaultMessage: "Couldn't change this file. Try again." }) })
    } finally { setKeeping(false) }
  }
  const kept = asset?.keep_in_library !== false
  // The user's periods, for what the auto-delete switch says (Media settings).
  const open = asset !== null
  const [periods, setPeriods] = useState<MediaRetention | null>(null)
  useEffect(() => {
    if (!open) return
    let live = true
    getRetention().then((read) => { if (live) setPeriods(read) }, (err: unknown) => console.error("Media retention failed", err))
    return () => { live = false }
  }, [open])
  const feature = useFeatureOnSite(asset)
  // Alt text behind its own button (the open field "…"): the text, or Add.
  const altEditor = asset?.media_type === "image" && <LibraryAltText key={asset.id} asset={asset} onChanged={onChanged} />
  const kind = asset?.media_type ?? "image"
  const subtitle = asset ? [
    intl.formatMessage({ id: "media_library.info_kind", defaultMessage: "{kind, select, video {Video} audio {Audio} other {Image}}" }, { kind }),
    asset.width && asset.height ? isolateLtr(`${asset.width}×${asset.height}`) : null,
    asset.media_type !== "image" && asset.duration_seconds ? formatDuration(Math.floor(asset.duration_seconds)) : null,
    isolateLtr(formatBytes(intl, asset.file_size)),
  ].filter(Boolean).join(" · ") : ""
  const deleteLabel = intl.formatMessage({ id: "media_library.confirm_delete", defaultMessage: "Delete" })
  return (
    <MediaViewerDialog
      open={asset !== null}
      onOpenChange={(next) => { if (!next) onClose() }}
      testId="media-preview-dialog"
      title={asset?.file_name ?? ""}
      subtitle={subtitle}
      description={intl.formatMessage({ id: "media_library.preview_description", defaultMessage: "A file in your media library, with everything about it." })}
      items={asset ? [{
        key: asset.id, url: asset.url, video: asset.media_type === "video",
        audio: asset.media_type === "audio" ? { durationSeconds: asset.duration_seconds } : undefined,
        alt: asset.media_type === "audio" ? asset.file_name : asset.alt_text || asset.file_name,
        width: asset.width, height: asset.height,
      }] : []}
      index={0}
      videoRef={player}
      tools={asset && (
        <>
          {onRename && (
            <ViewerTool label={intl.formatMessage({ id: "media_library.rename_folder", defaultMessage: "Rename" })} testId="media-preview-rename" onClick={() => onRename(asset)}>
              <Pencil className="size-4" aria-hidden />
            </ViewerTool>
          )}
          <ViewerDownloadTool url={asset.url} name={asset.file_name} testId="media-preview-download" />
          <ViewerTool label={deleteLabel} danger testId="media-preview-delete" onClick={() => onDelete(asset)}>
            <Trash2 className="size-4" aria-hidden />
          </ViewerTool>
        </>
      )}
      details={asset && <MediaPreviewInfo asset={asset} loaded={loaded}>{altEditor}</MediaPreviewInfo>}
      primary={asset && create && (
        <MediaCreateMenu variant="preview" count={1} canCreatePost={create.canCreatePost}
          onCreatePost={() => create.onCreatePost(asset)} onCreateInStudio={() => create.onCreateInStudio(asset)}
          onAddAsElement={create.onAddAsElement ? () => create.onAddAsElement?.(asset) : undefined} />
      )}
      more={asset && (
        <>
          {ai && <MediaAiMenuItems asset={asset}
            ai={{ made: (asset.source === "ai" || !!asset.ai) && (loaded.state?.status !== "ready" || !!made), ready: !!made }}
            referenceRefusal={asset.media_type === "video" ? referenceRefusal(asset.duration_seconds, null, intl) : null}
            handlers={{ ...ai, editVideo: (target) => { if (made) ai.editVideo(target, made) } }} />}
          {/* Save frame: the still the player stands on, to the library beside the video or downloaded. */}
          {asset.media_type === "video" && (
            <SaveFrameMenu key={asset.id} testId="media-preview-frame" player={player} onSaved={onAdded}
              source={{ id: asset.id, url: asset.url, name: asset.file_name.replace(/\.[^.]+$/, ""), library: { folderId: asset.folder_id ?? null } }} />
          )}
          {(ai || asset.media_type === "video") && <DropdownMenuSeparator />}
          {/* Never a delete by itself: which of the two auto-delete settings the file goes by. */}
          <ViewerMenuItem testId="media-preview-keep" disabled={keeping} onSelect={() => void toggleKeep(asset)}
            note={autoDeleteHint(intl, kept, periods)}
            icon={kept ? <PinOff aria-hidden /> : <Pin aria-hidden />}
            label={kept
              ? intl.formatMessage({ id: "media_library.use_post_auto_delete", defaultMessage: "Use post auto-delete settings" })
              : intl.formatMessage({ id: "media_library.use_library_auto_delete", defaultMessage: "Use library auto-delete settings" })} />
          {/* A curator only, on the examples account's files. */}
          {feature.item}
        </>
      )}
      footnote={asset && (
        <>
          {keepError?.id === asset.id && <p role="alert" className="text-sm text-danger">{keepError.text}</p>}
        </>
      )}
    >
      {feature.dialog}
    </MediaViewerDialog>
  )
}

/** A library image's alt text in the viewer: its words (or "Not added") with Edit / Add; the field opens on that. */
function LibraryAltText({ asset, onChanged }: { asset: MediaAsset; onChanged: (asset: MediaAsset) => void }) {
  const intl = useIntl()
  const [editing, setEditing] = useState(false)
  const editor = useRef<HTMLDivElement>(null)
  const label = intl.formatMessage({ id: "alt_text.label", defaultMessage: "Alt text" })
  // The editor opens at the foot of the details panel: bring it into view and put the cursor in it.
  useEffect(() => {
    if (!editing) return
    editor.current?.scrollIntoView({ block: "nearest" })
    editor.current?.querySelector("textarea")?.focus({ preventScroll: true })
  }, [editing])
  if (editing) {
    return (
      <div ref={editor} className="flex flex-col gap-1" data-testid="media-preview-alt">
        <AltTextEditor
          initialAlt={asset.alt_text}
          platforms={[]}
          save={async (altText) => {
            const changed = await updateLibraryAlt(asset.id, altText)
            onChanged(changed)
            setEditing(false)
            return changed
          }}
        />
        <Button type="button" variant="ghost" size="sm" className="self-start text-dim" onClick={() => setEditing(false)} data-testid="media-preview-alt-cancel">
          {intl.formatMessage({ id: "common.cancel", defaultMessage: "Cancel" })}
        </Button>
      </div>
    )
  }
  return (
    <section className="flex min-w-0 flex-col gap-1" data-testid="media-preview-alt">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-medium">{label}</h3>
        <Button type="button" variant="ghost" size="sm" className="-mr-2 h-7 text-dim hover:text-ink max-md:h-11" onClick={() => setEditing(true)} data-testid="media-preview-alt-edit">
          {asset.alt_text ? <Pencil className="size-3.5" aria-hidden /> : <Plus className="size-3.5" aria-hidden />}
          {asset.alt_text
            ? intl.formatMessage({ id: "alt_text.edit", defaultMessage: "Edit" })
            : intl.formatMessage({ id: "alt_text.add", defaultMessage: "Add" })}
        </Button>
      </div>
      <p className={asset.alt_text ? "whitespace-pre-wrap text-sm [overflow-wrap:anywhere]" : "text-sm text-dim"} data-testid="media-preview-alt-text">
        {asset.alt_text || intl.formatMessage({ id: "alt_text.none", defaultMessage: "Not added — it describes the image for people who can't see it." })}
      </p>
    </section>
  )
}
