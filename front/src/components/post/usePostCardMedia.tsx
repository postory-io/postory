"use client"

import { useIntl } from "react-intl"
import { MediaLibraryButton } from "@/components/post/MediaLibraryButton"
import { pickReplacementMedia } from "@/components/post/pickReplacementMedia"
import type { LibraryRestore } from "@/components/post/ExpiredMediaTile"
import { liveMedia, uploadedMediaToPostMedia } from "@/hooks/media/mediaUploadItems"
import type { UploadItem } from "@/hooks/useMediaUpload"
import type { MediaTarget } from "@/lib/networkLimits"
import type { PostMedia, PostStatus } from "@/types/post"

/**
 * The Drafts/Scheduled card's library pieces: "From library" beside its upload
 * button, and the expired tile's ways out — a post holding an expired file is
 * refused as media_unavailable, so a draft and a scheduled post
 * (a failed one too) offer Restore from library, Re-upload and Remove.
 */
export function usePostCardMedia({
  postId, currentStatus, media, uploads, mediaTargets, maxMedia, isGhost, appendMedia, deleteMedia, addFiles,
}: {
  postId: string
  currentStatus: PostStatus
  media: PostMedia[]
  uploads: UploadItem[]
  mediaTargets: MediaTarget[]
  /** The most media the card's network takes (`postCardMediaMax`). */
  maxMedia: number
  isGhost: boolean
  appendMedia: (items: PostMedia[]) => void
  deleteMedia: (mediaId: string) => Promise<void>
  addFiles: (files: File[]) => void
}) {
  const { formatMessage } = useIntl()
  const libraryButton = (
    <MediaLibraryButton
      postId={postId}
      ensurePostId={async () => postId}
      freePlaces={maxMedia - liveMedia(media).length - uploads.filter((u) => u.status !== "error").length}
      media={media}
      platforms={mediaTargets}
      surface="drafts_card"
      disabled={isGhost}
      tooltip={isGhost ? formatMessage({ id: "posts.card.ghost_unavailable", defaultMessage: "Not available for ghost posts" }) : undefined}
      onAttached={(attached) => appendMedia(attached.map(uploadedMediaToPostMedia))}
    />
  )
  const actionable = currentStatus === "draft" || currentStatus === "scheduled"
  const expiredProps: {
    onReupload?: (id: string) => void
    onRemoveExpired?: (id: string) => void
    restore?: LibraryRestore
  } = actionable ? {
    onReupload: (expiredId) => pickReplacementMedia((files) => {
      void deleteMedia(expiredId).then(() => addFiles(files))
    }),
    onRemoveExpired: (expiredId) => void deleteMedia(expiredId),
    restore: {
      postId,
      onRestored: (restored, expiredId) => {
        appendMedia([uploadedMediaToPostMedia(restored)])
        void deleteMedia(expiredId)
      },
    },
  } : {}
  return { libraryButton, expiredProps }
}
