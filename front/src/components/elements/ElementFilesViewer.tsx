"use client"

import { useIntl } from "react-intl"

import { MediaViewerDialog, type ViewerItem } from "@/components/media/MediaViewer"
import { ViewerDownloadTool } from "@/components/media/ViewerDownloadTool"
import type { ElementFile } from "@/types/elements"

/** The files of an element that can be shown: those still in Media. */
export function viewableFiles(files: ElementFile[]): ElementFile[] {
  return files.filter((file) => file.available && !!file.url)
}

/**
 * An element's photos, videos and sample in the one media viewer, with Download, ← → between them ("…").
 * `index` is among `viewableFiles(files)`; null: closed.
 */
export function ElementFilesViewer({ files, index, onIndexChange, name }: {
  files: ElementFile[]
  index: number | null
  onIndexChange: (index: number | null) => void
  /** The element's name, when it has one yet. */
  name?: string
}) {
  const intl = useIntl()
  const shown = viewableFiles(files)
  const fileName = (file: ElementFile, n: number) =>
    file.fileName || file.altText || intl.formatMessage({ id: "elements.images.nth", defaultMessage: "File {n}" }, { n })
  const items: ViewerItem[] = shown.map((file, i) => ({
    key: file.assetId,
    url: file.url as string,
    alt: fileName(file, i + 1),
    width: file.width,
    height: file.height,
    ...(file.mediaType === "video" ? { video: true } : {}),
    ...(file.mediaType === "audio" ? { audio: { durationSeconds: file.durationSeconds } } : {}),
  }))
  const at = index ?? 0
  const current = shown[at]
  return (
    <MediaViewerDialog
      open={index !== null && shown.length > 0}
      onOpenChange={(open) => { if (!open) onIndexChange(null) }}
      title={name?.trim() || (current ? fileName(current, at + 1) : "")}
      subtitle={shown.length > 1
        ? intl.formatMessage({ id: "elements.viewer.subtitle", defaultMessage: "File {n} of {count}" }, { n: at + 1, count: shown.length })
        : undefined}
      description={intl.formatMessage({ id: "elements.viewer.description", defaultMessage: "A file of this element." })}
      items={items}
      tools={current && (
        <ViewerDownloadTool url={current.url as string} name={fileName(current, at + 1)} testId="element-files-download" />
      )}
      index={at}
      onIndexChange={(next) => onIndexChange(next)}
      testId="element-files-viewer"
    />
  )
}
