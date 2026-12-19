"use client"

import { useCallback } from "react"
import { useRouter } from "next/navigation"
import analytics from "@/lib/analytics"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { MAX_CHAT_PHOTOS } from "@/components/chat/attachments/chatPhotoRefusal"
import { useCreatePostModal } from "@/components/post/useCreatePostModal"
import { stashStartPhotos } from "@/components/start/startPhotos"
import { START_PATH } from "@/components/studio/agentRoutes"
import { useAccessState } from "@/hooks/useAccessState"
import { useAuth } from "@/hooks/useAuth"
import type { MediaAsset } from "@/services/mediaLibrary"

import type { MediaCreateActions, MediaCreateSurface } from "./MediaCreateMenu"

/**
 * The Media page's two ways to make a post from files: the manual composer,
 * opened here with them attached (Home's own `useCreatePostModal`), or a new
 * agent chat on Home (`/app`, where a chat starts) with them in its composer.
 * A chat message takes at most `MAX_CHAT_PHOTOS`: the rest are named, never
 * dropped silently.
 */
export function useMediaCreate(onPostCreated: () => void): MediaCreateActions & { createPostModal: React.ReactNode } {
  const intl = useIntl()
  const router = useRouter()
  const { user } = useAuth()
  const { isReadOnly } = useAccessState()
  const { openCreatePost, createPostModal, isPreparingPost } = useCreatePostModal(onPostCreated, "other")
  // Home's New post rule: an account to post to (a draft in view mode needs none) and a verified email.
  const canCreatePost = !!user && user.is_email_verified && (user.has_connectors || isReadOnly)

  const createPost = useCallback((assets: MediaAsset[], surface: MediaCreateSurface) => {
    if (assets.length === 0) return
    analytics.capture("media_create_clicked", { target: "composer", surface, count: assets.length })
    // It toasts and rethrows for awaiting callers; nothing awaits here.
    void openCreatePost(undefined, undefined, assets).catch(() => undefined)
  }, [openCreatePost])

  const createInStudio = useCallback((assets: MediaAsset[], surface: MediaCreateSurface) => {
    if (assets.length === 0) return
    analytics.capture("media_create_clicked", { target: "studio", surface, count: assets.length })
    const left = assets.slice(MAX_CHAT_PHOTOS)
    if (left.length) {
      const names = left.slice(0, 3).map((asset) => asset.file_name).join(", ")
      toast.info(
        intl.formatMessage(
          { id: "media_library.studio_left_out", defaultMessage: "{count, plural, one {# file wasn't added} other {# files weren't added}}: a chat message takes up to {max}." },
          { count: left.length, max: MAX_CHAT_PHOTOS },
        ),
        { description: left.length > 3 ? `${names} +${left.length - 3}` : names },
      )
    }
    stashStartPhotos(assets.slice(0, MAX_CHAT_PHOTOS))
    router.push(START_PATH)
  }, [intl, router])

  return { canCreatePost, createPost, createInStudio, createPostModal, isPreparingPost }
}
