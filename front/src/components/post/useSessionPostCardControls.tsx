"use client"

import type { MediaTarget } from "@/lib/networkLimits"
import { useEffect, type ReactNode } from "react"
import { Plus, Wand } from "lucide-react"
import { useIntl } from "react-intl"
import { RiImageAiLine } from "@/components/ui/reactIconsSubset"
import { Hint } from "@/components/ui/tooltip"
import { useChatImageActions } from "@/components/chat/imageMode/ChatImageActionsContext"
import { PostCardMediaMenu } from "@/components/post/PostCardMediaMenu"
import { pickReplacementMedia } from "@/components/post/pickReplacementMedia"
import type { LibraryRestore } from "@/components/post/ExpiredMediaTile"
import type { PostMedia } from "@/types/post"
import { RegenerateControl } from "@/components/post/RegenerateDropdown"
import { ThreadAddButton } from "@/components/post/PostThreadSlot"
import { QuickButton } from "@/components/post/PostCardQuickBar"
import { canGhost } from "@/types/post"
import type { AIModelItem, DropdownOption } from "@/types/reference"
import type { useSessionMediaUpload } from "@/hooks/useSessionMediaUpload"
import type { usePostCardThread } from "@/components/post/usePostCardThread"
import { useGhostDisabledReason } from "@/components/post/useGhostDisabledReason"

interface SessionPostCardControlsOptions {
  mediaTargets?: MediaTarget[]
  activePlatform: string | null
  showThreadBody: boolean
  editedIsGhost: boolean
  onGhostChange: (value: boolean) => void | Promise<void>
  mediaUpload: ReturnType<typeof useSessionMediaUpload>
  onLogin?: () => void
  isProcessing: boolean
  onRegenerate?: () => void
  onRegenerateWithModel?: (model: DropdownOption) => void
  models?: AIModelItem[]
  threadingAllowed: boolean
  /** The shown version's networks take no parts: the "+" stays, off, with this reason. */
  noPartsReason?: string | null
  thread: ReturnType<typeof usePostCardThread>
  /** The shown tab is an account's own version: its "+" adds to that version, never to the shared text. */
  addPart?: () => void
  /** The shown version's network, for the "+" words ("Add comment"). */
  partPlatform?: string | null
  /** An account's tab: media is shared, added on All. */
  accountTab?: boolean
  editedContent: string
  /** The session post: its Generate image and Edit with AI put the ask in the chat composer for it. */
  postId?: string
  /** The Studio session: library copies go onto its shadow as uploads do. */
  sessionId?: string
  /** Format: the post fixed and formatted in place by a chat turn. */
  onFormat?: () => void
  /** "Put on a background" for an image of the gallery (`useCardBackdrop`). */
  backdropButton: (item: PostMedia) => ReactNode
  /** The post holds some text (its own, a part's or an account's version): Format has something to do. */
  hasText?: boolean
}

export function useSessionPostCardControls({
  activePlatform, mediaTargets, showThreadBody, editedIsGhost, onGhostChange, mediaUpload,
  onLogin, isProcessing, onRegenerate, onRegenerateWithModel, models,
  threadingAllowed, noPartsReason, thread, addPart, partPlatform, accountTab = false, editedContent, postId, sessionId, onFormat, hasText = true, backdropButton,
}: SessionPostCardControlsOptions) {
  const { formatMessage } = useIntl()
  const ghostEligible = canGhost(activePlatform)
  const hasMedia = mediaUpload.media.length > 0 || mediaUpload.uploads.length > 0
  const ghostDisabledReason = useGhostDisabledReason(showThreadBody, hasMedia)

  // A media upload or thread makes an existing ghost draft invalid.
  useEffect(() => {
    if (editedIsGhost && (hasMedia || showThreadBody)) {
      void onGhostChange(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editedIsGhost, hasMedia, showThreadBody])

  // The single post's expired tile: Restore from library, Re-upload, Remove.
  const expiredMediaProps: { onReupload?: (id: string) => void; restore?: LibraryRestore } = isProcessing || accountTab ? {} : {
    onReupload: (expiredId) => pickReplacementMedia((files) => {
      void mediaUpload.deleteMedia(expiredId).then(() => mediaUpload.addFiles(files))
    }),
    restore: {
      postId: mediaUpload.resolvedDbPostId,
      ensurePostId: mediaUpload.ensureShadowPost,
      sessionId,
      onRestored: (media, expiredId) => {
        mediaUpload.appendMedia(media)
        void mediaUpload.deleteMedia(expiredId)
      },
    },
  }
  // Generate image and "Edit with AI" on one of the post's images:
  // the ask goes in the chat composer — the words for this post, or the image to edit;
  // the composer is the one place for the words. A thread's parts carry their own dialog.
  const imageActions = useChatImageActions()
  // While the agent's turn runs it stays, greyed, saying why.
  const aiImageEditable = !!imageActions && !!postId && !onLogin && !showThreadBody && !editedIsGhost
  const editWithAiLabel = formatMessage({ id: "composer.media.edit_with_ai", defaultMessage: "Edit with AI" })
  const waitReason = isProcessing
    ? formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
    : null
  /** On each image of the gallery: "Edit with AI". */
  const editWithAi = (item: PostMedia) => aiImageEditable && item.mediaType === "image" && item.status === "uploaded" ? (
    <Hint content={waitReason ?? editWithAiLabel}>
      <button
        type="button"
        data-testid="media-edit-with-ai"
        disabled={isProcessing}
        onClick={(e) => {
          e.stopPropagation()
          imageActions?.forPost(postId as string, item)
        }}
        aria-label={editWithAiLabel}
        className="inline-flex h-9 cursor-pointer items-center gap-1 bg-black/60 px-2 text-xs font-medium text-white opacity-100 transition-opacity hover:bg-black/80 disabled:cursor-not-allowed disabled:bg-black/40 disabled:text-white/60 sm:h-6 sm:opacity-0 sm:group-hover/media:opacity-100 focus-visible:opacity-100 sm:[@media(hover:none)]:h-9 sm:[@media(hover:none)]:opacity-100 @max-[10rem]:h-6 @max-[10rem]:px-1.5"
      >
        <RiImageAiLine className="size-3.5" aria-hidden />
        {/* A small tile (a mosaic's corner on a phone) keeps the icon alone. */}
        <span className="@max-[10rem]:sr-only">{editWithAiLabel}</span>
      </button>
    </Hint>
  ) : null

  /** The gallery's badges on each image: "Put on a background" and "Edit with AI". */
  const imageBadges = (item: PostMedia) => {
    const onBackground = backdropButton(item)
    const edit = editWithAi(item)
    return onBackground || edit ? <span className="absolute right-1 bottom-1 flex gap-1">{onBackground}{edit}</span> : null
  }

  const formatLabel = formatMessage({ id: "posts.card.format", defaultMessage: "Fix & Format" })
  // The card's quick buttons, each where it applies; `PostCardQuickBar` orders them.
  const quickSlots = {
    media: onRegenerate && !showThreadBody ? (
      <PostCardMediaMenu
        mediaUpload={mediaUpload}
        mediaTargets={mediaTargets ?? [activePlatform]}
        sessionId={sessionId}
        postId={postId}
        onLogin={onLogin}
        isProcessing={isProcessing}
        isGhost={editedIsGhost}
        sharedElsewhere={accountTab}
        onGenerate={imageActions && postId && !onLogin ? () => imageActions.forPost(postId) : undefined}
      />
    ) : null,
    recreate: onRegenerate ? (
      <RegenerateControl
        models={models}
        isProcessing={isProcessing}
        onRegenerate={onRegenerate}
        onRegenerateWithModel={onRegenerateWithModel}
      />
    ) : null,
    format: onFormat ? (
      <QuickButton
        testId="post-card-format"
        icon={<Wand className="size-4" />}
        label={formatLabel}
        hint={waitReason ?? (hasText ? null : formatMessage({ id: "posts.card.format_no_text", defaultMessage: "No text to format" }))}
        disabled={isProcessing || !hasText}
        onClick={onFormat}
      />
    ) : null,
    add_part: onRegenerate && (threadingAllowed || noPartsReason) ? (
      <ThreadAddButton
        isGhost={editedIsGhost}
        platform={partPlatform}
        unavailableReason={noPartsReason}
        icon={<Plus className="size-4" />}
        disabled={isProcessing || editedIsGhost || !threadingAllowed}
        onClick={(e) => {
          e.stopPropagation()
          if (addPart) addPart()
          else thread.handleAddPart({ content: editedContent, media: mediaUpload.media })
        }}
      />
    ) : null,
  }

  return { ghostEligible, ghostDisabledReason, quickSlots, expiredMediaProps, imageBadges }
}
