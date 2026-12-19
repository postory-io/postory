"use client"

import { useCallback, useState } from "react"
import { Images } from "lucide-react"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { MediaLibraryDialog } from "@/components/media/MediaLibraryDialog"
import { isLimitError, isXReauthError } from "@/services/api"
import { reportClientError } from "@/lib/reportClientError"
import type { AttachedMedia, MediaAsset } from "@/services/mediaLibrary"
import type { PartPlacement } from "@/services/media"
import type { PostMedia } from "@/types/post"
import type { MediaTarget } from "@/lib/networkLimits"
import { libraryPickCap, libraryPickRefusal } from "@/components/post/libraryPickRules"
import { refusalDetail } from "@/lib/apiErrorText"

interface MediaLibraryButtonProps {
  /** The saved post, or null while the composer has not made its draft yet. */
  postId: string | null
  /** Makes the draft the copies go onto, as an upload does (create once). */
  ensurePostId: () => Promise<string>
  /** 1-based part the copies land on. */
  part?: number
  /** The composer's part instead (a saved part's segment, or one only the composer has). */
  placement?: PartPlacement
  /** Places left in the part; none left disables the button. */
  freePlaces: number
  /** What the post (or part) holds now: a pick may not add a second video to it. */
  media?: Pick<PostMedia, "mediaType" | "mimeType" | "status">[]
  /** The destinations' networks: a pick keeps to their media mix (X, Bluesky). */
  platforms?: MediaTarget[]
  /** Where the picker opened from, for analytics (composer, studio_card, drafts_card…). */
  surface?: string
  sessionId?: string
  disabled?: boolean
  tooltip?: string
  onAttached: (media: AttachedMedia[]) => void
  /** Opened from elsewhere (the composer's Media menu): no button of its own. */
  dialogOpen?: boolean
  onDialogOpenChange?: (open: boolean) => void
}

/**
 * "From library" beside the upload button: opens the
 * user's media library and copies the picked files onto the post. An unsaved
 * composer makes its draft only when a file is attached, never on open.
 */
export function MediaLibraryButton({
  postId,
  ensurePostId,
  part,
  placement,
  freePlaces,
  media = [],
  platforms = [],
  surface = "composer",
  sessionId,
  disabled = false,
  tooltip,
  onAttached,
  dialogOpen,
  onDialogOpenChange,
}: MediaLibraryButtonProps) {
  const intl = useIntl()
  const [ownOpen, setOwnOpen] = useState(false)
  const controlled = dialogOpen !== undefined
  const isOpen = controlled ? dialogOpen : ownOpen
  const setIsOpen = (open: boolean) => {
    if (controlled) onDialogOpenChange?.(open)
    else setOwnOpen(open)
  }
  const pickCap = libraryPickCap(freePlaces, media, platforms)
  const refusePick = useCallback(
    (picked: MediaAsset[], next: MediaAsset) => libraryPickRefusal(intl, media, picked, next, platforms),
    [intl, media, platforms],
  )
  const capFor = useCallback(
    (picked: MediaAsset[]) => libraryPickCap(freePlaces, media, platforms, picked),
    [freePlaces, media, platforms],
  )
  const label = intl.formatMessage({ id: "composer.media.from_library", defaultMessage: "From library" })

  // An unsaved composer's draft is made at attach time, never on open.
  const ensureForAttach = async (): Promise<string | null> => {
    try {
      return await ensurePostId()
    } catch (err) {
      reportClientError("create draft for media library", err)
      if (!isLimitError(err) && !isXReauthError(err)) {
        toast.error(intl.formatMessage({ id: "composer.media.attach_failed", defaultMessage: "Couldn't attach media — please try again" }), {
          description: refusalDetail(err, intl),
        })
      }
      return null
    }
  }

  return (
    <>
      {!controlled && (
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="inline-flex">
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              data-testid="composer-media-library"
              onClick={() => {
                analytics.capture("library_opened", { surface })
                setIsOpen(true)
              }}
              disabled={disabled || pickCap <= 0}
              aria-label={label}
              className="text-muted-foreground hover:text-foreground"
            >
              <Images className="size-4" />
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{tooltip || label}</TooltipContent>
      </Tooltip>
      )}
      {isOpen && (
        <MediaLibraryDialog
          open
          onOpenChange={setIsOpen}
          postId={postId}
          ensurePostId={ensureForAttach}
          part={part}
          placement={placement}
          maxSelect={Math.max(1, pickCap)}
          sessionId={sessionId}
          refusePick={refusePick}
          capFor={capFor}
          onAttached={(attached) => {
            analytics.capture("library_attach", { surface, count: attached.length })
            onAttached(attached)
          }}
        />
      )}
    </>
  )
}
