"use client"

import type { MediaTarget } from "@/lib/networkLimits"
import type { ComponentProps, MouseEvent, ReactNode, RefObject } from "react"
import { useIntl } from "react-intl"
import { Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip"
import { Button } from "@/components/ui/button"
import { ThreadComposer, type ThreadChatPhotos, type ThreadComposerHandle } from "@/components/post/ThreadComposer"
import { ThreadPreview } from "@/components/post/ThreadPreview"
import { ThreadPlusIcon } from "@/components/post/ThreadPlusIcon"
import { addPartLabel } from "@/components/post/PostCardQuickBar"
import { addPartMode } from "@/components/post/postCardActions"
import { NetworkPostCard } from "@/components/post/network-card/NetworkPostCard"
import type { CardPart, CardPlatform } from "@/components/post/network-card/types"
import type { InitialPart } from "@/hooks/useThreadComposer"
import type { PostMedia } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { usePostCardThread } from "@/components/post/usePostCardThread"

type ThreadHandlers = Pick<
  ReturnType<typeof usePostCardThread>,
  | "handleComposerChange"
  | "setThreadValid"
  | "handleUnthread"
  | "saveThread"
  | "handleMediaPickerOpen"
  | "expandThread"
>

/**
 * The thread body both post cards render: the composer while editing, the
 * read preview otherwise. The two cards differ only in the flags below.
 */
export function PostThreadSlot({
  thread,
  composerRef,
  editing,
  composerKey,
  postId,
  sessionId,
  platform,
  mediaCap, mediaTargets,
  maxVideos,
  userName,
  userAvatarUrl,
  verifiedType,
  initialParts,
  previewParts,
  ensurePostId,
  chatPhotos,
  onMediaChanged,
  pictureBadge,
  alwaysExpanded,
  expandable,
  network = null,
  displayName,
  settings,
  counterConnectors,
  mentionConnectionId,
  showDelays = true,
}: {
  thread: ThreadHandlers
  /** The card's handle on the composer (its footer "+" adds parts through it). */
  composerRef: RefObject<ThreadComposerHandle | null>
  /** The composer is mounted (the card is editing its parts). */
  editing: boolean
  /** Rebuilds the composer when the seed source or segment identity changes. */
  composerKey: string
  postId: string | null
  sessionId?: string
  platform: string | null
  /** Media a part takes (the card's cap: its networks' and stored post types', the strictest); else the platform's. */
  mediaTargets?: MediaTarget[]
  mediaCap?: number
  /** Videos a part takes (the card's cap: an Instagram carousel 20, a Reel 1); one by default. */
  maxVideos?: number
  userName?: string | null
  userAvatarUrl?: string | null
  verifiedType?: string | null
  initialParts: InitialPart[]
  previewParts: ComponentProps<typeof ThreadPreview>["parts"]
  /** Creates the backing post before a part's first upload (the chat card). */
  ensurePostId?: () => Promise<string>
  /** The chat card: "From this chat" on each part. */
  chatPhotos?: ThreadChatPhotos
  /** The chat card: a part's files changed on the server, so the chat's image cards are read again. */
  onMediaChanged?: () => void
  /** The chat card: "Put on a background" on a part's image, saved at once; `onChanged` hands the editor the new picture. */
  pictureBadge?: (item: PostMedia, onChanged?: (item: PostMedia) => void) => ReactNode
  /**
   * The chat card shows every part at once (composer and preview); the drafts
   * card shows a collapsed preview and a composer that can collapse itself.
   */
  alwaysExpanded: boolean
  /** Expanding the preview opens the composer. */
  expandable: boolean
  /**
   * The post goes to one account (`oneAccountNetwork`): read mode draws it with
   * that network's card, the host's header standing for its author. Null: our own view.
   */
  network?: CardPlatform | null
  /** The account's display name (the card's later parts name it as its network does). */
  displayName?: string | null
  /** The account's network settings, by the provider's names: the card draws them. */
  settings?: Record<string, unknown> | null
  /** The accounts the text goes to: each part counts against the tightest (unset: the platform's). */
  counterConnectors?: ConnectorResponse[]
  /** The account whose mentions each part's field suggests. */
  mentionConnectionId?: string | null
  /** Shared canonical waits; a session card waits for its backing parts before editing them. */
  showDelays?: boolean
}) {
  if (editing) {
    return (
      <ThreadComposer
        ref={composerRef}
        key={composerKey}
        postId={postId}
        sessionId={sessionId}
        platform={platform}
        mediaCap={mediaCap}
        mediaTargets={mediaTargets}
        maxVideos={maxVideos}
        userName={userName}
        userAvatarUrl={userAvatarUrl}
        verifiedType={verifiedType}
        initialParts={initialParts}
        onChange={(parts) => thread.handleComposerChange(parts, composerKey)}
        onValidityChange={thread.setThreadValid}
        onUnthread={thread.handleUnthread}
        onCollapse={thread.saveThread}
        onMediaPickerOpen={thread.handleMediaPickerOpen}
        // The drafts card's post is saved already: its id is the target.
        ensurePostId={ensurePostId ?? (postId ? async () => postId : undefined)}
        // Every part offers From library; the chat card's get Generate image too, as the composer's do.
        libraryEnabled
        librarySurface={ensurePostId ? "studio_thread" : "drafts_thread"}
        aiImageEnabled={Boolean(ensurePostId)}
        chatPhotos={chatPhotos}
        onMediaChanged={onMediaChanged}
        pictureBadge={pictureBadge}
        alwaysExpanded={alwaysExpanded || undefined}
        counterConnectors={counterConnectors}
        mentionConnectionId={mentionConnectionId}
        showDelays={showDelays}
      />
    )
  }
  if (network) {
    const handle = userName?.replace(/^@/, "") || null
    const cardParts: CardPart[] = previewParts.map((part) => ({ content: part.content, media: part.media, kind: part.kind, delaySeconds: part.delaySeconds }))
    return (
      <NetworkPostCard
        hideAuthor
        hideEngagement
        post={{
          platform: network,
          author: { name: displayName || handle || "", handle, avatarUrl: userAvatarUrl ?? null, verified: verifiedType ?? null },
          parts: cardParts,
          // No like/comment/share row on the user's own post.
          stats: null,
          settings,
        }}
        onOpen={expandable ? thread.expandThread : undefined}
      />
    )
  }
  return (
    <ThreadPreview
      parts={previewParts}
      platform={platform}
      userName={userName}
      userAvatarUrl={userAvatarUrl}
      verifiedType={verifiedType}
      firstPartInCardHeader
      collapsed={alwaysExpanded ? undefined : true}
      alwaysExpanded={alwaysExpanded || undefined}
      onExpand={expandable ? thread.expandThread : undefined}
    />
  )
}

/** The footer "+": make a thread from a single post, or add a part to one. */
export function ThreadAddButton({
  isGhost,
  platform,
  unavailableReason,
  icon,
  disabled,
  onClick,
}: {
  isGhost: boolean
  /** The card's network: its word for a second part, as the composer says it. */
  platform?: string | null
  /** Its network takes no parts (thread_mode none): said in place of its name. */
  unavailableReason?: string | null
  /** In place of the circled plus (the chat card's plain "+", as the composer's add). */
  icon?: ReactNode
  disabled: boolean
  onClick: (e: MouseEvent<HTMLButtonElement>) => void
}) {
  const intl = useIntl()
  const label = unavailableReason ?? (isGhost
    ? intl.formatMessage({ id: "post_studio.thread.ghost_unavailable", defaultMessage: "Not available for ghost posts" })
    : addPartLabel(intl, addPartMode(platform)))
  // Keyed by its label: a label that changes must not leave the old one up.
  return (
    <Tooltip key={label}>
      <TooltipTrigger asChild>
        <span className="inline-flex">
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={label}
            data-testid="post-card-add-part"
            disabled={disabled}
            onClick={onClick}
            className="text-muted-foreground hover:text-foreground"
          >
            {icon ?? <ThreadPlusIcon />}
          </Button>
        </span>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  )
}
