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
import { PostCardFooterActions } from "@/components/post/PostCardFooter"
import { PostThreadSlot, ThreadAddButton } from "@/components/post/PostThreadSlot"
import { oneAccountNetwork } from "@/components/post/network-card/oneAccount"
import { useXLinkPriceAcknowledgement } from "@/components/post/useXLinkPriceAcknowledgement"
import { containsLink, extractLinks, stripLinks } from "@/lib/xLinks"
import { canThread, canGhost } from "@/types/post"
import type { PartInput } from "@/types/post"
import type { InitialPart } from "@/hooks/useThreadComposer"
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
import { PostCardHeaderActions, PostCardListMenu } from "@/components/post/PostCardMenu"
import { PostCardListPrimary } from "@/components/post/PostCardListPrimary"
import { PostCardQuickBar, QuickButton, CopyTextButton, addPartLabel } from "@/components/post/PostCardQuickBar"
import { addPartMode, postCardActions, type PostCardPhase } from "@/components/post/postCardActions"
import { ThreadPlusIcon } from "@/components/post/ThreadPlusIcon"
import { ImagePlus, Loader2, RefreshCw, Wand } from "lucide-react"
import { CardMediaCap } from "@/components/post/network-card/mediaCap"
import { PostCardDialogs } from "@/components/post/PostCardDialogs"
import { usePostCardMedia } from "@/components/post/usePostCardMedia"
import { liveMedia } from "@/hooks/media/mediaUploadItems"
import { useAddPartOnExpand, usePostCardThread } from "@/components/post/usePostCardThread"
import { usePostCardSettings } from "@/components/post/usePostCardSettings"
import { usePostCardBody } from "@/components/post/usePostCardBody"
import { usePostCardEditVersion } from "@/components/post/usePostCardEditVersion"
import { usePostCardAccount, usePostCardActions } from "@/components/post/usePostCardActions"
import type { Post, PostMedia, PostStatus } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import { accountPublishCharLimit } from "@/components/post/sessionPostLimits"
import type { ScheduledPost } from "@/types/scheduled-post"
import { useGhostDisabledReason } from "@/components/post/useGhostDisabledReason"

/* ─── Connected (API-backed) variant ─── */

interface PostCardProps {
  post: Post
  currentStatus: PostStatus
  onPostChange: () => void
  connectors?: ConnectorResponse[]
  className?: string
  scheduledPosts?: ScheduledPost[]
  /**
   * "Link mode": when set, the card is rendered as a pick-target (e.g. inside
   * the calendar's post picker). The header collapses to a single link
   * button wired to this callback; the status toggles and post-to-account
   * kebab are hidden. The body stays fully interactive (edit / schedule / etc.).
   */
  onLink?: () => void
  /** Shows a spinner on the link button while the link request is in flight. */
  linking?: boolean
  /** Tooltip for the link button (defaults to "Select this post"). */
  linkTooltip?: string
  /**
   * The calendar card's vocabulary, from the posts list: its source strip
   * across the top (in place of the header's "via" chip), stacked avatars
   * for a post on several accounts, a status glyph.
   */
  vocabulary?: PostCardVocabulary
}

export interface PostCardVocabulary {
  /** The status strip over the account; given the card's live ghost setting. */
  topStrip?: ReactNode | ((state: { ghost: boolean }) => ReactNode)
  /** Where the post stands, for its actions (`postCardActions`). */
  phase?: PostCardPhase
  avatar?: ReactNode
  status?: ReactNode
  /**
   * The posts list's card is a preview (#14): read
   * only, a click anywhere opens the composer (as a Compact row does); the post
   * card's one action model (`postCardActions`) — the quick buttons and one
   * primary in its footer, one "⋯" in its header; the media capped in height.
   */
  preview?: boolean
}

export function PostCard({
  post,
  currentStatus,
  onPostChange,
  connectors = [],
  className,
  scheduledPosts,
  onLink,
  linking = false,
  linkTooltip,
  vocabulary,
}: PostCardProps) {
  const { formatMessage } = useIntl()
  useNetworks() // re-renders once the catalog lands: the media cap reads it
  const { activeConnectionIdsByPost, dismissFailures } = usePublishTask()
  const activeDirectConnectionIds = [...new Set([...(activeConnectionIdsByPost[post.id] ?? []), ...(post.publishingConnectionIds ?? [])])] // this tab's dispatch, or one still out on load
  const hasActiveDirectDelivery = activeDirectConnectionIds.length > 0
  const isArchived = currentStatus === "archived"
  const preview = !!vocabulary?.preview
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
  // one-account post read as multi-account and lock its text.
  const deliveryRows = liveDeliveryRows(scheduledPosts ?? [])
  // A delivery sending an AI-approved copy (an inline edit releases it).
  const frozenDelivery = deliveryRows.some((row) =>
    approvedByAgent(row.approvedDelivery) && approvedSendAhead(row.status))
  const deliveryConnectionIds = Array.from(new Set([
    ...deliveryRows.map((row) => row.socialConnectionId),
    ...activeDirectConnectionIds,
  ]))
  // Queued/in-flight deliveries gate what the card lets you do (post now,
  // switch account, link). A settled post has none — but it still has a
  // history: where it actually went. That history is the card's identity, so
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
  const { account, setAccount } = usePostCardAccount(post)

  const effectiveConnectionId = singleDeliveryConnectionId ?? account.id
  const activeVerifiedType = connectors.find(c => c.id === account.id)?.verified_type ?? null
  const deliveryConnector = singleDeliveryConnectionId
    ? connectors.find((connector) => connector.id === singleDeliveryConnectionId)
    : undefined
  const displayPlatform = hasMultipleDeliveryAccounts
    ? null
    : (deliveryConnector?.platform ?? account.platform)
  const displayUsername = deliveryConnector ? deliveryConnector.platform_username : account.username
  const displayAvatarUrl = deliveryConnector ? deliveryConnector.platform_avatar_url : account.avatarUrl
  const displayVerifiedType = deliveryConnector?.verified_type ?? activeVerifiedType
  // One account: the body is drawn as that network shows it; several or none: our own card.
  // A card not yet out reads "now" (its icons carry no counts); a published one has its own dates.
  const cardUnsent = (currentStatus === "draft" || currentStatus === "scheduled") && !post.publishedAt
  const cardNetwork = oneAccountNetwork(hasMultipleDeliveryAccounts ? identityConnectionIds.length : effectiveConnectionId ? 1 : 0, displayPlatform)
  const displayName = (deliveryConnector ?? connectors.find((connector) => connector.id === account.id))?.platform_display_name ?? null
  // The header's name: a Discord server has no handle and goes by its name, never by the signed-in user's.
  const headerName = displayUsername || (hasMultipleDeliveryAccounts || !effectiveConnectionId ? undefined : displayName || platformName(displayPlatform))
  // The one account this card's copy goes to, measured against its own limit
  // (a free X account: 280), as the composer and the publisher do.
  const limitConnector = hasMultipleDeliveryAccounts
    ? undefined
    : deliveryConnector ?? connectors.find((connector) => connector.id === account.id)
  const displayCharLimit = limitConnector ? accountPublishCharLimit(limitConnector) : undefined
  // The most media the card takes: each account's network and stored post type
  // from the catalog (an Instagram carousel 20, a Reel 1, X 4), the strictest.
  const mediaCapIds = hasMultipleDeliveryAccounts ? identityConnectionIds : [effectiveConnectionId]
  const mediaTargets = mediaCapIds.map((id) => connectors.find((connector) => connector.id === id) ?? displayPlatform)
  const postTypes = mediaCapIds.map((id) => id ? post.perConnectionSettings?.[id]?.networkSettings?.post_type : undefined)
  const cardMediaMax = Math.min(...mediaTargets.map((target, index) => postCardMediaMax(target, postTypes[index])))
  const cardVideoMax = Math.min(...mediaTargets.map((target, index) => postCardVideoMax(target, postTypes[index])))
  const threadingAllowed = canThread(displayPlatform)
  // Editing the parts here writes the canonical thread. When the card is
  // showing ONE account's own parts, that would throw the version away, so
  // those parts stay read-only and the composer ("Edit versions") owns them.
  const isThreadEditable =
    (currentStatus === "draft" || currentStatus === "scheduled") &&
    singleDeliveryPartsOverride === null
  /**
   * Whose copy this card is showing. Two cases, one line:
   * stored versions with no delivery at all, and a card locked to ONE account's
   * own parts — which cannot be edited or extended here, so without the line
   * the user just sees a thread that refuses to change, with no way in.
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

  // Initial parts: part 1 = {content, media: post.media}; parts 2..N = segments.
  const initialThreadParts: InitialPart[] = post.isThread
    ? [
        { content: post.content, media: post.media || [] },
        ...post.segments.map((s) => ({ segmentId: s.id, content: s.content, media: s.media, delaySeconds: s.delaySeconds ?? null })),
      ]
    : [{ content: post.content, media: post.media || [] }]
  // Stable composer key: only rebuild the composer when entering edit mode or
  // when the server-side thread identity changes (length/ids), not on every keystroke.
  const threadIdentity = post.isThread
    ? `t:${post.id}:${post.segments.map((s) => s.id).join(",")}`
    : `s:${post.id}`
  const saveThreadParts = useCallback(async (parts: PartInput[]) => {
    const editedFrom = editVersionRef.current
    const updated = await updatePost(post.id, { parts, ...(editedFrom ? { expectEditVersion: editedFrom } : {}) })
    trackSaved(updated)
    setEditedContent(updated.content)
    lastSavedContent.current = updated.content
  }, [post.id, setEditedContent, trackSaved, editVersionRef])
  // X: block a link in part 1. Keep editing so the user can move it to a reply.
  const xLinkPriceRef = useRef<ReturnType<typeof useXLinkPriceAcknowledgement> | null>(null)
  const blocksXLinkInFirstPart = useCallback((content: string | undefined, opts?: { silent?: boolean }) => {
    if (displayPlatform === "x" && !post.replyTo && containsLink(content) && xLinkPriceRef.current?.needsAcknowledgement()) {
      if (!opts?.silent) setXLinkBlockOpen(true)
      return true
    }
    return false
  }, [displayPlatform, post.replyTo, setXLinkBlockOpen])
  const thread = usePostCardThread({
    isThread: post.isThread,
    editable: isThreadEditable,
    saveParts: saveThreadParts,
    onSaved: onPostChange,
    blocksFirstPart: blocksXLinkInFirstPart,
    autosaveMs: 1500, // as the Studio card: a reload right after typing keeps parts 2+
    invalidPartMessage: formatMessage({ id: "post_studio.thread.empty_part", defaultMessage: "Fill in or remove the empty post in the thread." }),
    saveFailedMessage: formatMessage({ id: "post_studio.thread.save_failed", defaultMessage: "Couldn't save the thread. Try again." }),
  })
  // "Post to …" prices the account it publishes to, one of the card's or not.
  const confirmConnectorState = useState<ConnectorResponse | null>(null)
  const postToTargetId = confirmConnectorState[0]?.id
  const priceTargetIds = postToTargetId ? [postToTargetId]
    : identityConnectionIds.length > 0 ? identityConnectionIds : account.id ? [account.id] : []
  const xLinkPrice = useXLinkPriceAcknowledgement({
    enabled: true, proactive: false, loadPrice: xLinkBlockOpen,
    eligibleIds: post.replyTo ? [] : priceTargetIds.filter((id) =>
      connectors.find((connector) => connector.id === id)?.platform === "x"
      && containsLink(guardFirstPartFor({ post, targetConnectionId: id, cardEditsConnectionId: singleDeliveryConnectionId, onScreenFirstPart: thread.liveParts?.[0]?.content ?? editedContent }))),
    targetCount: priceTargetIds.length,
    setOpen: setXLinkBlockOpen,
  })
  useEffect(() => { xLinkPriceRef.current = xLinkPrice }, [xLinkPrice])
  const { showThreadBody, threadEditing, saveThread, saveThreadOnLeave, setManualInitialParts } = thread
  // A click on a blank area keeps the card editing (focus goes to body, no
  // blur saves), and navigating away then unmounts it: flush an open thread
  // edit when the card goes away, as SessionPostCard does. The hook
  // skips a leave whose parts equal the composer's seed, so an
  // untouched thread is not written again on the way out.
  const saveThreadOnLeaveRef = useRef(saveThreadOnLeave)
  useEffect(() => {
    saveThreadOnLeaveRef.current = saveThreadOnLeave
  })
  useEffect(() => () => {
    void saveThreadOnLeaveRef.current()
  }, [])
  useAddPartOnExpand(isThreadEditable, thread.isEditingThread, thread.wantAddPartRef, thread.threadComposerRef)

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

  // Once the post is persisted as a thread, drop the manual seed so the composer
  // hydrates from server segments (with their ids + media) on subsequent edits.
  useEffect(() => {
    if (post.isThread) setManualInitialParts(null)
  }, [post.isThread, setManualInitialParts])

  const { mergeSettingsFromServer } = settings
  const mergeSavedPost = useCallback((next: Post) => {
    trackSaved(next)
    mergeSettingsFromServer(next)
    // The owner's saved edit released a frozen delivery on the server: re-read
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
    hasDeliveryContext,
    singleDeliveryConnectionId,
    account,
    setAccount,
    settingsMap: settings.settingsMap,
    seedConnection: settings.seedConnection,
    mergeSettingsFromServer: mergeSavedPost,
    setIsSaving: settings.setIsSaving,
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
  const previewModel = preview ? postCardActions({
    surface: "list",
    phase: vocabulary?.phase ?? (currentStatus === "draft" ? "draft" : "scheduled"),
    archived: isArchived,
    canGhost: ghostEligible,
    // Several networks: the composer adds "a comment / post" (its mixed mode).
    canAddPart: hasMultipleDeliveryAccounts || (threadingAllowed && !singleDeliveryPartsOverride),
    canMedia: !showThreadBody,
  }) : null
  // Publish now…, in the primary's ▾ and the "⋯": `actions.publishNow` (its reconnect check first).
  // Deliveries queued on other accounts are asked about first (`PostNowScheduleWarning`).
  const cardAccountIds = identityConnectionIds.length > 0 ? identityConnectionIds : account.id ? [account.id] : []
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

  // X-link fix: turn the single post into a thread, keeping the link-free text
  // as part 1 (with its media) and moving the extracted link(s) into part 2.
  const convertLinkToThread = () => {
    const links = extractLinks(editedContent)
    thread.startThread([
      { content: stripLinks(editedContent), media: media },
      { content: links.join("\n"), media: [] },
    ])
    setXLinkBlockOpen(false)
  }

  const cardMedia = usePostCardMedia({
    postId: post.id, currentStatus, media, uploads, mediaTargets, maxMedia: cardMediaMax, isGhost: editedIsGhost,
    appendMedia, deleteMedia: handleDeleteMedia, addFiles,
  })
  // A preview's quick buttons: Copy copies; the rest open where the work is done —
  // Recreate the chat drawer over the post with the ask written, media and a part the composer.
  const cardLive = liveMedia(media)
  const mediaCount = cardLive.length
  // An audio file goes alone where the network takes one: Mastodon "1/1", not "1/4".
  const cardCountMax = withAudioCap(cardMediaMax, mediaTargets, cardLive.some((item) => item.mediaType === "audio"))
  const previewQuickBar = previewModel ? (
    <PostCardQuickBar
      order={previewModel.quick}
      slots={{
        media: (
          <QuickButton
            testId="post-card-add-media"
            icon={<ImagePlus className="size-4" aria-hidden />}
            label={formatMessage({ id: "posts.card.add_media", defaultMessage: "Add media" })}
            text={mediaCount > 0 ? <span className="tabular-nums">{mediaCount}/{cardCountMax}</span> : <span className="max-sm:hidden">{formatMessage({ id: "posts.card.add_media", defaultMessage: "Add media" })}</span>}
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
  ) : null
  const previewPrimary = previewModel?.primary ? (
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

  // A preview's tools live in the composer.
  const footerActions = currentStatus === "draft" && !preview ? (
    <PostCardFooterActions
      showThreadBody={showThreadBody}
      isGhost={editedIsGhost}
      mediaCount={liveMedia(media).length}
      maxMedia={cardMediaMax}
      onFiles={addFiles}
      libraryButton={cardMedia.libraryButton}
    />
  ) : null

  // The make-thread / add-post "+" sits at the very end, after the copy button.
  // Hidden while the card shows one account's own parts — those are edited in
  // the composer, so building a thread here would write over the wrong copy.
  const threadAddButton =
    currentStatus === "draft" && threadingAllowed && !singleDeliveryPartsOverride && !preview ? (
    <ThreadAddButton
      isGhost={editedIsGhost}
      platform={displayPlatform}
      disabled={editedIsGhost}
      onClick={() => thread.handleAddPart({ content: editedContent, media: media })}
    />
  ) : null

  // Build the thread slot (edit composer or read preview) + meta.
  const composerInitialParts = thread.manualInitialParts ?? initialThreadParts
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
  const threadMeta = thread.threadMetaFor(composerInitialParts, previewParts)
  // The account's network settings the card draws (Telegram's link preview off, a toot's warning).
  const cardSettings = effectiveConnectionId ? post.perConnectionSettings?.[effectiveConnectionId]?.networkSettings : undefined
  const threadSlot = showThreadBody ? (
    <PostThreadSlot
      thread={thread}
      composerRef={thread.threadComposerRef}
      editing={threadEditing}
      composerKey={thread.manualInitialParts ? `manual:${post.id}` : threadIdentity}
      postId={post.id}
      platform={displayPlatform}
      // The card's own caps, as its plain-post uploader takes them (R2F-004).
      mediaCap={cardMediaMax}
      mediaTargets={mediaTargets}
      maxVideos={cardVideoMax}
      userName={displayUsername}
      userAvatarUrl={displayAvatarUrl}
      verifiedType={displayVerifiedType}
      initialParts={composerInitialParts}
      previewParts={previewParts}
      alwaysExpanded={false}
      expandable={isThreadEditable && !preview}
      network={cardNetwork}
      displayName={displayName}
      settings={cardSettings}
    />
  ) : undefined

  const hasFooterStrip = Boolean(
    (scheduledPosts && scheduledPosts.length > 0) || openFailureGroup,
  )
  // Archived posts are a record of what went out — never an editor; a preview never edits in place.
  const bodyReadOnly = showThreadBody || hasMultipleDeliveryAccounts || isArchived || preview
  // A preview's account, topic and community are the composer's to change.
  const editsInPlace = !preview
  // Threads topic tag and X community / share flag apply to one account only.
  const showsTopicTag = !hasMultipleDeliveryAccounts && displayPlatform === "threads"
  const showsCommunity = !hasMultipleDeliveryAccounts && displayPlatform === "x" && !showThreadBody

  return (
    <>
      <div
        className={cn("w-full", hasFooterStrip && "rounded-xl", className)}
        onBlur={thread.onCardBlur}
      >
        <ReplyTargetLine replyTo={post.replyTo} className="mb-2" />
        <ContentCard
          preview={preview}
          onCardClick={preview ? () => actions.setIsScheduleOpen(true) : undefined}
          content={editedContent}
          model={post.model}
          isSaving={settings.isSaving || thread.isThreadSaving}
          className={hasFooterStrip ? "rounded-b-none" : undefined}
          onContentChange={bodyReadOnly ? undefined : setEditedContent}
          onBlur={bodyReadOnly ? undefined : body.handleBlur}
          versionsBanner={
            bannerHandles.length > 0 ? (
              <PostVersionsBanner
                handles={bannerHandles}
                onEdit={isArchived ? undefined : () => actions.setIsScheduleOpen(true)}
              />
            ) : undefined
          }
          threadSlot={preview && threadSlot ? <CardMediaCap>{threadSlot}</CardMediaCap> : threadSlot}
          threadMeta={threadMeta}
          topStrip={typeof vocabulary?.topStrip === "function" ? vocabulary.topStrip({ ghost: editedIsGhost }) : vocabulary?.topStrip}
          avatarSlot={vocabulary?.avatar}
          statusSlot={vocabulary?.status}
          headerActions={preview && previewModel ? (
            <PostCardListMenu
              post={post}
              order={previewModel.menu}
              top={previewModel.top}
              actions={actions}
              publishNow={previewPublishNow}
              ghost={ghostEligible ? { on: editedIsGhost, disabledReason: ghostDisabledReason, onChange: (value) => void handleGhostChange(value) } : undefined}
            />
          ) : (
            <PostCardHeaderActions
              post={post}
              hideSource={!!vocabulary?.topStrip}
              currentStatus={currentStatus}
              connectors={connectors}
              onLink={onLink}
              linking={linking}
              linkTooltip={linkTooltip}
              editedContent={editedContent}
              hasDeliveryContext={hasDeliveryContext} publishing={hasActiveDirectDelivery}
              activeConnectionId={account.id}
              publishAllCount={hasMultipleDeliveryAccounts ? identityConnectionIds.length : undefined}
              saveThread={saveThread}
              actions={actions}
            />
          )}
          footerActions={footerActions}
          quickBar={previewQuickBar}
          trailingFooterActions={preview ? previewPrimary : threadAddButton}
          topicTag={showsTopicTag ? settings.editedTopicTag : undefined}
          onTopicTagChange={showsTopicTag && editsInPlace ? settings.setTopicTagLocal : undefined}
          onTopicTagBlur={showsTopicTag && editsInPlace ? settings.handleTopicTagBlur : undefined}
          communityId={showsCommunity ? settings.editedCommunityId : undefined}
          onCommunityIdChange={showsCommunity && editsInPlace ? settings.setCommunityIdLocal : undefined}
          onCommunityIdBlur={showsCommunity && editsInPlace ? settings.handleCommunityIdBlur : undefined}
          shareWithFollowers={showsCommunity ? settings.editedShareWithFollowers : undefined}
          onShareWithFollowersChange={showsCommunity && editsInPlace ? settings.handleShareWithFollowersChange : undefined}
          isGhost={editedIsGhost}
          onGhostChange={ghostEligible && editsInPlace && !preview ? handleGhostChange : undefined}
          ghostDisabledReason={ghostDisabledReason}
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
                onDelete={handleDeleteMedia}
                onReorder={handleReorder}
                onRetry={retryUpload}
                onCancel={cancelUpload}
                {...cardMedia.expiredProps}
                isEditable={currentStatus === "draft" && editsInPlace}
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
          connectors={hasDeliveryContext || !editsInPlace ? undefined : connectors}
          onAccountChange={hasDeliveryContext || !editsInPlace ? undefined : actions.handleAccountChange}
          onAccountClear={hasDeliveryContext || !editsInPlace ? undefined : actions.handleAccountClear}
          deliveryAccountCount={identityConnectionIds.length}
        deliveryAccounts={identityConnectionIds.length > 1 ? identityConnectionIds.flatMap((id) => connectors.find((c) => c.id === id) ?? []) : undefined}
          customizedAccountCount={customizedDeliveryCount}
          onManageDelivery={hasMultipleDeliveryAccounts && !hasActiveDirectDelivery
            ? () => actions.setIsScheduleOpen(true)
            : undefined}
          deliveryContextTitle={hasActiveDirectDelivery
            ? formatMessage({ id: "posts.card.publishing_title", defaultMessage: "Publishing in progress" })
            : undefined}
          deliveryContextDescription={hasActiveDirectDelivery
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
            hideRetry={previewModel?.primary === "retry"}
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
        rootTextFor={(id) => guardFirstPartFor({ post, targetConnectionId: id, cardEditsConnectionId: singleDeliveryConnectionId, onScreenFirstPart: thread.liveParts?.[0]?.content ?? editedContent })}
        xLinkPrice={xLinkPrice}
        xLinkBlockOpen={xLinkBlockOpen}
        setXLinkBlockOpen={setXLinkBlockOpen}
        // A preview never edits in place: its fix runs in the composer, on the X copy that holds the link.
        onMoveLinkToReply={preview
          ? () => {
              setXLinkBlockOpen(false)
              actions.openComposerAt("move_link")
            }
          : !showThreadBody ? convertLinkToThread : undefined}
      />
    </>
  )
}
