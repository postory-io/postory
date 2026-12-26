"use client"

import { Pencil } from "lucide-react"
import { useIntl } from "react-intl"

import { Badge } from "@/components/ui/badge"
import { VideoPlayer } from "@/components/ui/video-player"
import type { Element } from "@/types/elements"

import { CATEGORY_ICON, categoryCopy } from "./elementCategories"
import { ElementAudioTile } from "./ElementAudioTile"
import { ElementImage } from "./ElementImage"

/** What an `@element` preview shows (the composer's words, a sent message): its name and category, its cover first, then its text and other files. */
export function ElementPreviewBody({ item, onEdit }: { item: Element; /** Its Edit: the element's form. */ onEdit?: () => void }) {
  const intl = useIntl()
  const Icon = CATEGORY_ICON[item.category]
  return (
    <>
      <div className="flex min-w-0 items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-medium text-ink [overflow-wrap:anywhere]">{item.name}</h3>
          <p className="truncate font-mono text-xs text-faint">@{item.slug}</p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <Badge variant="default" size="sm" data-testid="element-preview-category">
            <Icon aria-hidden />
            {categoryCopy(intl, item.category).label}
          </Badge>
          {onEdit && (
            <button
              type="button"
              onClick={onEdit}
              className="tap-target inline-flex h-6 cursor-pointer items-center gap-1 rounded-full border border-line2 px-2 text-xs text-dim outline-none transition-colors hover:bg-panel hover:text-ink focus-visible:ring-2 focus-visible:ring-ring"
              data-testid="element-preview-edit"
            >
              <Pencil className="size-3" aria-hidden />
              {intl.formatMessage({ id: "elements.preview.edit", defaultMessage: "Edit" })}
            </button>
          )}
        </div>
      </div>
      <div className="max-h-80 space-y-3 overflow-y-auto overscroll-contain">
        {item.images.slice(0, 1).map((image) => <PreviewFile key={image.assetId} item={item} image={image} index={0} />)}
        {item.text && <p className="whitespace-pre-wrap text-sm leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">{item.text}</p>}
        {item.images.slice(1).map((image, index) => <PreviewFile key={image.assetId} item={item} image={image} index={index + 1} />)}
      </div>
    </>
  )
}

function PreviewFile({ item, image, index }: { item: Element; image: Element["images"][number]; index: number }) {
  const intl = useIntl()
  const alt = image.altText || intl.formatMessage({ id: "elements.image.alt", defaultMessage: "{name}, file {n}" }, { name: item.name, n: index + 1 })
  // A voice's sample: its play, name and length.
  if (image.mediaType === "audio" && image.available && image.url) {
    return <ElementAudioTile src={image.url} name={image.fileName || alt} durationSeconds={image.durationSeconds} />
  }
  return image.mediaType === "video" && image.available && image.url ? (
    <VideoPlayer src={image.url} aria-label={alt} playsInline preload="metadata" controlSize="compact" className="max-h-52 w-full rounded-lg border border-line2 bg-panel object-contain" />
  ) : <ElementImage image={image} fallbackAlt={alt} className="h-40 w-full" />
}
