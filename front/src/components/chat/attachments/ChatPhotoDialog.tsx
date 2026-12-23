"use client"

import * as React from "react"
import { usePlanGate } from "@/components/billing/plans/usePlanGate"
import { BookmarkPlus, Brush, Download, Frame, Loader2 } from "lucide-react"
import { useRouter } from "next/navigation"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { apiErrorText } from "@/lib/apiErrorText"
import { studioMutationError } from "@/lib/studioMutationError"
import { ApiError } from "@/services/api"
import { saveChatPhotoToLibrary } from "@/services/chatAttachments"
import type { ChatPhoto } from "@/types/session"
import { MediaViewerDialog, ViewerDeleteTool, ViewerMenuItem, ViewerTool, type ViewerItem } from "@/components/media/MediaViewer"
import { ViewerFacts, ViewerRow } from "@/components/media/viewerParts"
import { formatDuration } from "@/components/post/media/mediaLayout"
import type { ImageCardDetails } from "@/components/chat/cards/imageCardDetails"
import { AddToPostMenu, AddToPostNoPostsLine } from "./AddToPostMenu"
import { GeneratedImageInfo } from "./GeneratedImageInfo"
import { useChatPhotoBackdrop } from "./useChatPhotoBackdrop"
import { chatFileKind, chatPhotoLabel, chatPhotoName } from "./chatPhotoLabel"
import { ElementsIcon } from "@/components/layout/app-nav"
import { useAddAsElement } from "@/components/elements/useAddAsElement"
import { RiHdLine } from "@/components/ui/reactIconsSubset"
import { canUpscale } from "@/components/media/aiVideoText"
import { UpscaleVideoDialog } from "@/components/media/UpscaleVideoDialog"
import { useChatVideoActions } from "@/components/chat/cards/ChatVideoActionsContext"
import { showNewest, UPSCALE_LINE } from "@/components/chat/cards/videoCardRun"
import { changeVideoFill } from "@/components/chat/cards/videoCardFills"

interface ChatPhotoDialogProps {
  photo: ChatPhoto | null
  onOpenChange: (open: boolean) => void
  /** A persistent opener when this viewer is opened from a transient menu item. */
  onCloseAutoFocus?: (event: Event) => void
  /** Deletes the photo from its chat; absent where the chat cannot be changed (a read-only view). */
  onDelete?: (photo: ChatPhoto) => Promise<void>
  /** The agent's turn runs: the server refuses a delete until it ends, so Delete waits. */
  deleteBlocked?: boolean
  /** The file's own actions, first in its ⋯ (`ViewerMenuItem`s: a generated image's Edit, Make a video), as its card has them. */
  extra?: React.ReactNode
  /** The photo is in the library already — a generated image is stored there as it is made: no "Save to library". */
  inLibrary?: boolean
  /** The message's other files, in order, with `onNavigate`: ← → and the arrows step through them. */
  siblings?: ChatPhoto[]
  onNavigate?: (photo: ChatPhoto) => void
  /** A generated image (its card opened it): what it was made from, in a column beside it. */
  generated?: ImageCardDetails
}

// How many photo viewers are open. A modal opened above one (the posts sheet at a
// turn's end) takes its clicks and focus, so the Studio holds its sheet until the
// viewer closes (useStudioProject).
let viewersOpen = 0
const viewerListeners = new Set<() => void>()
function setViewersOpen(delta: number) {
  viewersOpen += delta
  viewerListeners.forEach((listener) => listener())
}
function subscribeViewers(listener: () => void) {
  viewerListeners.add(listener)
  return () => viewerListeners.delete(listener)
}

/** True while a chat photo viewer is open on the page. */
export function useChatPhotoViewerOpen(): boolean {
  return React.useSyncExternalStore(subscribeViewers, () => viewersOpen > 0, () => false)
}

/** Counts a viewer open while `open` is (another viewer — a made AI video's — holds the sheet as this one does). */
export function useHoldsViewer(open: boolean): void {
  React.useEffect(() => {
    if (!open) return
    setViewersOpen(1)
    return () => setViewersOpen(-1)
  }, [open])
}

/** Save the photo as a file; where the storage will not hand its bytes to the page, open it to save from there. */
export async function downloadPhoto(photo: ChatPhoto, fileName: string): Promise<void> {
  if (!photo.url) return
  try {
    const response = await fetch(photo.url)
    if (!response.ok) throw new Error(`status ${response.status}`)
    const blob = await response.blob()
    const href = URL.createObjectURL(blob)
    const link = document.createElement("a")
    link.href = href
    link.download = `${fileName}.${blob.type.split("/")[1] || "jpg"}`
    link.click()
    setTimeout(() => URL.revokeObjectURL(href), 1000)
  } catch {
    window.open(photo.url, "_blank", "noopener")
  }
}

/** A chat file — a photo, a generated image, a sent clip — in the one media viewer, with what can be done with it. */
export function ChatPhotoDialog({ photo, onOpenChange, onCloseAutoFocus, onDelete, deleteBlocked = false, extra, inLibrary = false, siblings, onNavigate, generated }: ChatPhotoDialogProps) {
  const intl = useIntl()
  const { openUpgrade } = usePlanGate()
  const router = useRouter()
  const [deleting, setDeleting] = React.useState(false)
  const [saving, setSaving] = React.useState(false)
  const addAsElement = useAddAsElement("chat_media")
  // Recreate in 1080p on a video below it, the chat's own: its card goes to the chat's end.
  const videoActions = useChatVideoActions()
  const [upscaling, setUpscaling] = React.useState(false)
  const offersUpscale = !!videoActions && !!photo?.video && !!photo.url && canUpscale(photo.width, photo.height)
  // Change: the clip into the composer with an edit model; the words are typed in the chat.
  const offersChange = !!videoActions?.compose && !!photo?.video && !!photo.url && !photo.audio
  const backdrop = useChatPhotoBackdrop()
  const offersBackdrop = !!photo?.url && !photo.video && !photo.audio
  useHoldsViewer(photo !== null)
  const openLibrary = {
    label: intl.formatMessage({ id: "chat.attach.open_library", defaultMessage: "Open library" }),
    onClick: () => router.push("/media-library"),
  }

  /** Save to library: saved, already there, or no room (with the way to the library's space). */
  const handleSave = async () => {
    if (!photo) return
    setSaving(true)
    try {
      const asset = await saveChatPhotoToLibrary(photo.id)
      toast.success(asset.duplicate
        ? intl.formatMessage({ id: "chat.attach.already_in_library", defaultMessage: "Already in your library" })
        : intl.formatMessage({ id: "chat.attach.saved_to_library", defaultMessage: "Saved to your library" }), { action: openLibrary })
    } catch (err) {
      if (err instanceof ApiError && err.code === "media_library_full") {
        toast.error(intl.formatMessage({ id: "chat.attach.library_full", defaultMessage: "Your media library is full" }), {
          description: intl.formatMessage({ id: "chat.attach.library_full_hint", defaultMessage: "Free up space or get more in your library, then try again." }),
          action: openLibrary,
        })
      } else {
        toast.error(intl.formatMessage({ id: "chat.attach.save_failed", defaultMessage: "Couldn't save to your library" }), {
          description: apiErrorText(err, intl),
        })
      }
    } finally {
      setSaving(false)
    }
  }
  const title = chatPhotoLabel(photo, intl)

  // Several only when the caller can move between them; else the one photo.
  const viewed = React.useMemo(() => {
    const live = (siblings ?? []).filter((p) => p.url && !p.expired)
    return onNavigate && photo && live.some((p) => p.id === photo.id) ? live : photo ? [photo] : []
  }, [siblings, onNavigate, photo])
  const viewerItems = React.useMemo<ViewerItem[]>(() => viewed.map((p) => ({
    key: p.id, url: p.url as string, video: p.video, alt: p.id === photo?.id ? title : "",
  })), [viewed, photo?.id, title])

  const downloadLabel = intl.formatMessage({ id: "chat.attach.download", defaultMessage: "Download" })
  const deleteLabel = intl.formatMessage({ id: "chat.media.delete_from_chat", defaultMessage: "Delete from chat" })
  const deleteWaitHint = intl.formatMessage({ id: "chat.attach.delete_wait", defaultMessage: "Available when the agent finishes" })

  const handleDelete = async () => {
    if (!photo || !onDelete) return
    setDeleting(true)
    try {
      await onDelete(photo)
      onOpenChange(false)
    } catch (err) {
      toast.error(studioMutationError(
        err,
        intl.formatMessage({ id: "chat.attach.delete_failed_file", defaultMessage: "Couldn't delete the {kind, select, video {video} audio {audio} other {photo}}. Try again." }, { kind: chatFileKind(photo) }),
        intl.formatMessage,
      ))
    } finally {
      setDeleting(false)
    }
  }

  const kind = chatFileKind(photo)
  const kindLabel = intl.formatMessage({ id: "media_library.info_kind", defaultMessage: "{kind, select, video {Video} audio {Audio} other {Image}}" }, { kind })
  const size = photo?.width && photo.height ? `${photo.width}×${photo.height}` : null
  const length = photo?.seconds ? formatDuration(Math.round(photo.seconds)) : null
  const subtitle = [kindLabel, size, length, generated?.modelLabel].filter(Boolean).join(" · ")
  const shown = viewerItems.map((item, i) => ({ ...item, width: viewed[i]?.width, height: viewed[i]?.height }))
  return (
    <MediaViewerDialog
      open={photo !== null}
      onOpenChange={onOpenChange}
      onCloseAutoFocus={onCloseAutoFocus}
      testId="chat-photo-dialog"
      title={title}
      subtitle={subtitle}
      description={generated
        ? intl.formatMessage({ id: "chat.image.viewer_description", defaultMessage: "An image generated in this chat, with the prompt and settings it was made with." })
        : intl.formatMessage({ id: "chat.attach.viewer_description", defaultMessage: "{kind, select, video {A video in this chat.} audio {An audio file in this chat.} other {A photo you sent in this chat.}}" }, { kind })}
      items={photo?.url ? shown : []}
      index={Math.max(0, viewed.findIndex((p) => p.id === photo?.id))}
      onIndexChange={onNavigate && viewed.length > 1 ? (i) => { if (viewed[i]) onNavigate(viewed[i]) } : undefined}
      tools={photo && (
        <>
          {photo.url && (
            <ViewerTool label={downloadLabel} testId="chat-photo-download" onClick={() => void downloadPhoto(photo, chatPhotoName(photo, intl))}>
              <Download className="size-4" aria-hidden />
            </ViewerTool>
          )}
          {onDelete && (
            <ViewerDeleteTool label={deleteLabel} testId="chat-photo-delete-menu" disabled={deleteBlocked} busy={deleting} waitHint={deleteWaitHint}
              options={[{ label: deleteLabel, testId: "chat-photo-delete", onSelect: () => void handleDelete() }]} />
          )}
        </>
      )}
      details={generated ? <GeneratedImageInfo details={generated} /> : (
        <ViewerFacts testId="chat-photo-facts">
          <ViewerRow label={intl.formatMessage({ id: "media_library.info_type_label", defaultMessage: "Type" })}>{kindLabel}</ViewerRow>
          {size && <ViewerRow label={intl.formatMessage({ id: "media_library.info_dimensions", defaultMessage: "Dimensions" })}>{size}</ViewerRow>}
          {length && <ViewerRow label={intl.formatMessage({ id: "media_library.info_duration", defaultMessage: "Duration" })}>{length}</ViewerRow>}
        </ViewerFacts>
      )}
      primary={photo && <AddToPostMenu photo={photo} />}
      more={photo && (extra || offersChange || offersUpscale || (photo.url && !inLibrary) || (photo.url && !photo.audio)) && (
        <>
          {extra}
          {offersBackdrop && (
            <ViewerMenuItem testId="chat-photo-put-on-background" icon={<Frame aria-hidden />}
              onSelect={() => backdrop.start(photo, () => onOpenChange(false))}
              label={intl.formatMessage({ id: "backdrop.action", defaultMessage: "Put on a background" })} />
          )}
          {offersChange && (
            <ViewerMenuItem testId="chat-photo-change" icon={<Brush aria-hidden />}
              onSelect={() => { onOpenChange(false); if (!openUpgrade("video_editing")) videoActions?.compose?.(changeVideoFill(photo, photo.seconds ?? null)) }}
              label={intl.formatMessage({ id: "ai_video.change.action", defaultMessage: "Change" })} />
          )}
          {offersUpscale && (
            <ViewerMenuItem testId="chat-photo-upscale" icon={<RiHdLine aria-hidden />} onSelect={() => { if (!openUpgrade("video_editing")) setUpscaling(true) }}
              label={intl.formatMessage({ id: "ai_video.upscale.title", defaultMessage: "Recreate in 1080p" })} />
          )}
          {photo.url && !inLibrary && (
            <ViewerMenuItem testId="chat-photo-save-library" disabled={saving} onSelect={() => void handleSave()}
              icon={saving ? <Loader2 className="animate-spin" aria-hidden /> : <BookmarkPlus aria-hidden />}
              label={intl.formatMessage({ id: "chat.attach.save_to_library", defaultMessage: "Save to library" })} />
          )}
          {photo.url && !photo.audio && (
            <ViewerMenuItem testId="chat-photo-add-element" disabled={addAsElement.busy} onSelect={() => void addAsElement.start({ chatPhotoId: photo.id })}
              icon={addAsElement.busy ? <Loader2 className="animate-spin" aria-hidden /> : <ElementsIcon aria-hidden />}
              label={intl.formatMessage({ id: "elements.add_as.action", defaultMessage: "Add as element" })} />
          )}
        </>
      )}
      footnote={photo && (
        <>
          <AddToPostNoPostsLine photo={photo} />
          {onDelete && deleteBlocked && (
            <p id="chat-photo-delete-wait" data-testid="chat-photo-delete-wait" className="text-xs text-dim">{deleteWaitHint}</p>
          )}
        </>
      )}
    >
      {addAsElement.dialog}
      {backdrop.dialog}
      {offersUpscale && photo && videoActions && (
        <UpscaleVideoDialog
          open={upscaling}
          onOpenChange={setUpscaling}
          video={{ kind: "chat_video", id: photo.id }}
          previewUrl={photo.url ?? undefined}
          sessionId={videoActions.sessionId}
          onStarted={() => {
            setUpscaling(false)
            onOpenChange(false)
            videoActions.reload()
            showNewest(UPSCALE_LINE)
          }}
        />
      )}
    </MediaViewerDialog>
  )
}
