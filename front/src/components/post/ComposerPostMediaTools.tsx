"use client"

import { useEffect, useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { CreateInChatButton } from "@/components/create/PostCreateInChat"
import { PART_NARROW_LABEL, PartMediaMenu } from "@/components/post/PartCard"
import { useAccessState } from "@/hooks/useAccessState"
import { liveMedia } from "@/hooks/media/mediaUploadItems"
import { attachFromLibrary, type MediaAsset } from "@/services/mediaLibrary"
import { withAudioCap } from "@/lib/networkLimits"
import type { ComposerView } from "@/components/post/composerContext"

/**
 * What the single post's files may do now: its free places, whether new files
 * are shut, and `addFiles` — the one path its Upload and a drop or paste on its
 * card take (a batch past the free places adds what fits and says so).
 */
export function useComposerPostFiles(c: ComposerView) {
  const intl = useIntl()
  const { planFirst } = useAccessState()
  const {
    activeCopyTarget, newPostMedia, newPostUploads, handleAddMedia,
    mediaDisabledForGhost, isPreparingMediaDraft, assistantBusy,
  } = c
  // A failed tile holds no file and takes no place: its Retry checks the limits itself.
  const live = liveMedia(newPostMedia)
  const pending = newPostUploads.filter((u) => u.status !== "error")
  const mediaCount = live.length + pending.length
  // An audio file goes alone where the network takes one: Mastodon "1/1", not "1/4".
  const holdsAudio = live.some((item) => item.mediaType === "audio") || pending.some((upload) => upload.isAudio)
  const maxMedia = withAudioCap(c.composerMaxMedia, c.composerMediaTargets, holdsAudio)
  const freePlaces = Math.max(0, maxMedia - mediaCount)
  // Media is the shared text's: a channel's own version keeps it.
  const onChannelTab = activeCopyTarget !== "shared"
  // No file starts while the assistant works: an answer landing with an upload
  // running is not applied, its credit already spent.
  const mediaBlocked = mediaDisabledForGhost || isPreparingMediaDraft || onChannelTab || assistantBusy
  const addFiles = (files: File[]) => {
    // Before the draft a file lands on is written.
    if (planFirst() || freePlaces <= 0) return
    if (files.length > freePlaces) {
      toast.warning(intl.formatMessage(
        { id: "composer.media.only_more_allowed", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: only {count} more fit this post." },
        { count: freePlaces, dropped: files.length - freePlaces },
      ))
    }
    handleAddMedia(files.slice(0, freePlaces))
  }
  return { mediaCount, maxMedia, freePlaces, onChannelTab, mediaBlocked, addFiles }
}

/**
 * A single post's media tools in its card's bar: "Media ▾" —
 * upload, the library, or (opened from a chat) the chat's photos — and "AI image", on the post's shared media. One
 * number caps all three: the ticked networks' own limit for each one's chosen
 * post type (Instagram's carousel 20, its post 1), never past what the
 * uploader takes.
 */
export function ComposerPostMediaTools({ c }: { c: ComposerView }) {
  const intl = useIntl()
  const {
    newPostMedia, appendLibraryMedia,
    ensureDraftPost, draftPostId, initialPost, sessionId, mediaDisabledForGhost, mediaGhostTooltip,
    isPreparingMediaDraft,
  } = c
  const { mediaCount, maxMedia, freePlaces, onChannelTab, mediaBlocked, addFiles } = useComposerPostFiles(c)
  const mediaPostId = draftPostId ?? initialPost?.id ?? null
  const mediaTooltip = mediaDisabledForGhost
    ? mediaGhostTooltip
    : onChannelTab
      ? intl.formatMessage({ id: "composer.toolbar.media_shared", defaultMessage: "Media is shared by every channel: add it under All channels" })
      : isPreparingMediaDraft
        ? intl.formatMessage({ id: "composer.editor.preparing_media", defaultMessage: "Preparing media upload…" })
        : intl.formatMessage(
            { id: "composer.toolbar.media_limit", defaultMessage: "Up to {count, plural, one {# file} other {# files}} for the ticked channels" },
            { count: maxMedia },
          )

  // A chat's file onto this post, as "From library" puts one.
  const attachResult = async (asset: MediaAsset) => {
    const postId = await ensureDraftPost()
    appendLibraryMedia([await attachFromLibrary(postId, asset.id, { sessionId })])
  }

  // Opened by a card's "Add media" (`initialStep`): this menu open once the post has filled the editor.
  const [menuOpen, setMenuOpen] = useState(false)
  const hydrated = (!initialPost || draftPostId === initialPost.id) && c.planResolved
  const openFirst = c.initialStep === "media" && hydrated && !mediaBlocked && freePlaces > 0
  useEffect(() => {
    if (!openFirst) return
    const frame = requestAnimationFrame(() => {
      if (c.takeInitialStep("media")) setMenuOpen(true)
    })
    return () => cancelAnimationFrame(frame)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [openFirst])

  return (
    <>
      <PartMediaMenu
        open={menuOpen}
        onOpenChange={setMenuOpen}
        mediaCount={mediaCount}
        maxMedia={maxMedia}
        disabled={mediaBlocked}
        tooltip={mediaTooltip}
        onFiles={addFiles}
        library={{
          postId: mediaPostId,
          ensurePostId: ensureDraftPost,
          media: newPostMedia,
          platforms: c.composerMediaTargets,
          sessionId,
          onAttached: appendLibraryMedia,
        }}
        chat={c.chatPostId ? {
          postId: c.chatPostId,
          media: newPostMedia,
          whole: true,
          pick: async (photo) => {
            const added = await c.attachChatPhoto(photo)
            if (added) appendLibraryMedia([added])
            return !!added
          },
        } : undefined}
      />
      {/* Made in a new chat: its files come back here by "Add to post" (`PostChatResults`). */}
      <CreateInChatButton
        kind="image"
        text={() => c.displayedContent}
        media={() => newPostMedia}
        attach={attachResult}
        disabled={mediaBlocked || freePlaces <= 0}
        tooltip={mediaBlocked ? mediaTooltip : undefined}
        label={intl.formatMessage({ id: "composer.toolbar.ai_image", defaultMessage: "AI image" })}
        labelClassName={PART_NARROW_LABEL}
      />
      <CreateInChatButton
        kind="video"
        text={() => c.displayedContent}
        media={() => newPostMedia}
        attach={attachResult}
        disabled={mediaBlocked || freePlaces <= 0}
        tooltip={mediaBlocked ? mediaTooltip : undefined}
        label={intl.formatMessage({ id: "composer.toolbar.ai_video", defaultMessage: "AI video" })}
        labelClassName={PART_NARROW_LABEL}
      />
    </>
  )
}
