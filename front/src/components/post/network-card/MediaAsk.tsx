"use client"

import { ImageIcon } from "lucide-react"
import { useIntl } from "react-intl"
import { cn } from "@/lib/utils"
import { useCardReadOnly } from "./readOnly"

/**
 * The one empty-media ask of a network that needs a photo or video (Pinterest,
 * Instagram…): a compact block, never a full-size empty frame (
 * the same small placeholder on every network where media is required).
 */
export function MediaAsk({ className, label }: { className?: string; /** The words under the icon (none read-only, `CardReadOnly`). */ label?: boolean }) {
  const intl = useIntl()
  const readOnly = useCardReadOnly()
  if (label === undefined) label = !readOnly
  return (
    <div
      data-testid="network-card-media-ask"
      className={cn("flex h-32 w-full flex-col items-center justify-center gap-1.5 rounded-lg bg-panel text-faint", className)}
    >
      <ImageIcon className="size-6" aria-hidden />
      {label && <span className="text-xs">{intl.formatMessage({ id: "composer.preview.add_media", defaultMessage: "Add a photo or video" })}</span>}
    </div>
  )
}
