"use client"

import { Clapperboard } from "lucide-react"
import { useIntl } from "react-intl"
import { withAudioCap, type MediaTarget } from "@/lib/networkLimits"
import { AiVideoDialog } from "@/components/media/AiVideoDialog"
import { PostVideoStatusLabel, usePostVideos } from "@/components/media/usePostVideos"
import { Button } from "@/components/ui/button"
import { RiImageAiLine } from "@/components/ui/reactIconsSubset"
import { PartMediaMenu } from "@/components/post/PartCard"
import { liveMedia } from "@/hooks/media/mediaUploadItems"
import { videoFreePlaces } from "@/components/post/libraryPickRules"
import type { useSessionMediaUpload } from "@/hooks/useSessionMediaUpload"

/**
 * A chat post card's media control: the composer's own "Media ▾" (`PartMediaMenu`)
 * on the card's upload state, with Generate image / video with AI… as its extras
 * (the image's ask goes in the chat composer, `onGenerate`). Shut while the agent's turn runs, saying so.
 */
export function PostCardMediaMenu({
  mediaUpload, mediaTargets, sessionId, postId, onLogin, isProcessing, isGhost, sharedElsewhere = false, onGenerate, generateDisabled,
}: {
  mediaUpload: ReturnType<typeof useSessionMediaUpload>
  mediaTargets: MediaTarget[]
  sessionId?: string
  postId?: string
  /** A guest: Upload asks to log in, and the library and chat are not offered. */
  onLogin?: () => void
  isProcessing: boolean
  isGhost: boolean
  /** An account's tab is shown: media is shared by every account, added on All (as the composer). */
  sharedElsewhere?: boolean
  onGenerate?: () => void
  generateDisabled?: boolean
}) {
  const { formatMessage } = useIntl()
  // Generate video with AI…: the dialog for this post, and the videos still being made for it.
  const videos = usePostVideos(onGenerate ? mediaUpload.resolvedDbPostId : null)
  const live = liveMedia(mediaUpload.media)
  const count = live.length
  // A failed tile holds no file and takes no place: its Retry checks the limits itself.
  const pending = mediaUpload.uploads.filter((u) => u.status !== "error")
  // An audio file goes alone where the network takes one: Mastodon "1/1", not "1/4".
  const countMax = withAudioCap(mediaUpload.maxMedia, mediaTargets,
    live.some((item) => item.mediaType === "audio") || pending.some((upload) => upload.isAudio))
  const freePlaces = countMax - count - pending.length
  const reason = isProcessing
    ? formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
    : isGhost
      ? formatMessage({ id: "posts.card.ghost_unavailable", defaultMessage: "Not available for ghost posts" })
      : sharedElsewhere
        ? formatMessage({ id: "composer.toolbar.media_shared", defaultMessage: "Media is shared by every channel: add it under All channels" })
        : null
  const disabled = isProcessing || isGhost || sharedElsewhere || mediaUpload.isCreatingShadow
  // A full post takes no drawn image (it would be refused); a one-image network's image is replaced.
  const full = mediaUpload.maxMedia > 1 && count >= mediaUpload.maxMedia
  const fullReason = full
    ? formatMessage({ id: "posts.card.generate_full", defaultMessage: "This post is full ({max} max). Remove one first." }, { max: mediaUpload.maxMedia })
    : null

  const generate = onGenerate ? [
    {
      testId: "composer-ai-image",
      icon: <RiImageAiLine className="size-4" aria-hidden />,
      label: formatMessage({ id: "posts.card.generate_with_ai", defaultMessage: "Generate image with AI…" }),
      disabled: generateDisabled || full,
      hint: fullReason,
      onSelect: onGenerate,
    },
    {
      testId: "post-card-ai-video",
      icon: <Clapperboard className="size-4" aria-hidden />,
      label: formatMessage({ id: "ai_video.chat.post_card_generate", defaultMessage: "Generate video with AI…" }),
      disabled: generateDisabled,
      onSelect: videos.show,
    },
  ] : undefined

  return (
    // The card under it opens on a click: the menu's own clicks stay here.
    <span className="contents" onClick={(e) => e.stopPropagation()}>
      <PartMediaMenu
        onFiles={mediaUpload.addFiles}
        mediaCount={count}
        maxMedia={countMax}
        pending={pending.length}
        disabled={disabled}
        tooltip={reason ?? undefined}
        onLogin={onLogin}
        library={{
          postId: mediaUpload.resolvedDbPostId,
          ensurePostId: mediaUpload.ensureShadowPost,
          media: mediaUpload.media,
          platforms: mediaTargets,
          surface: "studio_card",
          sessionId,
          onAttached: (attached) => attached.forEach(mediaUpload.appendMedia),
        }}
        chat={postId ? { postId } : undefined}
        extras={generate}
      />
      {videos.status && (
        <Button type="button" variant="ghost" size="sm" onClick={videos.show} data-testid="post-card-video-status"
          className="h-8 gap-1.5 px-2 text-xs text-muted-foreground hover:text-foreground has-[>svg]:px-2">
          <PostVideoStatusLabel status={videos.status} />
        </Button>
      )}
      {videos.mounted && (
        <AiVideoDialog
          source="chat_card"
          {...videos.window}
          target={{ kind: "post", ensurePostId: mediaUpload.ensureShadowPost }}
          freePlaces={videoFreePlaces(freePlaces, mediaUpload.media, mediaTargets)}
          onGenerated={(generation) => {
            if (!generation.placed || !generation.media) return
            // A regenerate took the old video's place there.
            if (generation.replace_media_id) mediaUpload.replaceMedia(generation.replace_media_id, generation.media)
            else mediaUpload.appendMedia(generation.media)
          }}
        />
      )}
    </span>
  )
}
