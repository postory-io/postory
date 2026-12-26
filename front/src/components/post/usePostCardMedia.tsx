"use client"

import { pickReplacementMedia } from "@/components/post/pickReplacementMedia"
import type { LibraryRestore } from "@/components/post/ExpiredMediaTile"
import { uploadedMediaToPostMedia } from "@/hooks/media/mediaUploadItems"
import type { PostMedia, PostStatus } from "@/types/post"

/**
 * The Drafts/Scheduled card's expired tile and its ways out — a post holding an
 * expired file is refused as media_unavailable, so a draft and a
 * scheduled post (a failed one too) offer Restore from library, Re-upload and Remove.
 */
export function usePostCardMedia({
  postId, currentStatus, appendMedia, deleteMedia, addFiles,
}: {
  postId: string
  currentStatus: PostStatus
  appendMedia: (items: PostMedia[]) => void
  deleteMedia: (mediaId: string) => Promise<void>
  addFiles: (files: File[]) => void
}) {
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
  return { expiredProps }
}
