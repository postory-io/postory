"use client"

import { useCallback, useState } from "react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import { RiImageAiLine } from "@/components/ui/reactIconsSubset"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { AiImageGeneration } from "@/services/aiImages"
import type { AttachedMedia } from "@/services/mediaLibrary"

import { AiImageDialog } from "./AiImageDialog"
import type { AiImageSource } from "./aiImageAnalytics"

interface AiImageButtonProps {
  /** Makes (or returns) the post the image lands on: the composer's draft, Studio's shadow. */
  ensurePostId: () => Promise<string>
  /** A thread part other than the first; omitted = part 1. */
  segmentId?: string | null
  /** For a part only the composer has: the image is on no part until the save lists it. */
  unplaced?: boolean
  /** The part's current text (maybe unsaved), read at each Generate: the prompt is written from it. */
  postText?: () => string | null
  /** Places left in the part; none left disables the button. */
  freePlaces: number
  disabled?: boolean
  tooltip?: string
  size?: "icon-sm" | "icon-xs"
  /** The stored image, already on the post; `replacedMediaId`: the media it took the place of (now off the post). */
  onGenerated: (media: AttachedMedia, replacedMediaId?: string | null) => void
  /** Where the button is, for `ai_image_opened`. */
  source?: AiImageSource
  /** A labeled button (the composer's toolbar) instead of a bare icon. */
  label?: string
  /** When the label gives way to the icon alone (its tooltip still names it); phones by default. */
  labelClassName?: string
  /** A labeled button's look: outlined (the composer's toolbar) or ghost (a part card's bar). */
  variant?: "outline" | "ghost"
}

/**
 * "Generate image" beside upload and From library: opens
 * the AI image dialog. The dialog stays mounted while closed, so an image that
 * finishes after the user closed it still reaches the post's media here.
 */
export function AiImageButton({
  ensurePostId,
  segmentId,
  unplaced,
  postText,
  freePlaces,
  disabled = false,
  tooltip,
  size = "icon-sm",
  onGenerated,
  source = "post_card",
  label: buttonLabel,
  labelClassName = "max-sm:sr-only",
  variant: labeledVariant = "outline",
}: AiImageButtonProps) {
  const intl = useIntl()
  const [open, setOpen] = useState(false)
  const [mounted, setMounted] = useState(false)
  const label = intl.formatMessage({ id: "composer.media.generate_image", defaultMessage: "Generate image" })

  const handleGenerated = useCallback((generation: AiImageGeneration) => {
    if (generation.media) onGenerated(generation.media, generation.replace_media_id ?? null)
  }, [onGenerated])

  return (
    <>
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="inline-flex">
            <Button
              type="button"
              variant={buttonLabel ? labeledVariant : "ghost"}
              size={buttonLabel ? "sm" : size}
              data-testid="composer-ai-image"
              onClick={(e) => {
                e.stopPropagation()
                setMounted(true)
                setOpen(true)
              }}
              disabled={disabled || freePlaces <= 0}
              aria-label={buttonLabel ? undefined : label}
              className={buttonLabel
                ? labeledVariant === "ghost"
                  ? "h-8 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground has-[>svg]:px-2"
                  : "h-8 gap-1.5 px-2.5 text-xs"
                : "text-muted-foreground hover:text-foreground"}
            >
              <RiImageAiLine className={size === "icon-xs" ? "size-3.5" : "size-4"} aria-hidden />
              {buttonLabel && <span className={labelClassName}>{buttonLabel}</span>}
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{tooltip || label}</TooltipContent>
      </Tooltip>
      {mounted && (
        <AiImageDialog
          source={source}
          open={open}
          onOpenChange={setOpen}
          ensurePostId={ensurePostId}
          segmentId={segmentId}
          unplaced={unplaced}
          postText={postText}
          onGenerated={handleGenerated}
          freePlaces={Math.max(0, freePlaces)}
        />
      )}
    </>
  )
}
