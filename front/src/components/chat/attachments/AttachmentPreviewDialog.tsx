"use client"

import { Trash2 } from "lucide-react"
import { useCallback, useMemo } from "react"
import { useIntl } from "react-intl"

import { MediaViewerDialog, ViewerTool, type ViewerItem } from "@/components/media/MediaViewer"
import type { AttachmentItem } from "./useChatAttachments"

/**
 * The composer's attachments in the one media viewer, opened from a tile: ← → (and the arrows) through every one that
 * has a picture, Esc or a click outside closes, Remove takes the one shown off the message (as its tile's × does) and
 * moves to the next.
 */
export function AttachmentPreviewDialog({ items, openKey, onOpenKeyChange, remove }: {
  items: AttachmentItem[]
  openKey: string | null
  onOpenKeyChange: (key: string | null) => void
  remove: (key: string) => void
}) {
  const intl = useIntl()
  const viewable = useMemo(() => items.filter((item) => item.previewUrl && item.status !== "error"), [items])
  const index = viewable.findIndex((item) => item.key === openKey)
  const shown = index >= 0 ? viewable[index] : null
  const viewerItems = useMemo<ViewerItem[]>(() => viewable.map((item) => ({
    key: item.key, url: item.previewUrl as string, video: item.video || item.photo?.video, alt: item.name,
    width: item.photo?.width, height: item.photo?.height,
  })), [viewable])
  const step = useCallback((next: number) => onOpenKeyChange(viewable[next]?.key ?? null), [viewable, onOpenKeyChange])

  const isVideo = !!(shown?.video || shown?.photo?.video)
  const title = shown?.name || (isVideo
    ? intl.formatMessage({ id: "chat.attach.video", defaultMessage: "Video" })
    : intl.formatMessage({ id: "chat.attach.photo", defaultMessage: "Photo" }))
  const removeShown = () => {
    if (!shown) return
    const next = viewable[index + 1] ?? viewable[index - 1] ?? null
    remove(shown.key)
    onOpenKeyChange(next?.key ?? null)
  }

  return (
    <MediaViewerDialog
      open={shown !== null}
      onOpenChange={(open) => { if (!open) onOpenKeyChange(null) }}
      testId="chat-attachment-preview"
      title={title}
      description={intl.formatMessage({ id: "chat.attach.preview_description", defaultMessage: "A file attached to your message." })}
      items={viewerItems}
      index={Math.max(index, 0)}
      onIndexChange={step}
      tools={(
        <ViewerTool label={intl.formatMessage({ id: "chat.attach.remove_from_message", defaultMessage: "Remove from message" })} danger
          testId="chat-attachment-preview-remove" onClick={removeShown}>
          <Trash2 className="size-4" aria-hidden />
        </ViewerTool>
      )}
    />
  )
}
