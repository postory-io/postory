"use client"

import { useState, useRef, useEffect, useCallback, type ReactNode } from "react"
import { useIntl } from "react-intl"
import { usePublishTask } from "@/components/PublishTaskProvider"
import { useMediaUpload } from "@/hooks/useMediaUpload"
import { MediaGallery } from "@/components/post/MediaGallery"
import { cn } from "@/lib/utils"
import { atHandle, platformName } from "@/lib/platformNames"
import { approvedByAgent, approvedSendAhead, frozenCardMedia } from "@/lib/approvedDelivery"
import { postCardMediaMax, postCardVideoMax, withAudioCap } from "@/lib/networkLimits"
import { useNetworks } from "@/contexts/NetworksContext"
import { ContentCard } from "@/components/post/ContentCard"
import { PostThreadSlot } from "@/components/post/PostThreadSlot"
import { oneAccountNetwork } from "@/components/post/network-card/oneAccount"
import { useXLinkPriceAcknowledgement } from "@/components/post/useXLinkPriceAcknowledgement"
import { containsLink } from "@/lib/xLinks"
import { canThread, canGhost } from "@/types/post"
import { updatePost } from "@/services/posts"
import { ScheduleIndicator } from "@/components/post/ScheduleIndicator"
import { PublishedDeliveries } from "@/components/post/PublishedDeliveries"
import { PostFailureGroupChips } from "@/components/post/PostFailureGroupChips"
import { usePostFailureGroup } from "@/components/post/PostFailureGroupSource"
import { PostVersionsBanner } from "@/components/post/PostVersionsBanner"
import { ReplyTargetLine } from "@/components/post/ReplyTargetLine"
import { draftTargetConnectionIds } from "@/components/post/draftTargets"
import {
  guardFirstPartFor,
  cardMediaRows,
  customizedConnectionIds,
  firstPartOverride,
  liveDeliveryRows,
  partsOverrideFor,
  versionAccountHandles,
} from "@/components/post/scheduleRowInsight"
import { PostCardListMenu } from "@/components/post/PostCardMenu"
import { PostCardListPrimary } from "@/components/post/PostCardListPrimary"
import { PostCardQuickBar, QuickButton, CopyTextButton, addPartLabel } from "@/components/post/PostCardQuickBar"
import { addPartMode, postCardActions, type PostCardPhase } from "@/components/post/postCardActions"
import { ThreadPlusIcon } from "@/components/post/ThreadPlusIcon"
import { ImagePlus, Loader2, RefreshCw, Wand } from "lucide-react"
import { CardMediaCap } from "@/components/post/network-card/mediaCap"
import { PostCardDialogs } from "@/components/post/PostCardDialogs"
import { usePostCardMedia } from "@/components/post/usePostCardMedia"
import { liveMedia } from "@/hooks/media/mediaUploadItems"
import { usePostCardThread } from "@/components/post/usePostCardThread"
import { usePostCardSettings } from "@/components/post/usePostCardSettings"
import { usePostCardBody } from "@/components/post/usePostCardBody"
import { usePostCardEditVersion } from "@/components/post/usePostCardEditVersion"
import { usePostCardActions } from "@/components/post/usePostCardActions"
import type { Post, PostMedia, PostStatus } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import { accountPublishCharLimit } from "@/components/post/sessionPostLimits"
import type { ScheduledPost } from "@/types/scheduled-post"
import { useGhostDisabledReason } from "@/components/post/useGhostDisabledReason"

interface PostCardProps {
  post: Post
  currentStatus: PostStatus
  onPostChange: () => void
  connectors?: ConnectorResponse[]
  className?: string
  scheduledPosts?: ScheduledPost[]
  /**
   * The calendar card's vocabulary, from the posts list: its source strip
   * across the top, stacked avatars for a post on several accounts, a
   * status glyph.
   */
  vocabulary: PostCardVocabulary
}

export interface PostCardVocabulary {
  /** The status strip over the account; given the card's live ghost setting. */
  topStrip?: ReactNode | ((state: { ghost: boolean }) => ReactNode)
  /** Where the post stands, for its actions (`postCardActions`). */
  phase?: PostCardPhase
  /** Publishing, with a part live and the next one waiting. */
  partlyOut?: boolean
  /** Going out now: what still waits of it can be stopped. */
  canStop?: boolean
  avatar?: ReactNode
  status?: ReactNode
}

/**
 * The posts list's card: a read-only preview (#14). A
 * click anywhere opens the composer (as a Compact row does); its quick buttons
 * and one primary sit in the footer, one "⋯" in the header (`postCardActions`),
 * and its media is capped in height.
 */
export function PostCard({
  post,
  currentStatus,
  onPostChange,
  connectors = [],
  className,
  scheduledPosts,
  vocabulary,
}: PostCardProps) {
  const { formatMessage } = useIntl()
  useNetworks() // re-renders once the catalog lands: the media cap reads it
  const { activeConnectionIdsByPost, dismissFailures } = usePublishTask()
  const activeDirectConnectionIds = [...new Set([...(activeConnectionIdsByPost[post.id] ?? []), ...(post.publishingConnectionIds ?? [])])] // this tab's dispatch, or one still out on load
  const hasActiveDirectDelivery = activeDirectConnectionIds.length > 0
  // Every copy still out waits between its parts: nothing is being sent now, and the status strip says when the rest goes.
  const betweenParts = hasActiveDirectDelivery
    && activeDirectConnectionIds.every((id) => post.publishingDeliveries?.some((d) => d.socialConnectionId === id && d.nextPart))
  const isArchived = currentStatus === "archived"
  // The assistant's edit log names where its composer opened from.
  const assistantCaller = currentStatus === "draft" || isArchived ? "drafts_modal" : "calendar"
  // A direct publish that missed an account archives the post as if it were
  // done. The failures live behind /publish-tasks/failures (the provider keeps
  // them for its own dialog and does not share them), so the card reads them
  // through one shared fetch and shows the misses itself.
  // The Failed tab's draft whose Publish now reached no account carries its misses too.
  const openFailureGroup = usePostFailureGroup(post.id, isArchived || (post.failedDeliveries?.length ?? 0) > 0)
  // Only rows that can still deliver (or still need the user) say where this
  // post goes: a cancelled, skipped or already-published row must not make a
  // one-account post read as multi-account.
  const deliveryRows = liveDeliveryRows(scheduledPosts ?? [])
  // A delivery sending an AI-approved copy (a Fix & Format saved here releases it).
  const frozenDelivery = deliveryRows.some((row) =>
    approvedByAgent(row.approvedDelivery) && approvedSendAhead(row.status))
  const deliveryConnectionIds = Array.from(new Set([
    ...deliveryRows.map((row) => row.socialConnectionId),
    ...activeDirectConnectionIds,
  ]))
  // Queued/in-flight deliveries say where the post goes. A settled post has
  // none — but it still has a history: where it actually went. That history is
  // the card's identity, so
  // an archived or restored multi-account post reads as "Multi-account post"
  // instead of collapsing to the arbitrary primary connection. So does a draft
  // an AI app made for several accounts (its target markers).
  const hasDeliveryContext = deliveryConnectionIds.length > 0
  const identityConnectionIds = hasDeliveryContext
    ? deliveryConnectionIds
    : post.deliveredConnectionIds?.length ? post.deliveredConnectionIds : draftTargetConnectionIds(post, connectors)
  const hasMultipleDeliveryAccounts = identityConnectionIds.length > 1
  const singleDeliveryConnectionId = identityConnectionIds.length === 1
    ? identityConnectionIds[0]
    : null
  // A single-delivery card shows what that account will really get: its thread
  // parts override, else its text override, else the Original.
  const singleDeliveryPartsOverride = partsOverrideFor(post, singleDeliveryConnectionId)
  const effectiveInitialContent =
    firstPartOverride(post, singleDeliveryConnectionId) ?? post.content
  const customizedDeliveryIds = customizedConnectionIds(post)
  const customizedDeliveryCount = identityConnectionIds.filter((id) =>
    customizedDeliveryIds.includes(id),
  ).length
  // Stored versions with no delivery attached (duplicate / moved back to
  // Drafts / restored) are invisible otherwise — name them on the card.
  const versionHandles = hasDeliveryContext || identityConnectionIds.length > 0
    ? []
    : versionAccountHandles(post, connectors)
  const [editedContent, setEditedContent] = useState(effectiveInitialContent)

  const effectiveConnectionId = singleDeliveryConnectionId ?? post.socialConnectionId
  const activeVerifiedType = connectors.find(c => c.id === post.socialConnectionId)?.verified_type ?? null
  const deliveryConnector = singleDeliveryConnectionId
    ? connectors.find((connector) => connector.id === singleDeliveryConnectionId)
    : undefined
  const displayPlatform = hasMultipleDeliveryAccounts
    ? null
    : (deliveryConnector?.platform ?? post.socialConnectionPlatform)
  const displayUsername = deliveryConnector ? deliveryConnector.platform_username : post.socialConnectionUsername
  const displayAvatarUrl = deliveryConnector ? deliveryConnector.platform_avatar_url : post.socialConnectionAvatarUrl
  const displayVerifiedType = deliveryConnector?.verified_type ?? activeVerifiedType
  // One account: the body is drawn as that network shows it; several or none: our own card.
  // A card not yet out reads "now" (its icons carry no counts); a published one has its own dates.
  const cardUnsent = (currentStatus === "draft" || currentStatus === "scheduled") && !post.publishedAt
  const cardNetwork = oneAccountNetwork(hasMultipleDeliveryAccounts ? identityConnectionIds.length : effectiveConnectionId ? 1 : 0, displayPlatform)
  const displayName = (deliveryConnector ?? connectors.find((connector) => connector.id === post.socialConnectionId))?.platform_display_name ?? null
  // The header's name: a Discord server has no handle and goes by its name, never by the signed-in user's.
  const headerName = displayUsername || (hasMultipleDeliveryAccounts || !effectiveConnectionId ? undefined : displayName || platformName(displayPlatform))
  // The one account this card's copy goes to, measured against its own limit
  // (a free X account: 280), as the composer and the publisher do.
  const limitConnector = hasMultipleDeliveryAccounts
    ? undefined
    : deliveryConnector ?? connectors.find((connector) => connector.id === post.socialConnectionId)
  const displayCharLimit = limitConnector ? accountPublishCharLimit(limitConnector) : undefined
  // The most media the card takes: each account's network and stored post type
  // from the catalog (an Instagram carousel 20, a Reel 1, X 4), the strictest.
  const mediaCapIds = hasMultipleDeliveryAccounts ? identityConnectionIds : [effectiveConnectionId]
  const mediaTargets = mediaCapIds.map((id) => connectors.find((connector) => connector.id === id) ?? displayPlatform)
  const postTypes = mediaCapIds.map((id) => id ? post.perConnectionSettings?.[id]?.networkSettings?.post_type : undefined)
  const cardMediaMax = Math.min(...mediaTargets.map((target, index) => postCardMediaMax(target, postTypes[index])))
  const cardVideoMax = Math.min(...mediaTargets.map((target, index) => postCardVideoMax(target, postTypes[index])))
  const threadingAllowed = canThread(displayPlatform)
  /**
   * Whose copy this card is showing. Two cases, one line:
   * stored versions with no delivery at all, and a card that shows ONE account's
   * own parts.
   */
  const bannerHandles =
    versionHandles.length > 0
      ? versionHandles
      : singleDeliveryPartsOverride && !isArchived && deliveryConnector?.platform_username
        // String(): fresh primitives, so the React Compiler never takes atHandle for a
        // mutation of deliveryConnector (it skipped PostCard: displayPlatform's memo).
        ? [atHandle(String(deliveryConnector.platform_username), String(deliveryConnector.platform))]
        : []

  // The card shares the composer's explicit publication-price acknowledgement.
  const [xLinkBlockOpen, setXLinkBlockOpen] = useState(false)
  const lastSavedContent = useRef(effectiveInitialContent)
  const { editVersionRef, trackSaved, latestPost } = usePostCardEditVersion(post)

  // Read only here: the composer edits a thread's parts.
  const thread = usePostCardThread({
    isThread: post.isThread,
    editable: false,
    saveParts: null,
    onSaved: onPostChange,
  })
  // "Post to …" prices the account it publishes to, one of the card's or not.
  const confirmConnectorState = useState<ConnectorResponse | null>(null)
  const postToTargetId = confirmConnectorState[0]?.id
  const priceTargetIds = postToTargetId ? [postToTargetId]
    : identityConnectionIds.length > 0 ? identityConnectionIds : post.socialConnectionId ? [post.socialConnectionId] : []
  const xLinkPrice = useXLinkPriceAcknowledgement({
    enabled: true, proactive: false, loadPrice: xLinkBlockOpen,
    eligibleIds: post.replyTo ? [] : priceTargetIds.filter((id) =>
      connectors.find((connector) => connector.id === id)?.platform === "x"
      && containsLink(guardFirstPartFor({ post, targetConnectionId: id, cardEditsConnectionId: singleDeliveryConnectionId, onScreenFirstPart: editedContent }))),
    targetCount: priceTargetIds.length,
    setOpen: setXLinkBlockOpen,
  })
  const { showThreadBody, saveThread } = thread

  const {
    media,
    uploads,
    addFiles,
    retryUpload,
    cancelUpload,
    deleteMedia: handleDeleteMedia,
    reorderMedia: handleReorder,
    syncMedia,
    appendMedia,
  } = useMediaUpload(post.id, post.media || [], undefined, cardMediaMax, cardVideoMax)
  // A frozen delivery's approved attachments, in the approved order (a TikTok
  // confirmation's reordered photos; one that went out too). Its own read of the rows: passing
  // deliveryRows makes the React Compiler skip PostCard (displayPlatform's memo).
  const frozenMedia = frozenCardMedia(cardMediaRows(scheduledPosts ?? []), singleDeliveryConnectionId)
  // A TikTok photo delivery's cover, marked where it sits in the delivered order.
  const coverMediaId = (frozenMedia?.length ?? 0) > 1
    ? cardMediaRows(scheduledPosts ?? []).find((r) => r.socialConnectionId === singleDeliveryConnectionId)?.photoCoverMediaId
    : undefined
  const coverBadge = coverMediaId
    ? (item: PostMedia) => item.id === coverMediaId ? (
        <span data-testid="media-cover" className="pointer-events-none absolute left-1 top-1 rounded bg-black/65 px-1 text-[9.5px] font-semibold leading-[15px] text-white">
          {formatMessage({ id: "calendar.card.cover", defaultMessage: "Cover" })}
        </span>
      ) : null
    : undefined

  useEffect(() => {
    const nextContent = firstPartOverride(post, singleDeliveryConnectionId) ?? post.content
    if (nextContent !== lastSavedContent.current) {
      setEditedContent(nextContent)
      lastSavedContent.current = nextContent
    }
  }, [post.content, post.perConnectionSettings, singleDeliveryConnectionId])

  const settings = usePostCardSettings({
    source: post,
    effectiveConnectionId,
    save: (patch) => updatePost(post.id, patch).then((updated) => {
      trackSaved(updated)
      return updated
    }),
  })
  const { editedIsGhost, handleGhostChange } = settings

  useEffect(() => {
    syncMedia(post.media || [])
  }, [post.media, syncMedia])

  const { mergeSettingsFromServer } = settings
  const mergeSavedPost = useCallback((next: Post) => {
    trackSaved(next)
    mergeSettingsFromServer(next)
    // The owner's saved Fix & Format released a frozen delivery on the server: re-read
    // the rows, or its "Will send" panel stays till a reload.
    if (frozenDelivery) onPostChange()
  }, [trackSaved, mergeSettingsFromServer, frozenDelivery, onPostChange])

  const body = usePostCardBody({
    post,
    isArchived,
    displayPlatform,
    editedContent,
    setEditedContent,
    lastSavedContentRef: lastSavedContent,
    singleDeliveryConnectionId,
    singleDeliveryPartsOverride,
    effectiveConnectionId,
    setXLinkBlockOpen,
    xLinkNeedsAcknowledgement: xLinkPrice.needsAcknowledgement,
    setIsSaving: settings.setIsSaving,
    mergeSettingsFromServer: mergeSavedPost,
    saveFailedMessage: formatMessage({ id: "post_studio.post.save_failed", defaultMessage: "Couldn't save post. Try again." }),
    editVersionRef,
    onReload: onPostChange,
  })

  const actions = usePostCardActions({
    post,
    currentStatus,
    onPostChange,
    connectors,
    scheduledPosts,
    displayPlatform,
    editedContent,
    showThreadBody,
    singleDeliveryConnectionId,
    settingsMap: settings.settingsMap,
    setXLinkBlockOpen,
    xLinkNeedsAcknowledgement: xLinkPrice.needsAcknowledgement,
    saveThread,
    flushBody: body.flushBody,
    pendingPartsRef: thread.pendingPartsRef,
    confirmConnectorState,
  })

  // Ghost posts are Threads-only, text-only, single-part. The toggle is enabled
  // only when there's no media and we're not threading; clicking persists it.
  const ghostEligible = canGhost(displayPlatform)
  const hasMedia = media.length > 0 || uploads.length > 0
  const ghostDisabledReason = useGhostDisabledReason(showThreadBody, hasMedia)

  // The posts list's card: one action model with the chat card's.
  const previewModel = postCardActions({
    surface: "list",
    phase: vocabulary.phase ?? (currentStatus === "draft" ? "draft" : "scheduled"),
    partlyOut: vocabulary.partlyOut,
    canStop: vocabulary.canStop,
    archived: isArchived,
    canGhost: ghostEligible,
    // Several networks: the composer adds "a comment / post" (its mixed mode).
    canAddPart: hasMultipleDeliveryAccounts || (threadingAllowed && !singleDeliveryPartsOverride),
    canMedia: !showThreadBody,
  })
  // Publish now…, in the primary's ▾ and the "⋯": `actions.publishNow` (its reconnect check first).
  // Deliveries queued on other accounts are asked about first (`PostNowScheduleWarning`).
  const cardAccountIds = identityConnectionIds.length > 0 ? identityConnectionIds : post.socialConnectionId ? [post.socialConnectionId] : []
  const canPostNow = !isArchived && connectors.length > 0 && !hasActiveDirectDelivery && (!!editedContent.trim() || hasMedia)
  const previewPublishNow = canPostNow ? () => actions.publishNow(cardAccountIds) : undefined

  // Defensive: if a ghost post somehow gains media or becomes a thread, clear
  // the ghost flag so we never publish an invalid ghost.
  useEffect(() => {
    if (editedIsGhost && (hasMedia || showThreadBody)) {
      void handleGhostChange(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editedIsGhost, hasMedia, showThreadBody])

  const cardMedia = usePostCardMedia({
    postId: post.id, currentStatus, appendMedia, deleteMedia: handleDeleteMedia, addFiles,
  })
  // A preview's quick buttons: Copy copies; the rest open where the work is done —
  // Recreate the chat drawer over the post with the ask written, media and a part the composer.
  const cardLive = liveMedia(media)
  const mediaCount = cardLive.length
  // An audio file goes alone where the network takes one: Mastodon "1/1", not "1/4".
  const cardCountMax = withAudioCap(cardMediaMax, mediaTargets, cardLive.some((item) => item.mediaType === "audio"))
  const previewQuickBar = (
    <PostCardQuickBar
      order={previewModel.quick}
      slots={{
        media: (
          <QuickButton
            testId="post-card-add-media"
            icon={<ImagePlus className="size-4" aria-hidden />}
            label={formatMessage({ id: "posts.card.add_media", defaultMessage: "Add media" })}
            text={mediaCount > 0 ? <span className="tabular-nums">{mediaCount}/{cardCountMax}</span> : <span className="max-sm:hidden md:pointer-coarse:hidden">{formatMessage({ id: "posts.card.add_media", defaultMessage: "Add media" })}</span>}
            disabled={editedIsGhost}
            hint={editedIsGhost ? formatMessage({ id: "posts.card.ghost_unavailable", defaultMessage: "Not available for ghost posts" }) : null}
            onClick={() => actions.openComposerAt("media")}
          />
        ),
        recreate: (
          <QuickButton
            testId="post-card-recreate"
            icon={<RefreshCw className="size-4" />}
            label={formatMessage({ id: "post_studio.actions.recreate", defaultMessage: "Recreate post" })}
            onClick={actions.handleRecreate}
          />
        ),
        // Fix & format here: the assistant's edit of the card's own copy, saved to the draft.
        // A thread's parts are the composer's to format: this card's edit writes the one body.
        format: (
          <QuickButton
            testId="post-card-format"
            icon={body.isFormatting ? <Loader2 className="size-4 animate-spin" /> : <Wand className="size-4" />}
            label={formatMessage({ id: "posts.card.format", defaultMessage: "Fix & Format" })}
            hint={showThreadBody
              ? formatMessage({ id: "posts.card.format_thread", defaultMessage: "Format a thread in the editor" })
              : editedContent.trim() ? null : formatMessage({ id: "posts.card.format_no_text", defaultMessage: "No text to format" })}
            disabled={body.isFormatting || showThreadBody || !editedContent.trim() || hasActiveDirectDelivery}
            onClick={() => void body.handleFixFormat()}
          />
        ),
        copy: <CopyTextButton text={editedContent} />,
        add_part: (
          <QuickButton
            testId="post-card-add-part"
            icon={<ThreadPlusIcon />}
            label={addPartLabel({ formatMessage }, addPartMode(hasMultipleDeliveryAccounts ? null : displayPlatform))}
            disabled={editedIsGhost}
            hint={editedIsGhost ? formatMessage({ id: "post_studio.thread.ghost_unavailable", defaultMessage: "Not available for ghost posts" }) : null}
            onClick={() => actions.openComposerAt("add_part")}
          />
        ),
      }}
    />
  )
  const previewPrimary = previewModel.primary ? (
    <span className="ml-auto inline-flex">
      <PostCardListPrimary
        action={previewModel.primary}
        post={post}
        rows={scheduledPosts ?? []}
        accountIds={cardAccountIds}
        connectors={connectors}
        actions={actions}
        publishNow={previewPublishNow}
        onXLink={(resume) => xLinkPrice.guard(resume)}
        disabled={hasActiveDirectDelivery}
      />
    </span>
  ) : null

  // A single-delivery card previews that account's own parts when it has them;
  // media stays canonical (an override carries text only).
  const canonicalPreviewParts = [
    { content: post.content, media: post.media || [], delaySeconds: null },
    ...post.segments.map((s) => ({ content: s.content, media: s.media, delaySeconds: s.delaySeconds ?? null })),
  ]
  const previewParts = singleDeliveryPartsOverride
    ? singleDeliveryPartsOverride.map((content, index) => ({
        content,
        media: canonicalPreviewParts[index]?.media ?? [],
        delaySeconds: canonicalPreviewParts[index]?.delaySeconds,
      }))
    : canonicalPreviewParts
  const threadMeta = thread.threadMetaFor(previewParts, previewParts)
  // The account's network settings the card draws (Telegram's link preview off, a toot's warning).
  const cardSettings = effectiveConnectionId ? post.perConnectionSettings?.[effectiveConnectionId]?.networkSettings : undefined
  const threadSlot = showThreadBody ? (
    <PostThreadSlot
      thread={thread}
      composerRef={thread.threadComposerRef}
      editing={false}
      composerKey={post.id}
      postId={post.id}
      platform={displayPlatform}
      // The card's own caps, as its plain-post uploader takes them (R2F-004).
      mediaCap={cardMediaMax}
      mediaTargets={mediaTargets}
      maxVideos={cardVideoMax}
      userName={displayUsername}
      userAvatarUrl={displayAvatarUrl}
      verifiedType={displayVerifiedType}
      initialParts={previewParts}
      previewParts={previewParts}
      alwaysExpanded={false}
      expandable={false}
      network={cardNetwork}
      displayName={displayName}
      settings={cardSettings}
    />
  ) : undefined

  const hasFooterStrip = Boolean(
    (scheduledPosts && scheduledPosts.length > 0) || openFailureGroup,
  )
  // Threads topic tag and X community apply to one account only.
  const showsTopicTag = !hasMultipleDeliveryAccounts && displayPlatform === "threads"
  const showsCommunity = !hasMultipleDeliveryAccounts && displayPlatform === "x" && !showThreadBody

  return (
    <>
      <div className={cn("w-full", hasFooterStrip && "rounded-xl", className)}>
        <ReplyTargetLine replyTo={post.replyTo} className="mb-2" />
        <ContentCard
          preview
          onCardClick={() => actions.setIsScheduleOpen(true)}
          content={editedContent}
          model={post.model}
          isSaving={settings.isSaving}
          className={hasFooterStrip ? "rounded-b-none" : undefined}
          versionsBanner={
            bannerHandles.length > 0 ? (
              <PostVersionsBanner
                handles={bannerHandles}
                onEdit={isArchived ? undefined : () => actions.setIsScheduleOpen(true)}
              />
            ) : undefined
          }
          threadSlot={threadSlot ? <CardMediaCap>{threadSlot}</CardMediaCap> : undefined}
          threadMeta={threadMeta}
          topStrip={typeof vocabulary.topStrip === "function" ? vocabulary.topStrip({ ghost: editedIsGhost }) : vocabulary.topStrip}
          avatarSlot={vocabulary.avatar}
          statusSlot={vocabulary.status}
          headerActions={
            <PostCardListMenu
              post={post}
              order={previewModel.menu}
              top={previewModel.top}
              actions={actions}
              publishNow={previewPublishNow}
              ghost={ghostEligible ? { on: editedIsGhost, disabledReason: ghostDisabledReason, onChange: (value) => void handleGhostChange(value) } : undefined}
            />
          }
          quickBar={previewQuickBar}
          trailingFooterActions={previewPrimary}
          topicTag={showsTopicTag ? settings.editedTopicTag : undefined}
          communityId={showsCommunity ? settings.editedCommunityId : undefined}
          createdAt={post.createdAt}
          // Published: each copy's own "Published …" line sits below, so this one says it is the created date.
          createdLabel={post.publishedAt
            ? formatMessage({ id: "posts.card.created_label", defaultMessage: "Created" })
            : undefined}
          mediaGallery={
            // A frozen delivery with no attachments sends none: no gallery, never the draft's.
            (!showThreadBody && frozenMedia) ? (
              frozenMedia.length > 0 ? <MediaGallery media={frozenMedia} isEditable={false} renderBadge={coverBadge} platform={displayPlatform} /> : undefined
            ) : (!showThreadBody && (media.length > 0 || uploads.length > 0)) ? (
              <MediaGallery
                media={media}
                uploads={uploads}
                onReorder={handleReorder}
                onRetry={retryUpload}
                onCancel={cancelUpload}
                {...cardMedia.expiredProps}
                isEditable={false}
                platform={displayPlatform}
              />
            ) : undefined
          }
          userName={headerName}
          userAvatarUrl={displayAvatarUrl ?? undefined}
          verifiedType={displayVerifiedType}
          platform={displayPlatform}
          network={cardNetwork}
          unsent={cardUnsent}
          cardMedia={!showThreadBody && frozenMedia ? frozenMedia : uploads.length > 0 ? undefined : media}
          cardPostType={cardSettings?.post_type}
          cardSettings={cardSettings}
          charLimit={displayCharLimit}
          deliveryAccountCount={identityConnectionIds.length}
        deliveryAccounts={identityConnectionIds.length > 1 ? identityConnectionIds.flatMap((id) => connectors.find((c) => c.id === id) ?? []) : undefined}
          customizedAccountCount={customizedDeliveryCount}
          onManageDelivery={hasMultipleDeliveryAccounts && !hasActiveDirectDelivery
            ? () => actions.setIsScheduleOpen(true)
            : undefined}
          deliveryContextTitle={hasActiveDirectDelivery && !betweenParts
            ? formatMessage({ id: "posts.card.publishing_title", defaultMessage: "Publishing in progress" })
            : undefined}
          deliveryContextDescription={hasActiveDirectDelivery && !betweenParts
            ? deliveryRows.length > 0
              ? formatMessage(
                  {
                    id: "posts.card.publishing_body_scheduled",
                    defaultMessage:
                      "Sending the selected versions to {count, plural, one {# channel} other {# channels}} now; scheduled deliveries remain unchanged.",
                  },
                  { count: activeDirectConnectionIds.length },
                )
              : formatMessage(
                  {
                    id: "posts.card.publishing_body",
                    defaultMessage: "Sending the selected versions to {count, plural, one {# channel} other {# channels}} now.",
                  },
                  { count: activeDirectConnectionIds.length },
                )
            : undefined}
          // The status strip says it once the list has read the delivery (how far, and when the rest goes).
          deliveryAccountBadge={hasActiveDirectDelivery && !post.publishingDeliveries?.length
            ? formatMessage({ id: "posts.card.publishing_badge", defaultMessage: "Publishing" })
            : undefined}
        />
        {post.publishedDeliveries && (
          <PublishedDeliveries deliveries={post.publishedDeliveries} plugRuns={post.autoPlugRuns} />
        )}
        {scheduledPosts && scheduledPosts.length > 0 && (
          <ScheduleIndicator
            scheduledPosts={scheduledPosts}
            onUpdated={onPostChange}
            post={latestPost}
            connectors={connectors}
            isHistory={isArchived}
            // The Published strip above already lists the copies that went out.
            hidePublished={!!post.publishedDeliveries?.length}
            assistantCaller={assistantCaller}
            hideRetry={previewModel.primary === "retry"}
          />
        )}
        {openFailureGroup && (
          <PostFailureGroupChips
            group={openFailureGroup}
            onRetry={actions.retryFailureGroup}
            onDismiss={dismissFailures}
          />
        )}
      </div>

      <PostCardDialogs
        assistantCaller={assistantCaller}
        post={latestPost}
        connectors={connectors}
        scheduledPosts={scheduledPosts}
        effectiveConnectionId={effectiveConnectionId}
        onPostChange={onPostChange}
        actions={actions}
        rootTextFor={(id) => guardFirstPartFor({ post, targetConnectionId: id, cardEditsConnectionId: singleDeliveryConnectionId, onScreenFirstPart: editedContent })}
        xLinkPrice={xLinkPrice}
        xLinkBlockOpen={xLinkBlockOpen}
        setXLinkBlockOpen={setXLinkBlockOpen}
        // The fix runs in the composer, on the X copy that holds the link.
        onMoveLinkToReply={() => {
          setXLinkBlockOpen(false)
          actions.openComposerAt("move_link")
        }}
      />
    </>
  )
}
