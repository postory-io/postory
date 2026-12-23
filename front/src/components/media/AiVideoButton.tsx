"use client"

import { useCallback } from "react"
import { Clapperboard } from "lucide-react"
import { useIntl } from "react-intl"

import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { AiVideoGeneration } from "@/services/aiVideos"
import type { AttachedMedia } from "@/services/mediaLibrary"

import { AiVideoDialog } from "./AiVideoDialog"
import type { AiVideoSource } from "./useAiVideoForm"
import { PostVideoStatusLabel, usePostVideos } from "./usePostVideos"

interface AiVideoButtonProps {
  /** Makes (or returns) the post the video lands on. */
  ensurePostId: () => Promise<string>
  /** The saved post whose videos still being made this part's window follows; none: only the ones it starts. */
  postId?: string | null
  /** A thread part other than the first; omitted = part 1. */
  segmentId?: string | null
  /** A part only the composer has: on no part until the save lists it. */
  unplaced?: boolean
  /** The part's current text (maybe unsaved), read at each Generate. */
  postText?: () => string | null
  disabled?: boolean
  tooltip?: string
  /** The video, on the post; `replacedMediaId`: the one it took the place of (now off the post). */
  onGenerated: (media: AttachedMedia, replacedMediaId?: string | null) => void
  source?: AiVideoSource
  label: string
  /** When the label gives way to the icon alone (its tooltip still names it). */
  labelClassName?: string
  /** The part's places left for a new video (`videoFreePlaces`): Variants offers no more; none: no cap. */
  freePlaces?: number
}

/**
 * "AI video" beside "AI image" on a post part's bar: opens the Generate
 * video dialog for that part. The dialog stays mounted while closed, so a video that
 * finishes after the user closed it still reaches the part; one the post could not
 * take went to the library (the dialog says so).
 */
export function AiVideoButton({
  ensurePostId, postId, segmentId, unplaced, postText, disabled = false, tooltip, onGenerated, source = "post_editor", label,
  labelClassName = "max-sm:sr-only", freePlaces,
}: AiVideoButtonProps) {
  const intl = useIntl()
  const videos = usePostVideos(postId, segmentId ?? null)
  const name = intl.formatMessage({ id: "composer.media.generate_video", defaultMessage: "Generate video" })

  const handleGenerated = useCallback((generation: AiVideoGeneration) => {
    if (generation.placed && generation.media) onGenerated(generation.media, generation.replace_media_id ?? null)
  }, [onGenerated])

  return (
    <>
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="inline-flex">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              data-testid="composer-ai-video"
              onClick={(e) => {
                e.stopPropagation()
                videos.show()
              }}
              disabled={disabled && !videos.status}
              className="h-8 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground has-[>svg]:px-2"
            >
              {videos.status ? <PostVideoStatusLabel status={videos.status} className={labelClassName} /> : (
                <>
                  <Clapperboard className="size-4" aria-hidden />
                  <span className={labelClassName}>{label}</span>
                </>
              )}
            </Button>
          </span>
        </TooltipTrigger>
        <TooltipContent>{tooltip || name}</TooltipContent>
      </Tooltip>
      {videos.mounted && (
        <AiVideoDialog
          source={source}
          {...videos.window}
          target={{ kind: "post", ensurePostId, segmentId, unplaced, postText }}
          onGenerated={handleGenerated}
          freePlaces={freePlaces}
        />
      )}
    </>
  )
}
