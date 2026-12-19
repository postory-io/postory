"use client"

import type { ReactNode } from "react"
import { useIntl } from "react-intl"
import { MediaUploadButton } from "@/components/post/MediaUploadButton"

/** An editable draft card's footer (the calendar's pickers): add media. The posts list's Fix & format is its quick action. */
export function PostCardFooterActions({
  showThreadBody,
  isGhost,
  mediaCount,
  maxMedia,
  onFiles,
  libraryButton,
}: {
  showThreadBody: boolean
  isGhost: boolean
  mediaCount: number
  /** The most media the card's network takes (`postCardMediaMax`: an Instagram carousel's 20, X 4). */
  maxMedia: number
  onFiles: (files: File[]) => void
  /** "From library" beside the upload button. */
  libraryButton?: ReactNode
}) {
  const intl = useIntl()
  return (
    <>
      {!showThreadBody && (
        <MediaUploadButton
          onFiles={onFiles}
          mediaCount={mediaCount}
          maxCount={maxMedia}
          disabled={isGhost}
          tooltip={isGhost ? intl.formatMessage({ id: "posts.card.ghost_unavailable", defaultMessage: "Not available for ghost posts" }) : undefined}
        />
      )}
      {!showThreadBody && libraryButton}
    </>
  )
}
