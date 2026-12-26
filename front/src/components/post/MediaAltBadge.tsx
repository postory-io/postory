"use client"

import { useState } from "react"
import { Check } from "lucide-react"
import { useIntl } from "react-intl"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { AltTextEditor } from "@/components/media/AltTextEditor"
import { useComposerAltLedger } from "@/components/post/composerAltLedger"
import { cn } from "@/lib/utils"
import type { PostMedia } from "@/types/post"
import { Hint } from "@/components/ui/tooltip"

interface MediaAltBadgeProps {
  postId: string
  media: PostMedia
  /** The networks the post goes to: the editor shows each one's limit. */
  platforms: string[]
  sessionId?: string
  onSaved: (media: PostMedia) => void
}

/**
 * The "ALT" badge on an attached image: filled once
 * the image has alt text; a click opens the alt text editor beside it.
 */
export function MediaAltBadge({ postId, media, platforms, sessionId, onSaved }: MediaAltBadgeProps) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  // In the composer, Discard puts an opened post's alt back as it was.
  const altLedger = useComposerAltLedger()
  const filled = !!media.altText
  const label = filled
    ? intl.formatMessage({ id: "composer.media.alt_edit", defaultMessage: "Edit alt text" })
    : intl.formatMessage({ id: "composer.media.alt_add", defaultMessage: "Add alt text" })

  return (
    <Popover open={open} onOpenChange={setOpen}>
      {/* The alt text itself on hover (PopoverTrigger passes the hint's props on to the button). */}
      <Hint content={media.altText || label}>
        <PopoverTrigger asChild>
          <button
            type="button"
            data-testid="media-alt-badge"
            data-filled={filled || undefined}
            aria-label={label}
            onClick={(e) => e.stopPropagation()}
            onPointerDown={(e) => e.stopPropagation()}
            // On a touch screen a 44px touch target in the tile's corner around the same chip, as the top row's controls
            // are; on a tile under 88px tall it gives up height so it never reaches the top row's 44px zones.
            // A pointer's tile keeps the chip alone: the button is the chip again and the span steps out (contents),
            // so its look stays the very same box it always was.
            className={cn(
              "group/alt absolute bottom-0 left-0 flex h-[min(2.75rem,calc(100%-2.75rem))] min-w-11 cursor-pointer items-end p-1 text-[11px] font-semibold",
              "sm:pointer-fine:bottom-1 sm:pointer-fine:left-1 sm:pointer-fine:inline-flex sm:pointer-fine:h-6 sm:pointer-fine:min-w-0 sm:pointer-fine:items-center sm:pointer-fine:gap-0.5 sm:pointer-fine:px-1.5 sm:pointer-fine:py-0",
              filled ? "text-white sm:pointer-fine:bg-black/80" : "text-white/90 sm:pointer-fine:bg-black/50 sm:pointer-fine:hover:bg-black/70",
            )}
          >
            <span
              className={cn(
                "inline-flex h-6 shrink-0 items-center gap-0.5 px-1.5 sm:pointer-fine:contents",
                filled ? "bg-black/80" : "bg-black/50 group-hover/alt:bg-black/70",
              )}
            >
              {filled && <Check className="size-3" aria-hidden />}
              {intl.formatMessage({ id: "composer.media.alt_badge", defaultMessage: "ALT" })}
            </span>
          </button>
        </PopoverTrigger>
      </Hint>
      <PopoverContent align="start" collisionPadding={8} className="max-h-(--radix-popover-content-available-height) w-[min(22rem,calc(100vw-2rem))] overflow-y-auto p-3" onClick={(e) => e.stopPropagation()}>
        <AltTextEditor
          postId={postId}
          mediaId={media.id}
          initialAlt={media.altText ?? null}
          platforms={platforms}
          imageUrl={media.publicUrl}
          sessionId={sessionId}
          onSaved={(saved) => {
            altLedger?.record(postId, media.id, media.altText ?? null)
            onSaved({ ...media, altText: saved.alt_text || undefined })
            setOpen(false)
          }}
        />
      </PopoverContent>
    </Popover>
  )
}
