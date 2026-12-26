"use client"

import { useState, useRef, useEffect, useCallback, useMemo, type MouseEvent, type ReactNode } from "react"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { ContentCard } from "@/components/post/ContentCard"
import { PostThreadSlot } from "@/components/post/PostThreadSlot"
import type { PostMediaResponse } from "@/services/media"
import type { ThreadChatPhotos } from "@/components/post/ThreadComposer"
import { useChatPosts } from "@/components/chat/attachments/ChatPostsContext"
import { oneAccountNetwork } from "@/components/post/network-card/oneAccount"
import { canThread, type PartInput } from "@/types/post"
import type { InitialPart } from "@/hooks/useThreadComposer"
import { uploadedMediaToPostMedia } from "@/hooks/media/mediaUploadItems"
import { getPost } from "@/services/posts"
import { studioMutationError } from "@/lib/studioMutationError"
import { ApiError } from "@/services/api"
import { MediaGallery } from "@/components/post/MediaGallery"
import { useSessionMediaUpload } from "@/hooks/useSessionMediaUpload"
import type { CardFocus, SessionPost, SessionDetail, SessionPostPlacingActions, SessionPostPublishSnapshot } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"
import type { AIModelItem, DropdownOption } from "@/types/reference"
import { usePublishTask } from "@/components/PublishTaskProvider"
import { SessionPostHeaderActions, SessionPostPlacing } from "@/components/post/SessionPostCardHeader"
import { SessionPostCardDialogs } from "@/components/post/SessionPostCardDialogs"
import { PictureToolProvider } from "@/components/post/media/pictureTool"
import { useCardBackdrop } from "@/components/post/useCardBackdrop"
import { useSessionPostCardControls } from "@/components/post/useSessionPostCardControls"
import { accountPublishCharLimit, sessionPostLimits, strictestTextLimit, withContentWarnings } from "@/components/post/sessionPostLimits"
import { SessionPostLimitNotice } from "@/components/post/SessionPostLimitNotice"
import { useAddPartOnExpand, usePostCardThread } from "@/components/post/usePostCardThread"
import { usePostCardSettings, type PostCardSettingsPatch } from "@/components/post/usePostCardSettings"
import { usePlanItemEditor } from "@/components/studio/workspace/usePlanItemEditor"
import { useSessionPostSchedule, type SessionPostUpdateOptions } from "@/components/post/useSessionPostSchedule"
import { useDirectDeliveryCopy } from "@/components/post/useDirectDeliveryCopy"
import { useVersionReachCopy } from "@/components/post/useVersionReachCopy"
import { SHARED_VERSION, useSessionPostVersions } from "@/components/post/useSessionPostVersions"
import { focusCardField, sessionPostIssues } from "@/components/post/sessionPostIssues"
import { CARD_FOCUS_EVENT, CARD_SCHEDULE_EVENT, type CardSchedule } from "@/components/post/cardFocus"
import { accountTarget, reconnectChannel } from "@/components/connectors/reconnect"
import { sharedPartsOf } from "@/lib/accountParts"
import { cardMediaPostId } from "@/lib/sessionPostMedia"
import { isPublishableNetwork, networksSnapshot, postTypeFor, studioMediaMax, studioVideoMax } from "@/lib/networkLimits"
import { platformName } from "@/lib/platformNames"
import { Hint } from "@/components/ui/tooltip"
import { Checkbox } from "@/components/ui/checkbox"
import { networkName } from "@/lib/capabilities"
import { usePublishNowCheck } from "@/components/post/publishNowGuard"
import { FileText, Pencil, Trash2 } from "lucide-react"
import { POST_CARD_MENU_TRIGGER, PostCardMoreMenu, PostCardTopActions, type PostCardMenuItem } from "@/components/post/PostCardMoreMenu"
import { cn } from "@/lib/utils"
import { PostCardQuickBar, CopyTextButton } from "@/components/post/PostCardQuickBar"
import { CardSourceChip } from "@/components/calendar/cards/CardSource"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { useAuth } from "@/hooks/useAuth"
import { SessionAccountPicker } from "@/components/post/SessionAccountPicker"
import { rememberedFields, useLastSettings } from "@/services/lastSettings"
import { SessionPostSettingsPanel, cardAccountSettings, missingSettingReason } from "@/components/post/SessionPostSettingsPanel"
import { useCardTitle } from "@/components/post/useCardTitle"
import { COVER_FIELD, useCoverFile } from "@/components/post/youtubeCover"
import { VerifiedBadge } from "@/components/ui/verified-badge"
import type { ConnectionPlatformSettingsInput } from "@/services/posts"
import { PostCardStatusStrip } from "@/components/post/PostCardStatusStrip"
import { calendarPostUrl } from "@/lib/postsListUrl"
import { placementPhase, placementStatusKind, postCardActions, type PostCardMenuAction } from "@/components/post/postCardActions"
import { placementFor, placementLine } from "@/components/studio/workspace/accountPlacement"
import { commentAtMessage, nextPartAtMessage } from "@/components/post/publishing/threadWait"
import { soonestPart } from "@/lib/nextPart"

/** An account's own one-post text: its one-part version, else its own text (`""` too), else none. */
function ownOnePostText(entry: { contentOverride?: string | null; partsOverride?: string[] | null } | undefined) {
  return entry?.partsOverride?.length === 1 ? entry.partsOverride[0] : entry?.contentOverride
}

/** Delivery statuses whose account the card is no longer for. */
const OFF_DELIVERY = new Set(["cancelled", "skipped", "superseded"])

/** A post saved this long after it was written reads "Edited …" (a write's own saves land within seconds). */
const EDITED_AFTER_MS = 30_000

interface SessionPostCardProps {
  post: SessionPost
  /** Its 1-based number on the board ("Select post 2"). */
  postNumber?: number
  /** The board has two posts or more: the card shows its checkbox. */
  selectable?: boolean
  /** Ticked: the chat's message applies to it (with the other ticked ones). */
  isSelected?: boolean
  isProcessing?: boolean
  /** The checkbox's toggle; the card's body never selects. */
  onToggleSelect?: () => void
  onActionsClick?: () => void
  onRemove?: () => void
  onAddToPost?: () => void | Promise<void>
  onRegenerate?: () => void
  onRegenerateWithModel?: (model: DropdownOption) => void
  models?: AIModelItem[]
  onPostToSocial?: (connectionId: string, expected: SessionPostPublishSnapshot) => Promise<void>
  /** Studio: the card's placing button ("Queue ▾"), drawn in its footer. */ renderPlacing?: (actions: SessionPostPlacingActions) => ReactNode
  /** Studio: Save as draft for a card not saved yet (its top icon), given the card's flush of open edits. */
  onSaveDraft?: (flush: () => Promise<boolean>) => void
  /** Studio: Format (fix & format in place, a chat turn), given the card's flush of open edits. */
  onFormat?: (flush: () => Promise<boolean>) => void
  onPostUpdate?: (session: SessionDetail, options?: SessionPostUpdateOptions) => void
  onQuoteText?: (text: string) => void
  sessionId?: string
  className?: string
  userName?: string
  userAvatarUrl?: string | null
  platform?: string | null
  connectors?: ConnectorResponse[]
  boundConnectionId?: string | null
  onShadowCreated?: (postId: string, dbPostId: string) => void
  onLogin?: () => void
  /**
   * Who wrote the card's post, by the surface it is on (never read from its text):
   * the Studio's agent (`chat`) or a Home session (`session`) — its status strip names it.
   */
  createdVia?: "chat" | "session"
  /** Another user's chat (a read-only view): the card shows the post and changes nothing — no text,
   *  thread, media, version or delivery edit. */
  readOnly?: boolean
}

export function SessionPostCard({
  post,
  postNumber = 0,
  selectable = false,
  isSelected = false,
  isProcessing = false,
  onToggleSelect,
  onRemove,
  onAddToPost,
  onRegenerate,
  onRegenerateWithModel,
  models,
  onPostToSocial, renderPlacing, onSaveDraft, onFormat,
  onPostUpdate,
  onQuoteText,
  sessionId,
  className,
  userName,
  userAvatarUrl,
  platform,
  connectors: givenConnectors = [],
  boundConnectionId,
  onShadowCreated,
  onLogin,
  createdVia = "chat",
  readOnly = false,
}: SessionPostCardProps) {
  const intl = useIntl()
  const { formatMessage, formatList, locale } = intl
  const { user } = useAuth()
  const { activeConnectionIdsByPost } = usePublishTask()
  // The card's main account: the server writes it out on every post — none once the user took
  // every account off it.
  // A card on no account placed since by naming one (scheduled or published on @b): that account lives on its
  // delivery, and the card shows it from its placement — never "No channel" with a Queue.
  const placedId = post.accountsCleared
    ? post.placement?.connectionIds?.[0] ?? Object.keys(post.placement?.sent ?? {})[0] ?? null : null
  const cardMainId = post.accountsCleared ? placedId : post.socialConnectionId ?? boundConnectionId ?? null
  const connectors = useMemo(
    () => withContentWarnings(givenConnectors, (id) => post.perConnectionSettings?.[id]?.networkSettings),
    [givenConnectors, post.perConnectionSettings],
  )
  const schedule = useSessionPostSchedule({ sessionId, post, connectors, primaryId: cardMainId, onPostUpdate })
  const { scheduledRows } = schedule
  const [editedContent, setEditedContent] = useState(post.post)
  const editedContentRef = useRef(post.post)
  const inlineSavePromiseRef = useRef<Promise<boolean> | null>(null)
  // Determine the display account for this post
  const postConnectionId = cardMainId
  const activeDirectConnectionIds = [...new Set([post.savedDraftId, post.dbPostId ?? post.id].flatMap((id) => (id && activeConnectionIdsByPost[id]) || []))] // its "Post to" sends the saved draft, else the shadow
  const hasActiveDirectDelivery = activeDirectConnectionIds.length > 0
  const hasActionableDelivery = scheduledRows.some((row) =>
    ["pending", "publishing", "failed", "reminded"].includes(row.status),
  )
  // A delivery taken off (cancelled, skipped, superseded) no longer puts its account on the card: "only for X"
  // leaves a one-account card, never one still saying "Shared text goes to Threads".
  const deliveryRows = hasActionableDelivery ? scheduledRows.filter((row) => !OFF_DELIVERY.has(row.status)) : []
  const deliveryConnectionIds = Array.from(new Set([
    ...deliveryRows.map((row) => row.socialConnectionId),
    ...activeDirectConnectionIds,
  ]))
  const hasDeliveryContext = deliveryConnectionIds.length > 0
  const sent = hasActiveDirectDelivery || post.placement?.state === "published" || post.placement?.state === "publishing" || !!post.placement?.partial || Object.keys(post.placement?.sent ?? {}).length > 0 // out, going or partly out on any account (a thread waiting on part 2, or failed after part 1): no header placing action
  const hasMultipleDeliveryAccounts = deliveryConnectionIds.length > 1
  const singleDeliveryConnectionId = deliveryConnectionIds.length === 1 ? deliveryConnectionIds[0] : null
  const effectiveConnectionId = singleDeliveryConnectionId ?? postConnectionId
  // A card on no account (accountsCleared) never borrows the chat's account or network: no X badge, no Community.
  const activeConnector = connectors.find(c => c.id === effectiveConnectionId) ??
    (post.accountsCleared ? undefined : connectors.find(c => c.id === boundConnectionId))
  const activePlatform = hasMultipleDeliveryAccounts
    ? null
    : (activeConnector?.platform ?? (post.accountsCleared ? null : platform) ?? post.contentPlatform ?? null)
  const postIsThread = post.isThread || (post.parts != null && post.parts.length > 1)

  // Hydrated per-part media (from the shadow post). Null until fetched.
  const [hydratedParts, setHydratedParts] = useState<InitialPart[] | null>(null)
  // Flush thread edits to the session post (applies parts+media to the shadow).
  // The files of each part as last read or saved: a save that puts one on a part, takes one off or moves one
  // re-reads the chat's image cards, which say where each image is — once the write is done, the background save's
  // too (it tells the card nothing until the editor closes).
  const partFilesRef = useRef<string | null>(null)
  const { refreshMessages } = schedule
  // A running turn's end brings its own.
  const mediaChanged = useCallback(() => { if (!isProcessing) void refreshMessages() }, [isProcessing, refreshMessages])
  const mediaChangedRef = useRef(mediaChanged)
  useEffect(() => { mediaChangedRef.current = mediaChanged }, [mediaChanged])
  const saveSessionParts = useMemo(() => sessionId
    ? async (parts: PartInput[]) => {
        const { updateSessionPost } = await import("@/services/sessions")
        const before = partFilesRef.current
        const saved = await updateSessionPost(sessionId, post.id, { parts })
        const files = JSON.stringify(parts.map((part) => part.mediaIds))
        partFilesRef.current = files
        if (before === null ? parts.some((part) => part.mediaIds.length > 0) : before !== files) mediaChangedRef.current()
        return saved
      }
    : null, [sessionId, post.id])
  const handleSessionSaved = useCallback((session: SessionDetail) => onPostUpdate?.(session), [onPostUpdate])
  const clearHydratedParts = useCallback(() => setHydratedParts(null), [])
  const threadEditable = !isProcessing && !readOnly
  const thread = usePostCardThread({
    isThread: postIsThread,
    editable: threadEditable,
    saveParts: saveSessionParts,
    onSaved: handleSessionSaved,
    onUnthreaded: clearHydratedParts,
    clearSeedOnSave: true,
    hostedInDialog: true,
    autosaveMs: 1500, // a reload right after typing keeps parts 2+ and their media
    invalidPartMessage: formatMessage({ id: "post_studio.thread.empty_part", defaultMessage: "Fill in or remove the empty post in the thread." }),
    saveFailedMessage: formatMessage({ id: "post_studio.thread.save_failed", defaultMessage: "Couldn't save the thread. Try again." }),
  })
  const { showThreadBody, threadEditing, saveThread, saveThreadOnLeave } = thread
  // The posts sheet (below 2xl) unmounts this card on close, and focus moving
  // to its Close button stays inside the sheet's dialog, so no blur saves:
  // flush an open thread edit when the card goes away.
  const saveThreadOnLeaveRef = useRef(saveThreadOnLeave)
  useEffect(() => {
    saveThreadOnLeaveRef.current = saveThreadOnLeave
  }, [saveThreadOnLeave])
  useEffect(() => () => {
    void saveThreadOnLeaveRef.current()
  }, [])
  // An account's own version dropped: it gets the "All" text again (the composer's "Use shared text again").
  const restoreSharedText = async (accountId: string) => {
    if (!sessionId) return
    setIsSaving(true)
    try {
      const { updateSessionPost } = await import("@/services/sessions")
      const updatedSession = await updateSessionPost(sessionId, post.id, {
        connectionContentOverrides: { [accountId]: null },
        connectionPartsOverrides: { [accountId]: null },
      })
      onPostUpdate?.(updatedSession)
    } catch (error) {
      toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.save_failed", defaultMessage: "Couldn't save post. Try again." }), formatMessage))
    } finally {
      setIsSaving(false)
    }
  }
  // "Use shared text again" over the card's own box: what is typed there goes, its save under way lands first.
  const discardBody = async (): Promise<boolean> => {
    const saving = inlineSavePromiseRef.current
    const wrote = saving ? await saving : false
    editedContentRef.current = lastSavedContent.current
    setEditedContent(lastSavedContent.current)
    return wrote
  }
  // An account's own thread version, edited on its tab: saved as that account's parts.
  const saveVersionParts = async (accountId: string, parts: string[], { quiet }: { quiet: boolean }): Promise<boolean> => {
    if (!sessionId) return false
    setIsSaving(true)
    try {
      const { updateSessionPost } = await import("@/services/sessions")
      const updatedSession = await updateSessionPost(sessionId, post.id, {
        connectionPartsOverrides: { [accountId]: parts.map((content) => ({ content })) },
      })
      onPostUpdate?.(updatedSession)
      return true
    } catch (error) {
      // The card left because its post was removed: nothing left to save.
      if (!quiet && !(error instanceof ApiError && error.status === 404)) toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.save_failed", defaultMessage: "Couldn't save post. Try again." }), formatMessage))
      return false
    } finally {
      setIsSaving(false)
    }
  }
  const [isAddingToPost, setIsAddingToPost] = useState(false)
  const [confirmConnector, setConfirmConnector] = useState<ConnectorResponse | null>(null)
  const checkPublishNow = usePublishNowCheck()
  const [reviewConnectionId, setReviewConnectionId] = useState<string | null>(null)
  const lastSavedContent = useRef(post.post)
  // The shadow was born under the open composer (its first upload made it):
  // keep that composer mounted until the edit ends. Re-keying it to the
  // hydrated seed remounted it from a fetch taken before the file landed, so
  // the first file vanished until a reload.
  const [shadowBornInEdit, setShadowBornInEdit] = useState(false)
  if (shadowBornInEdit && !threadEditing) setShadowBornInEdit(false)
  const [keptComposerKey, setKeptComposerKey] = useState<string | null>(null)
  if (keptComposerKey && !threadEditing) setKeptComposerKey(null)
  const chatPosts = useChatPosts()

  // Once saved, the card (its parts and media) is its saved draft — later saves copy no media across; else its shadow.
  const cardPostId = cardMediaPostId(post)
  // The card's media go to every account it is for: the strictest network's cap from the catalog (Instagram 20, X 4).
  const cardAccountIds = new Set([
    ...deliveryConnectionIds,
    ...(activeConnector ? [activeConnector.id] : []),
    ...Object.entries(post.perConnectionSettings ?? {}).filter(([, s]) => s?.target).map(([id]) => id),
  ])
  // Each within its stored post type (an Instagram Reel: one video), as a posts-list card is.
  const cardAccounts = connectors.filter((c) => cardAccountIds.has(c.id))
  const mediaTargets = cardAccounts.length > 0 ? cardAccounts : [activePlatform]
  const capPostTypes = cardAccounts.length > 0
    ? cardAccounts.map((c) => post.perConnectionSettings?.[c.id]?.postType)
    : [activeConnector ? post.perConnectionSettings?.[activeConnector.id]?.postType : undefined]
  const cardMediaMax = studioMediaMax(mediaTargets, capPostTypes)
  const cardVideoMax = studioVideoMax(mediaTargets, capPostTypes) // an Instagram carousel takes several videos; a Reel, X, Bluesky, LinkedIn one
  const mediaUpload = useSessionMediaUpload(
    sessionId || "",
    post.id,
    cardPostId,
    useCallback((dbPostId: string) => {
      setShadowBornInEdit(true)
      onShadowCreated?.(post.id, dbPostId)
    }, [post.id, onShadowCreated]),
    `${schedule.closedCount}:${post.mediaRev ?? 0}`, // a closed delivery, or chat photos put on the card
    cardMediaMax,
    cardVideoMax,
    mediaChanged,
    post.readOnlyMedia?.media,
  )

  // The carousel's own controls on the read card: the shown slide moved or removed, as the gallery's
  // arrows and X do; a file the card does not show (expired) keeps its place at the end.
  const cardMediaEdit = {
    onReorder: (ids: string[]) => mediaUpload.reorderMedia([...ids, ...mediaUpload.media.map((m) => m.id).filter((id) => !ids.includes(id))]),
    onRemove: mediaUpload.deleteMedia,
  }

  // A thread's parts hold their own copy of the media, for the card's reading.
  const { putPicture: savePicture } = mediaUpload
  const putPicture = useCallback(async (mediaId: string, assetId: string) => {
    const saved = await savePicture(mediaId, assetId)
    setHydratedParts((parts) => parts && parts.map((part) => ({ ...part, media: part.media?.map((m) => m.id === saved.id ? saved : m) })))
    return saved
  }, [savePicture])

  const versions = useSessionPostVersions({
    post, connectors, primaryId: postConnectionId, scheduledRows, sendingIds: activeDirectConnectionIds,
    // Leaving an edited tab saves it first: an open thread editor, and the text typed on it.
    beforeLeaveEditable: async () => (await saveThread()) && (await handleBlur()),
    // A one-post card's media is the post's: an own version of several parts shows it on part 1, as it publishes.
    partMedia: showThreadBody ? hydratedParts?.map((part) => part.media) : [mediaUpload.media],
    onUseShared: sessionId && !readOnly ? restoreSharedText : undefined,
    onSaveParts: sessionId && !readOnly ? saveVersionParts : undefined,
    canEdit: !!sessionId && !readOnly,
    locked: isProcessing,
    mediaCap: cardMediaMax,
    bodyText: () => editedContentRef.current,
    discardBody,
  })
  // Several accounts: the card edits the shared text on All, an account's own text on its tab
  // (saved as that account's version), never the one account a delivery is queued on.
  const textConnectionId = versions.count ? versions.editingAccountId ?? null : singleDeliveryConnectionId
  // The version the typed text belongs to: the tab it was typed on, never the one shown when its save
  // runs (shared text typed in a tab switch's window was saved as Threads' own version).
  const editedForRef = useRef<string | null>(textConnectionId)
  const shownConnector = (versions.count ? connectors.find((c) => c.id === versions.activeAccountId) : undefined) ?? activeConnector // several accounts: the shown tab's, never the one delivery queued elsewhere
  const shownPlatform = versions.count ? (shownConnector?.platform ?? activePlatform) : activePlatform

  // Hydrate per-part media from the card's post (source of truth) when showing a thread. Text-only parts otherwise.
  // A read-only view: the owner's parts the session read returned, never the owner-only read.
  const readOnlyRead = !!post.readOnlyMedia
  const readOnlyParts = post.readOnlyMedia?.parts ?? null
  const [readOnlyPartsShown, setReadOnlyPartsShown] = useState<typeof readOnlyParts>(null)
  if (showThreadBody && readOnlyParts && readOnlyParts !== readOnlyPartsShown) {
    setReadOnlyPartsShown(readOnlyParts)
    setHydratedParts(readOnlyParts.map((part) => ({ ...part, media: part.media.map(uploadedMediaToPostMedia) })))
  }
  useEffect(() => {
    if (!showThreadBody || !cardPostId || readOnlyRead) return
    let cancelled = false
    getPost(cardPostId)
      .then((fresh) => {
        if (cancelled) return
        const parts: InitialPart[] = [
          { content: fresh.content, media: fresh.media || [] },
          ...fresh.segments.map((s) => ({ segmentId: s.id, content: s.content, media: s.media, delaySeconds: s.delaySeconds ?? null })),
        ]
        partFilesRef.current = JSON.stringify(parts.map((part) => part.media.map((item) => item.id)))
        setHydratedParts(parts)
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
    // mediaRev: an image put on, replaced or taken off from the chat changes no text (updatedAt stays).
  }, [showThreadBody, cardPostId, post.updatedAt, post.mediaRev, schedule.closedCount, readOnlyRead])

  useAddPartOnExpand(threadEditable, thread.isEditingThread, thread.wantAddPartRef, thread.threadComposerRef)

  // Sync local state when post is updated externally (e.g., via chat/AI)
  useEffect(() => {
    // A stored `""` is the account's own blank (an Instagram/Facebook caption);
    // only null/undefined inherits the shared text.
    // An agent edit stores one account's own one-post version as one part (`partsOverride`), which wins as
    // in the version tabs.
    const ownText = textConnectionId ? ownOnePostText(post.perConnectionSettings?.[textConnectionId]) : undefined
    const nextContent = typeof ownText === "string" ? ownText : post.post
    if (nextContent !== lastSavedContent.current) {
      setEditedContent(nextContent)
      editedContentRef.current = nextContent
      lastSavedContent.current = nextContent
    }
  }, [post.post, post.perConnectionSettings, textConnectionId])

  const settings = usePostCardSettings({
    source: post,
    fallbackConnectionId: boundConnectionId,
    effectiveConnectionId: (versions.count ? versions.activeAccountId ?? postConnectionId : effectiveConnectionId) ?? null, // several accounts: the shown tab's settings ("All": the main one's)
    save: sessionId
      ? async (patch: PostCardSettingsPatch) => {
          const { updateSessionPost } = await import("@/services/sessions")
          const updatedSession = await updateSessionPost(sessionId, post.id, patch)
          onPostUpdate?.(updatedSession)
        }
      : null,
    isLocked: isProcessing,
  })
  const { editedIsGhost, handleGhostChange, setIsSaving } = settings
  const activeConnId = effectiveConnectionId ?? null

  // The card's accounts as its picker ticks them: its main one, then each marked
  // version — the accounts Queue, Publish now and Save act on (`placingAccountIds`).
  const targetIds = Object.entries(post.perConnectionSettings ?? {}).filter(([, entry]) => entry?.target).map(([id]) => id)
  // An account a delivery is queued on, publishing or out on stays ticked: said why, never unticked.
  const queuedWord = formatMessage({ id: "posts.card.account_locked_queued", defaultMessage: "Queued — change it in the editor" })
  const publishingWord = formatMessage({ id: "composer.channels.state_publishing", defaultMessage: "Publishing now" })
  const publishedWord = formatMessage({ id: "posts.card.account_locked_published", defaultMessage: "Published" })
  const lockedAccounts: Record<string, string> = {}
  const lock = (id: string, why: string) => { if (!lockedAccounts[id] || why !== queuedWord) lockedAccounts[id] = why }
  for (const row of scheduledRows) {
    if (row.status === "pending" || row.status === "reminded") lock(row.socialConnectionId, queuedWord)
    else if (row.status === "publishing") lock(row.socialConnectionId, publishingWord)
    else if (row.status === "published") lock(row.socialConnectionId, publishedWord)
  }
  const cardPlacement = post.placement
  if (cardPlacement?.state === "queued" || cardPlacement?.state === "scheduled") cardPlacement.connectionIds.forEach((id) => lock(id, queuedWord))
  if (cardPlacement?.state === "publishing") cardPlacement.connectionIds.forEach((id) => lock(id, publishingWord))
  if (cardPlacement?.state === "published") cardPlacement.connectionIds.forEach((id) => lock(id, publishedWord))
  for (const [id, state] of Object.entries(cardPlacement?.sent ?? {})) lock(id, state === "publishing" ? publishingWord : publishedWord)
  activeDirectConnectionIds.forEach((id) => lock(id, publishingWord))
  const selectedIds = [...new Set([...(cardMainId ? [cardMainId] : []), ...targetIds, ...Object.keys(lockedAccounts)])]
    .filter((id) => connectors.some((c) => c.id === id))
  const selectedConnectors = selectedIds.flatMap((id) => connectors.find((c) => c.id === id) ?? [])
  // What each account last went out with: a setting the post leaves unset takes it (TikTok's audience).
  const lastSettings = useLastSettings(selectedConnectors)
  const handleAccountsChange = async (ids: string[]) => {
    if (!sessionId) return
    if (!(await handleBlur()) || !(await flushVersion()) || !(await cardTitle.flush())) return
    setIsSaving(true)
    try {
      for (const id of ids) if (!selectedIds.includes(id)) settings.seedConnection(id)
      const { updateSessionPost } = await import("@/services/sessions")
      // Its main account first while it stays ticked: the server keeps it the main one.
      const ordered = cardMainId && ids.includes(cardMainId) ? [cardMainId, ...ids.filter((id) => id !== cardMainId)] : ids
      const updatedSession = await updateSessionPost(sessionId, post.id, { targetConnectionIds: ordered })
      onPostUpdate?.(updatedSession)
    } catch (error) {
      toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.change_account_failed", defaultMessage: "Failed to change channel" }), formatMessage))
    } finally {
      setIsSaving(false)
    }
  }
  const saveAccountSettings = async (accountId: string, input: ConnectionPlatformSettingsInput): Promise<boolean> => {
    if (!sessionId) return false
    setIsSaving(true)
    try {
      const { updateSessionPost } = await import("@/services/sessions")
      const updatedSession = await updateSessionPost(sessionId, post.id, { connectionPlatformSettings: { [accountId]: input } })
      onPostUpdate?.(updatedSession)
      return true
    } catch (error) {
      toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.setting_failed", defaultMessage: "Couldn't save setting. Try again." }), formatMessage))
      return false
    } finally {
      setIsSaving(false)
    }
  }
  // The one account's title, edited on the card with the description; locked as its settings are.
  const onlyAccount = !versions.count && selectedConnectors.length === 1 ? selectedConnectors[0] : undefined
  const onlyLock = onlyAccount ? lockedAccounts[onlyAccount.id] : undefined
  const cardTitle = useCardTitle({
    post,
    account: sessionId && !readOnly && (!onlyLock || onlyLock === queuedWord) ? onlyAccount : undefined,
    mainId: cardMainId,
    save: saveAccountSettings,
  })
  // Changed after it was written (an edit, a rewrite): the card dates it by that, "Edited 1m ago".
  const edited = !!post.updatedAt && !!post.createdAt
    && new Date(post.updatedAt).getTime() - new Date(post.createdAt).getTime() > EDITED_AFTER_MS
  const handleScheduleClick = async (reviewId: string | null = null, scheduleAll = false, publishNow = false, at?: string) => {
    const typedSettings = cardTitle.withDraft(post.perConnectionSettings) // read before the saves below
    await schedule.openSchedule(saveThread, async () => (await handleBlur()) && (await flushVersion()) && (await cardTitle.flush()), (dbPostId) => ({
      id: dbPostId,
      content: editedContent,
      segments: [],
      isThread: showThreadBody && (post.parts?.length ?? 0) > 1,
      status: "draft",
      model: post.model ?? null,
      socialConnectionId: cardMainId,
      socialConnectionPlatform: activeConnector?.platform ?? null,
      socialConnectionUsername: activeConnector?.platform_username ?? null,
      socialConnectionAvatarUrl: activeConnector?.platform_avatar_url ?? null,
      topicTag: settings.editedTopicTag,
      communityId: settings.editedCommunityId,
      shareWithFollowers: settings.editedShareWithFollowers,
      isGhost: editedIsGhost,
      perConnectionSettings: typedSettings,
      media: mediaUpload.media,
      createdAt: post.createdAt ?? new Date().toISOString(),
      updatedAt: new Date().toISOString(),
      eventDate: post.createdAt ?? new Date().toISOString(),
    }), () => setReviewConnectionId(reviewId), () => setReviewConnectionId(null), { scheduleAll, publishNow, at })
  }
  /** An account's own version being edited as parts, saved. */
  const flushVersion = async (): Promise<boolean> => (versions.flush ? versions.flush() : true)
  // Open edits saved first (the thread's parts, the text, an own version): what Queue, Publish now, Save as draft,
  // Open in editor, Fit and Format act on.
  const flushEdits = async () => (await saveThread()) && (await handleBlur()) && (await flushVersion()) && (await cardTitle.flush())
  const handleBlur = async (): Promise<boolean> => {
    if (inlineSavePromiseRef.current) {
      if (!(await inlineSavePromiseRef.current)) return false
      return handleBlur()
    }
    if (!sessionId || editedContentRef.current === lastSavedContent.current) return true
    if (isProcessing) {
      toast.warning(formatMessage({ id: "post_studio.post.save_during_generation", defaultMessage: "Can't save while generation is running. Try when it finishes." }))
      return false
    }

    const contentToSave = editedContentRef.current
    const target = editedForRef.current
    const pending = (async () => {
      setIsSaving(true)
      try {
        const { updateSessionPost } = await import("@/services/sessions")
        const updatedSession = await updateSessionPost(
          sessionId,
          post.id,
          !target
            ? { post: contentToSave }
            : post.perConnectionSettings?.[target]?.partsOverride?.length === 1
              ? { connectionPartsOverrides: { [target]: [{ content: contentToSave }] } }
              : { connectionContentOverrides: { [target]: contentToSave } },
        )
        lastSavedContent.current = contentToSave
        onPostUpdate?.(updatedSession)
        return true
      } catch (error) {
        // Keep the user's text on every failure, including network errors and
        // 500s. The next blur or action retries against the same saved version.
        toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.save_failed", defaultMessage: "Couldn't save post. Try again." }), formatMessage))
        return false
      } finally {
        setIsSaving(false)
      }
    })()
    inlineSavePromiseRef.current = pending
    try {
      return await pending
    } finally {
      if (inlineSavePromiseRef.current === pending) inlineSavePromiseRef.current = null
    }
  }

  const typedSharedParts = threadEditing ? thread.liveParts?.map((part) => part.content) : undefined
  const { overLimitForConnector, overLimitBy, overParts, accountLimit, targetTexts } = sessionPostLimits({
    post, editedContent, threadEditing,
    // As typed, whether the idle save took it already or not.
    pendingParts: typedSharedParts,
    postIsThread, singleDeliveryConnectionId: textConnectionId, activeConnector: shownConnector, activePlatform: shownPlatform,
    live: versions.live, ownFirst: !!versions.count,
  })
  const openPostForConnector = async (connector: ConnectorResponse) => {
    if (!isPublishableNetwork(connector.platform)) {
      toast.error(formatMessage(
        { id: "studio.work.network_not_available", defaultMessage: "{network} isn't available to your account yet" },
        { network: platformName(connector.platform) },
      ))
      return
    }
    const pendingParts = thread.pendingPartsRef.current?.map((part) => part.content)
    const wasOverLimit = overLimitForConnector(connector) > 0
    const targetVersion = post.perConnectionSettings?.[connector.id]
    const hasHiddenVersion = targetVersion?.partsOverride != null || (
      textConnectionId !== connector.id && (targetVersion?.contentOverride != null || !!versions.ownVersionIds?.includes(connector.id))
    )
    if (!(await flushEdits())) return
    if (hasHiddenVersion || wasOverLimit || overLimitForConnector(connector, pendingParts) > 0) {
      void handleScheduleClick(connector.id)
      return
    }
    // The one reconnect check every Publish now runs before its confirm.
    if (!checkPublishNow(connector)) return
    setConfirmConnector(connector)
  }

  const handleAddToDrafts = async (e: MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation()
    if (!onAddToPost) return
    setIsAddingToPost(true)
    try {
      // Flush any unsaved thread edits before creating an independent draft.
      if (!(await flushEdits())) return
      await onAddToPost()
    } finally {
      setIsAddingToPost(false)
    }
  }

  // The "+" follows the networks of the version shown (catalog thread_mode): an account's
  // tab its network's, All any ticked one's (the one-part issue covers the rest). None takes parts: off, saying why.
  const partPlatforms = [...new Set((versions.count
    ? (versions.shared ? selectedConnectors.map((c) => c.platform) : [shownPlatform])
    : [activePlatform]).filter((p): p is string => !!p))]
  const partsAllowed = partPlatforms.some(canThread)
  const noPartsReason = !partsAllowed && partPlatforms.length > 0 && networksSnapshot() !== null
    ? formatMessage(
        { id: "composer.editor.no_threads", defaultMessage: "Threads and comments aren't available on {network}" },
        { network: formatList(partPlatforms.map(networkName), { type: "conjunction" }) },
      )
    : null
  // The post's settings strip under its text, always there and collapsed: each
  // account's network settings, opened on its own chevron — or by itself when a field it needs is empty.
  // The shown account's: with several, the version tab picked.
  // On "All" none, as the composer: All has no network settings.
  const settingsAccount = versions.count
    ? (versions.shared ? undefined : connectors.find((c) => c.id === versions.activeAccountId))
    : selectedConnectors[0]
  // A setting changed on the strip and not saved yet (it saves after a pause): Ghost turned on there shuts
  // Add media and the "+" at once, never only once it is saved.
  const [settingsEdit, setSettingsEdit] = useState<{ accountId: string; isGhost: boolean } | null>(null)
  const cardIsGhost = settingsEdit && settingsEdit.accountId === settingsAccount?.id ? settingsEdit.isGhost : editedIsGhost
  // Any text on the card — its own, a thread part's, an account's version: a media-only post has nothing to format.
  const hasText = [
    editedContent, ...(post.parts ?? []),
    ...Object.values(post.perConnectionSettings ?? {}).flatMap((s) => [s.contentOverride ?? "", ...(s.partsOverride ?? [])]),
  ].some((text) => text.trim() !== "")
  // An account's tab: media is the shared text's, changed on All (as the composer).
  const accountTab = !!versions.activeAccountId
  const mediaLocked = isProcessing || accountTab || readOnly
  const cardBackdrop = useCardBackdrop({ off: accountTab || readOnly || !!versions.media?.length, busy: isProcessing, putPicture })
  const { quickSlots, expiredMediaProps, imageBadges } =
    useSessionPostCardControls({
      activePlatform: versions.connector ? null : shownPlatform, showThreadBody, editedIsGhost: cardIsGhost, onGhostChange: handleGhostChange, mediaUpload, mediaTargets,
      onLogin, isProcessing, onRegenerate, onRegenerateWithModel, models,
      // An account's tab adds to its own version alone; where its text can't change the "+" is off, saying why.
      threadingAllowed: partsAllowed && !versions.addPartReason, noPartsReason: noPartsReason ?? versions.addPartReason, thread,
      addPart: versions.addPart, partPlatform: shownPlatform, accountTab, editedContent, postId: post.id, sessionId,
      onFormat: onFormat && !onLogin ? () => onFormat(flushEdits) : undefined, hasText, backdropButton: cardBackdrop.button,
    })

  // The post's settings by account: a field its network needs and has no default
  // for holds the post back on that account — its strip opens on it, its Queue is shut.
  // Several parts on an account: the shared thread, or its own version's.
  const accountSettings = (id: string) => cardAccountSettings(post, id, cardMainId, lastSettings[id]?.value)
  const settingsContextFor = (connector: ConnectorResponse) => ({
    isThread: showThreadBody || targetTexts(connector).length > 1, hasMedia: mediaUpload.media.length > 0,
    postType: postTypeFor(connector, accountSettings(connector.id).networkSettings.post_type, mediaUpload.media.length, mediaUpload.media[0]?.mediaType)?.id,
    lastPending: !lastSettings[connector.id] && rememberedFields(connector.platform).length > 0,
  })
  const missingSettings: Record<string, string> = {}
  for (const connector of selectedConnectors) {
    const why = missingSettingReason({ formatMessage }, connector, accountSettings(connector.id), settingsContextFor(connector))
    if (why) missingSettings[connector.id] = why
  }
  const canSettings = !!sessionId && !!onRegenerate
  // Every reason it can't go out yet, as the composer's footer lists them: a version
  // past what its account accepts, a reconnect, a setting or media its network needs, no channel.
  // An account already out is past them all.
  const firstPartMedia = showThreadBody ? hydratedParts?.[0]?.media ?? [] : mediaUpload.media
  const savedOverrides = post.perConnectionSettings ?? {}
  const issues = sessionPostIssues({
    intl: { formatMessage, formatList, locale },
    connectors: selectedConnectors.filter((c) => !lockedAccounts[c.id] || lockedAccounts[c.id] === queuedWord),
    textsFor: (connector) => targetTexts(connector),
    sharedParts: (versions.activeAccountId ? null : typedSharedParts)
      ?? (postIsThread ? sharedPartsOf(post) : [textConnectionId ? post.post : editedContent]),
    partsOverrides: {
      ...Object.fromEntries(Object.entries(savedOverrides).flatMap(([id, entry]) => (entry?.partsOverride?.length ? [[id, entry.partsOverride]] : []))),
      ...(versions.live?.parts.length ? { [versions.live.accountId]: versions.live.parts } : {}),
    },
    contentOverrides: {
      ...Object.fromEntries(Object.entries(savedOverrides).flatMap(([id, entry]) => (typeof entry?.contentOverride === "string" ? [[id, entry.contentOverride]] : []))),
      ...(textConnectionId && (versions.editingAccountId || typeof savedOverrides[textConnectionId]?.contentOverride === "string") ? { [textConnectionId]: editedContent } : {}),
    },
    settingsFor: accountSettings,
    settingsContextFor,
    media: {
      images: firstPartMedia.filter((item) => item.mediaType === "image").length,
      videos: firstPartMedia.filter((item) => item.mediaType === "video").length,
    },
    mediaItems: firstPartMedia,
  })
  // A row's click: the version it is about, then its field (the text, the settings strip, the media, the picker).
  const [settingsRequest, setSettingsRequest] = useState<{ accountId: string; n: number } | undefined>()
  const cardRootRef = useRef<HTMLDivElement>(null)
  const goToIssue = async (key: string) => {
    const issue = issues.find((item) => item.key === key)
    if (!issue) return
    const fix = issue.fix
    // Media is the shared text's: its button is on All.
    const tab = fix.kind === "accounts" ? null : fix.kind === "media" ? SHARED_VERSION : fix.kind === "text" ? fix.accountId ?? SHARED_VERSION : fix.accountId
    if (tab && versions.select && !(await versions.select(tab))) return
    if (fix.kind === "settings") setSettingsRequest((previous) => ({ accountId: fix.accountId, n: (previous?.n ?? 0) + 1 }))
    // This card's own element: below 2xl the posts sheet holds a second copy of the card, and the page's
    // first match was the hidden one — the focus went nowhere (at 1280 and below).
    focusCardField(cardRootRef.current, fix.kind, fix.kind === "text" ? fix.part : undefined)
  }
  // A turn changed this card (`cardFocus`): it opens on that account's tab, its settings strip open
  // for a settings change — the way an issue row's click does, with no field focused or editor opened.
  const selectVersion = versions.select
  useEffect(() => {
    const onFocus = (event: Event) => {
      const focus = (event as CustomEvent<CardFocus>).detail
      if (!focus || focus.postId !== post.id) return
      const accountId = focus.accountId
      void (async () => {
        if (accountId && selectVersion && !(await selectVersion(accountId))) return
        if (focus.panel === "settings" && accountId) {
          setSettingsRequest((previous) => ({ accountId, n: (previous?.n ?? 0) + 1 }))
        }
      })()
    }
    window.addEventListener(CARD_FOCUS_EVENT, onFocus)
    return () => window.removeEventListener(CARD_FOCUS_EVENT, onFocus)
  }, [post.id, selectVersion])
  // A free slot of the Plan picked for this card: its composer opens on that time. The column and the
  // sheet each hold a copy of the card: only the one on screen opens it.
  const scheduleAtRef = useRef<(at: string) => void>(() => {})
  useEffect(() => { scheduleAtRef.current = (at) => void handleScheduleClick(null, false, false, at) })
  useEffect(() => {
    const onSchedule = (event: Event) => {
      const request = (event as CustomEvent<CardSchedule>).detail
      if (request?.postId !== post.id || cardRootRef.current?.checkVisibility?.({ visibilityProperty: true }) === false) return
      scheduleAtRef.current(request.at)
    }
    window.addEventListener(CARD_SCHEDULE_EVENT, onSchedule)
    return () => window.removeEventListener(CARD_SCHEDULE_EVENT, onSchedule)
  }, [post.id])

  // Part TEXT is authoritative from session state (stays live with agent + manual
  // edits); per-part MEDIA + segment ids come from the hydrated shadow, matched by
  // index. Sourcing text from the shadow made agent edits look like no-ops when the
  // hydration fetch lagged (the part count was unchanged so nothing visibly moved).
  const sessionPartTexts = sharedPartsOf(post)
  const mergedParts: InitialPart[] = sessionPartTexts.map((content, i) => ({
    segmentId: hydratedParts?.[i]?.segmentId,
    content,
    media: hydratedParts?.[i]?.media ?? [],
    ...(i > 0 ? { delaySeconds: post.partDelays?.[i] !== undefined
      ? post.partDelays[i] : hydratedParts?.[i]?.delaySeconds } : {}),
  }))
  const composerInitialParts = thread.manualInitialParts ?? mergedParts
  const previewParts = mergedParts.map((p) => ({ content: p.content, media: p.media, delaySeconds: p.delaySeconds }))
  // Rebuild the composer when the seed source or shadow segment identity changes.
  const seedKey = thread.manualInitialParts
    ? `manual:${post.id}`
    : hydratedParts && !shadowBornInEdit
      ? `hydrated:${post.id}:${hydratedParts.map((p) => p.segmentId ?? "1").join(",")}`
      : `text:${post.id}`
  const composerKey = keptComposerKey ?? seedKey
  // From this chat on a part: onto the post as the open editor has it, which stays as it is — its saved parts
  // are re-read after the copy, and a rebuild would drop what is typed meanwhile.
  const chatPhotos: ThreadChatPhotos | undefined = sessionId && chatPosts ? {
    postId: post.id,
    attach: (photo, { part, land }) => {
      setKeptComposerKey(composerKey)
      return thread.whileSaved(async () => {
        await mediaUpload.ensureShadowPost()
        const result = await chatPosts.attach(photo, post, part())
        if (result && !result.new_post_id) land(result.media as PostMediaResponse[], result.media_id)
        return !!result
      })
    },
  } : undefined
  const noAccount = post.accountsCleared && !shownConnector // its header says so, never the chat's handle
  // A Discord server has no handle: its name, never the signed-in user's.
  const shownUserName = shownConnector
    ? shownConnector.platform_username || shownConnector.platform_display_name || platformName(shownConnector.platform)
    : (noAccount ? formatMessage({ id: "posts.card.no_account", defaultMessage: "No channel" }) : userName)
  const shownAvatarUrl = versions.connector ? versions.connector.platform_avatar_url : (shownConnector?.platform_avatar_url ?? (noAccount ? null : userAvatarUrl))
  const shownVerifiedType = shownConnector?.verified_type ?? null
  // One account: the body is drawn as that network shows it; several (version tabs) or none: our own card.
  // A card not yet out reads "now" (its icons carry no counts); a published one has its date in the header.
  const cardUnsent = !sent
  const cardNetwork = oneAccountNetwork(versions.count || versions.connector || hasMultipleDeliveryAccounts ? 2 : shownConnector ? 1 : 0, shownPlatform)
  // The shown account's network settings the card draws (a YouTube title, a Pinterest board, a toot's warning), as the calendar's card does.
  const cardSettings = shownConnector ? post.perConnectionSettings?.[shownConnector.id]?.networkSettings : undefined
  // A YouTube cover stays on the video while the card is being edited too.
  const coverUrl = useCoverFile(cardSettings?.[COVER_FIELD])?.url

  // The footer's count follows the shown tab's account: its own limit, in its network's units;
  // on "All" the strictest ticked account's that still uses the shared text — one with its own version
  // no longer gets it; none left: no count on All.
  const counterAccounts = versions.shared
    ? selectedConnectors.filter((c) => !versions.ownVersionIds?.includes(c.id))
    : shownConnector ? [shownConnector] : []
  const counter = strictestTextLimit(counterAccounts, [versions.content ?? editedContent], accountPublishCharLimit)
  // Every ticked account has its own version: the shared text goes nowhere, so All counts it with no limit.
  const sharedUnused = !!versions.count && !!versions.shared && selectedConnectors.length > 0 && counterAccounts.length === 0

  const threadSlot = showThreadBody ? (
    <PostThreadSlot
      thread={thread}
      composerRef={thread.threadComposerRef}
      editing={threadEditing}
      composerKey={composerKey}
      postId={cardPostId}
      sessionId={sessionId}
      platform={shownPlatform}
      // The card's own caps, as its plain-post uploader takes them.
      mediaCap={cardMediaMax}
      mediaTargets={mediaTargets}
      maxVideos={cardVideoMax}
      userName={shownUserName}
      userAvatarUrl={shownAvatarUrl}
      verifiedType={shownVerifiedType}
      initialParts={composerInitialParts}
      showDelays={!cardPostId || !!hydratedParts || !!thread.manualInitialParts}
      previewParts={previewParts}
      ensurePostId={sessionId && !readOnly ? mediaUpload.ensureShadowPost : undefined}
      chatPhotos={chatPhotos}
      onMediaChanged={mediaChanged}
      pictureBadge={cardBackdrop.badge}
      alwaysExpanded
      expandable={threadEditable}
      network={cardNetwork}
      displayName={shownConnector?.platform_display_name}
      settings={cardSettings}
      // All: the tightest account still on the shared text, as the footer counts; its mentions the first one's (as the composer's).
      counterConnectors={sharedUnused ? [] : counterAccounts.length > 0 ? counterAccounts : undefined}
      mentionConnectionId={counterAccounts[0]?.id ?? shownConnector?.id}
    />
  ) : undefined
  const threadMeta = thread.threadMetaFor(composerInitialParts, previewParts)
  // A Community on X and a topic on Threads live in the card's Settings, not its header.
  const directDeliveryCopy = useDirectDeliveryCopy(activeDirectConnectionIds.length, deliveryRows.length > 0)
  const versionReach = useVersionReachCopy(post, deliveryConnectionIds, connectors)
  // Several accounts: the footer is the shown tab's account's.
  const placingAccountId = versions.count ? versions.activeAccountId ?? null : null

  // One action model with the posts list's card: its status strip on top, the quick
  // buttons and one primary (the page's placing button) in the footer; Open and Delete as top icons,
  // the "⋯" only for a published post's own rows (no Duplicate on the chat card).
  const shownPlacement = placementFor(post.placement, placingAccountId)
  const statusLine = placementLine(post.placement, placingAccountId)
  const phase = hasActiveDirectDelivery ? "publishing" as const : placementPhase(shownPlacement)
  // A thread part-way out says how far it got and when its next part goes, on its account's tab and on "All".
  // A published post: when the comment added to it goes.
  const waitingPart = statusLine?.state === "publishing" || statusLine?.state === "published" ? soonestPart(Object.values(statusLine.waiting ?? {})) : undefined
  const partlyOut = phase === "publishing" && !!waitingPart
  // The post that went out: what its Open opens, never the chat's own copy.
  const livePostId = phase === "published" ? shownPlacement?.publishedPostId ?? null : null
  // Queued or scheduled on any of its accounts: its Delete cancels that too (`archive_session_post`).
  const queuedOnCard = phase === "scheduled" || post.placement?.state === "queued" || post.placement?.state === "scheduled"
  // What the placing button reads as "out or going" for the shown account (its `sending`).
  const placingSending = placingAccountId ? activeDirectConnectionIds.includes(placingAccountId) : sent
  // Not saved yet (no placement, no saved draft, nothing going out): Save as draft at the top.
  const canSave = !!onSaveDraft && !placingSending && !post.placement && !post.savedDraftId
  // What still waits of it can be stopped: the post its delivery hangs on (`placement.stoppable`).
  const stopPostId = readOnly ? undefined : Object.values(shownPlacement?.stoppable ?? {})[0]
  const model = postCardActions({
    surface: "chat",
    phase,
    partlyOut,
    canStop: !!stopPostId,
    canSave,
    canAddPart: !!quickSlots.add_part,
    canMedia: !!quickSlots.media,
  })
  const waitReason = formatMessage({ id: "chat.attach.wait_for_agent", defaultMessage: "Available when the agent finishes" })
  const publishedEditor = usePlanItemEditor(sessionId ?? "", () => void schedule.refreshSession())
  const menuItems: Partial<Record<PostCardMenuAction, PostCardMenuItem>> = {
    ...(livePostId && !readOnly ? {
      open: {
        icon: <Pencil className="size-3.5" />,
        label: formatMessage({ id: "calendar.card_menu.open", defaultMessage: "Open" }),
        onClick: () => void publishedEditor.openItem({ id: post.id, postId: livePostId, accountId: placingAccountId ?? undefined }),
      },
    } : onRegenerate && connectors.length > 0 && !sent && phase !== "published" ? {
      open: {
        icon: <Pencil className="size-3.5" />,
        label: formatMessage({ id: "posts.card.open_in_editor", defaultMessage: "Open in editor" }),
        onClick: () => void handleScheduleClick(),
      },
    } : {}),
    ...(canSave ? {
      save: {
        icon: <FileText className="size-3.5" />,
        label: formatMessage({ id: "studio.work.save_draft", defaultMessage: "Save as draft" }),
        onClick: () => onSaveDraft?.(flushEdits),
      },
    } : {}),
    ...(onRemove ? {
      delete: {
        icon: <Trash2 className="size-3.5" />,
        // What it really does: the card leaves the chat, its saved draft stays in the
        // calendar — but a post queued or scheduled from it is archived and its deliveries cancelled.
        label: queuedOnCard
          ? formatMessage({ id: "posts.card.delete_from_chat_cancel", defaultMessage: "Delete from chat and cancel its scheduled post" })
          : formatMessage({ id: "posts.card.delete", defaultMessage: "Delete from chat" }),
        onClick: onRemove,
        danger: true,
      },
    } : {}),
  }
  // Open in editor and Delete are icons at the card's top; the "⋯" only for what is left.
  const cardMenu = (
    <>
      <PostCardTopActions
        order={model.top}
        items={menuItems}
        disabled={isProcessing || schedule.isCreatingForSchedule}
        disabledReason={isProcessing ? waitReason : null}
      />
      <PostCardMoreMenu
        order={model.menu}
        items={menuItems}
        publishedPostId={phase === "published" || partlyOut ? shownPlacement?.publishedPostId ?? shownPlacement?.postId : null}
        stop={stopPostId ? { postId: stopPostId, accountId: placingAccountId } : null}
        onChanged={() => void schedule.refreshSession()}
        disabled={isProcessing || schedule.isCreatingForSchedule}
        disabledReason={isProcessing ? waitReason : null}
      />
    </>
  )
  const quickBar = (
    <PostCardQuickBar
      order={model.quick}
      slots={{ ...quickSlots, copy: <CopyTextButton text={versions.liveText ?? versions.content ?? (showThreadBody ? (typedSharedParts ?? sessionPartTexts).join("\n\n") : editedContent)} /> }}
    />
  )
  // The post's settings strip under its text, always there and collapsed: each
  // account's network settings, opened on its own chevron — or by itself when a field it needs is empty.
  const settingsLock = settingsAccount ? lockedAccounts[settingsAccount.id] : undefined
  const settingsOut = versions.count ? !!versions.out : !!settingsLock && settingsLock !== queuedWord
  const settingsPanel = canSettings && settingsAccount ? (
    <SessionPostSettingsPanel
      account={settingsAccount}
      post={post}
      mainId={cardMainId}
      context={settingsContextFor(settingsAccount)}
      itemCount={mediaUpload.media.length}
      mediaKind={mediaUpload.media[0]?.mediaType}
      media={mediaUpload.media}
      last={lastSettings[settingsAccount.id]?.value}
      // Locked by the state that locks its version's text: out or going out on that account.
      disabled={isProcessing || settingsOut}
      missing={missingSettings}
      openRequest={settingsRequest}
      save={saveAccountSettings}
      onEdit={(accountId, edited) => setSettingsEdit((previous) => (
        edited ? { accountId, isGhost: !!edited.isGhost } : previous?.accountId === accountId ? null : previous
      ))}
    />
  ) : undefined
  // A post the agent wrote is no draft until it is saved: no strip till then.
  // Then who wrote it at its right, as the posts list's card (by the surface).
  // Saved, it is in the calendar: its status opens it there, in the user's last view.
  // Read-only (another user's chat): the post is in its owner's calendar, never the viewer's —
  // a plain pill.
  const calendarPostId = readOnly ? null : post.placement?.postId ?? post.savedDraftId ?? null
  const statusStrip = statusLine || post.savedDraftId ? (
    <PostCardStatusStrip
      kind={placementStatusKind(statusLine)}
      at={statusLine?.at ? new Date(statusLine.at) : null}
      nextPart={waitingPart}
      title={waitingPart ? (statusLine?.state === "published" ? commentAtMessage : nextPartAtMessage)(intl, waitingPart) : undefined}
      href={calendarPostId ? calendarPostUrl(calendarPostId) : null}
      ghost={cardIsGhost}
      extras={<CardSourceChip item={{ createdVia, clientKind: null, clientLabel: null }} muted />}
    />
  ) : undefined
  // The header's accounts: one reads as its name always did, several as their
  // stacked avatars and "3 channels ▾", none as "No channel ▾".
  // The picker changes this post's accounts alone; "Write for" is only where new posts go.
  // Read-only: the owner's accounts are named in the header as they are, never offered to change.
  const accountPicker = sessionId && !readOnly && connectors.length > 0 ? (
    <span className="flex min-w-0 items-center gap-1.5">
      <SessionAccountPicker
        connectors={connectors}
        selectedIds={selectedIds}
        locked={lockedAccounts}
        single={<><span className="truncate">{shownUserName}</span><VerifiedBadge type={shownVerifiedType} /></>}
        disabled={isProcessing}
        disabledReason={isProcessing ? waitReason : null}
        onChange={handleAccountsChange}
      />
    </span>
  ) : undefined
  // Several accounts or none: one general avatar, the user's own with no network badge — the
  // version tabs name the accounts.
  const avatarSlot = accountPicker && selectedConnectors.length !== 1 ? (
    <PlatformAvatar
      avatarUrl={user?.avatar_url ?? null}
      username={user?.name ?? "U"}
      displayName={user?.name ?? null}
      size={36}
    />
  ) : undefined
  return (
    <>
      <div
        ref={cardRootRef}
        data-testid="session-post-card" data-session-post-id={post.id}
        onBlur={thread.onCardBlur}
      >
      <PictureToolProvider value={cardBackdrop.badge}>
      <ContentCard
        bodyTestId="session-post-body"
        content={versions.content ?? editedContent}
        model={post.model}
        isSelected={isSelected}
        isProcessing={isProcessing}
        isSaving={settings.isSaving || thread.isThreadSaving}
        className={className}
        onContentChange={readOnly || showThreadBody || hasMultipleDeliveryAccounts || versions.connector || versions.switching ? undefined : (value) => {
          editedContentRef.current = value
          editedForRef.current = textConnectionId
          setEditedContent(value)
        }}
        onBlur={readOnly || showThreadBody || hasMultipleDeliveryAccounts || versions.connector ? undefined : handleBlur}
        versionsBanner={versions.banner}
        threadSlot={versions.connector ? versions.slot : threadSlot}
        threadMeta={versions.connector ? versions.meta : threadMeta}
        bodyNotice={<>
          <SessionPostLimitNotice
            // Read-only: the limit is said, never offered to fit (no sessionId, no Fit button).
            post={post} sessionId={readOnly ? undefined : sessionId} connector={shownConnector} platform={shownPlatform}
            overLimitBy={overLimitBy} overParts={overParts} accountLimit={accountLimit} isGhost={cardIsGhost}
            disabled={isProcessing || readOnly || !!versions.out} beforeFit={flushEdits}
            onPostUpdate={onPostUpdate} onFitted={versions.select ? (id) => void versions.select?.(id) : undefined}
          />
        </>}
        onQuoteText={showThreadBody ? undefined : onQuoteText}
        topStrip={statusStrip}
        headerActions={<>
          <SessionPostHeaderActions
            isProcessing={isProcessing}
            connectors={connectors}
            hasDeliveryContext={hasDeliveryContext}
            activeConnId={activeConnId}
            boundConnectionId={boundConnectionId}
            onAddToDrafts={onAddToPost && !sent ? handleAddToDrafts : undefined}
            isAddingToPost={isAddingToPost}
            showSchedule={!!onRegenerate && connectors.length > 0 && !sent}
            isCreatingForSchedule={schedule.isCreatingForSchedule}
            onScheduleClick={() => void handleScheduleClick(null, true)}
            onRemove={onRemove}
            canPostToSocial={!!onPostToSocial && !sent}
            onPickConnector={openPostForConnector}
            publishAll={versions.count && !sent && !readOnly ? { count: versions.count, onClick: () => void handleScheduleClick(null, false, true) } : undefined}
            placingInFooter={!!renderPlacing}
            menu={cardMenu}
          />
        </>}
        inlineHeaderActions={!!renderPlacing}
        quickBar={quickBar}
        trailingFooterActions={<>{renderPlacing && <SessionPostPlacing render={renderPlacing} sending={placingAccountId ? activeDirectConnectionIds.includes(placingAccountId) : sent} accountId={placingAccountId} issues={issues} onIssue={(key) => void goToIssue(key)} onReconnect={(key) => reconnectChannel(accountTarget(connectors.find((c) => c.id === issues.find((issue) => issue.key === key)?.accountId)), "chat_post_card")} pickTime={() => void handleScheduleClick(null, true)} flush={flushEdits} />}</>}
        accountPicker={accountPicker}
        avatarSlot={avatarSlot}
        cornerSlot={selectable && onToggleSelect ? (
          // The card's one selector, its bottom-left corner: the label is the "⋯"'s 32/44px target around the 20px box;
          // the card's body selects nothing. Disabled while the agent runs, its hint the reason (a tap opens it).
          <Hint
            content={isProcessing ? waitReason : formatMessage(isSelected
              ? { id: "post_studio.post.selected_hint", defaultMessage: "Selected for chat" }
              : { id: "post_studio.post.select_hint", defaultMessage: "Select for chat" })}
            tapToOpen={isProcessing}
          >
            <label
              className={cn(
                "inline-flex shrink-0 items-center justify-center rounded-lg transition-colors",
                POST_CARD_MENU_TRIGGER,
                isProcessing ? "cursor-not-allowed" : "cursor-pointer hover:bg-muted",
              )}
            >
              <Checkbox
                data-testid="session-post-select"
                checked={isSelected}
                disabled={isProcessing}
                onCheckedChange={() => onToggleSelect()}
                aria-label={formatMessage({ id: "post_studio.post.select_label", defaultMessage: "Select post {n}" }, { n: postNumber })}
                // The system's border-input is faint on the white card: an empty box must read as one.
                className="border-muted-foreground/45"
              />
            </label>
          </Hint>
      ) : undefined}
        belowBody={settingsPanel}
        charLimit={sharedUnused ? Number.POSITIVE_INFINITY : counter?.limit}
        counterPlatform={counter?.platform}
        deliveryAccountCount={deliveryConnectionIds.length}
        deliveryAccounts={deliveryConnectionIds.length > 1 ? deliveryConnectionIds.flatMap((id) => connectors.find((c) => c.id === id) ?? []) : undefined}
        customizedAccountCount={versionReach.customizedCount}
        onManageDelivery={hasMultipleDeliveryAccounts && !hasActiveDirectDelivery && !readOnly
          ? () => void handleScheduleClick(null, true)
          : undefined}
        deliveryContextTitle={directDeliveryCopy.title}
        deliveryContextDescription={directDeliveryCopy.description ?? versionReach.description}
        deliveryAccountBadge={directDeliveryCopy.badge}
        mediaGallery={versions.mediaInSlot ? undefined : versions.media?.length ? <MediaGallery media={versions.media} isEditable={false} platform={shownPlatform} /> : (
          (!showThreadBody && (mediaUpload.media.length > 0 || mediaUpload.uploads.length > 0)) ? (
            <MediaGallery
              media={mediaUpload.media}
              uploads={mediaUpload.uploads}
              onDelete={mediaLocked ? undefined : mediaUpload.deleteMedia}
              onReorder={mediaLocked ? undefined : mediaUpload.reorderMedia}
              onRetry={mediaLocked ? undefined : (id) => { void mediaUpload.retryUpload(id) }}
              onCancel={mediaUpload.cancelUpload}
              {...(readOnly ? {} : expiredMediaProps)}
              isEditable={!mediaLocked}
              renderBadge={accountTab ? undefined : imageBadges}
              platform={shownPlatform}
              videoPoster={coverUrl}
            />
          ) : undefined)}
        userName={shownUserName}
        userAvatarUrl={shownAvatarUrl}
        verifiedType={shownVerifiedType}
        platform={shownPlatform}
        cardMedia={versions.media?.length ? versions.media : mediaUpload.uploads.length > 0 ? undefined : mediaUpload.media}
        cardMediaEdit={versions.media?.length || mediaLocked ? undefined : cardMediaEdit}
        cardPostType={capPostTypes.length === 1 ? capPostTypes[0] : undefined}
        cardSettings={cardTitle.title ? { ...cardSettings, title: cardTitle.title.value } : cardSettings}
        cardTitle={cardTitle.title}
        network={cardNetwork}
        unsent={cardUnsent}
        createdAt={edited ? post.updatedAt : post.createdAt}
        createdLabel={edited ? formatMessage({ id: "post_card.edited", defaultMessage: "Edited" }) : undefined}
      />
      </PictureToolProvider>
      </div>

      {cardBackdrop.dialog}
      {publishedEditor.modal}
      <SessionPostCardDialogs
        post={post}
        confirmConnector={confirmConnector}
        setConfirmConnector={setConfirmConnector}
        reviewConnectionId={reviewConnectionId}
        clearReviewConnectionId={() => setReviewConnectionId(null)}
        postConnectionId={postConnectionId}
        singleDeliveryConnectionId={textConnectionId}
        overLimitForConnector={overLimitForConnector}
        pendingParts={() => thread.pendingPartsRef.current?.map((part) => part.content)}
        saveThread={saveThread}
        savePost={async () => (await handleBlur()) && (await flushVersion()) && (await cardTitle.flush())}
        ownVersionIds={versions.ownVersionIds}
        shownAccountId={versions.activeAccountId}
        openSchedule={handleScheduleClick}
        currentContent={() => editedContentRef.current}
        onPostToSocial={onPostToSocial}
        schedule={schedule}
        connectors={connectors}
        sessionId={sessionId}
      />
    </>
  )
}
