"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { createPostFromSession, getPost } from "@/services/posts"
import { listScheduledPosts } from "@/services/scheduled-posts"
import { cardDeliveryPostId } from "@/lib/sessionPostMedia"
import { isLimitError } from "@/services/api"
import { studioMutationError } from "@/lib/studioMutationError"
import { isSendableVariantId, scopeForVariantPayload } from "@/components/post/composerVariantScope"
import { versionPayload } from "@/components/post/composerVersionPayload"
import type { PartInput, Post } from "@/types/post"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost } from "@/types/scheduled-post"
import type { SessionDetail, SessionPost } from "@/types/session"
import type { ConnectionPlatformSettingsInput, MediaSwap } from "@/services/posts"

export interface SessionPostUpdateOptions {
  /** A whole GET: its receipts and image cards (where each action and image stands now) too. */
  messages?: boolean
  /** False: the messages alone — the board's posts stay as shown. */
  posts?: boolean
}

export interface SessionPostScheduleOptions {
  sessionId?: string
  post: SessionPost
  connectors?: ConnectorResponse[]
  /** The card's main account (the post's own, else the chat's): a card for several
   *  accounts keeps it whatever the modal publishes or schedules to. */
  primaryId?: string | null
  onPostUpdate?: (session: SessionDetail, options?: SessionPostUpdateOptions) => void
}

/**
 * SessionPostCard's Edit & Schedule: the card's saved draft's schedule rows,
 * opening the schedule modal on that draft (saving the card first), and writing
 * the modal's edits back to the session post and its draft. Call it first in the
 * card — its row refresh is the card's first effect.
 */
export function useSessionPostSchedule({
  sessionId,
  post,
  connectors = [],
  primaryId = null,
  onPostUpdate,
}: SessionPostScheduleOptions) {
  const [scheduledRows, setScheduledRows] = useState<ScheduledPost[]>([])
  const router = useRouter()
  const { formatMessage } = useIntl()
  const [isScheduleOpen, setIsScheduleOpen] = useState(false)
  const [schedulePost, setSchedulePost] = useState<Post | null>(null)
  const [isCreatingForSchedule, setIsCreatingForSchedule] = useState(false)
  // Opened by "Pick a time…": every account under Schedule, none under Publish now.
  const [scheduleAll, setScheduleAll] = useState(false)
  // Opened by "Publish to N accounts…": its accounts under Publish now (else under Schedule).
  const [publishNow, setPublishNow] = useState(false)
  // Opened from a free slot of the Plan: the time its accounts open on.
  const [scheduleAt, setScheduleAt] = useState<string | undefined>(undefined)
  const openingScheduleRef = useRef(false)
  // Bumped when the modal closes: media it added or removed (on the draft at once,
  // kept by a Discard too) is re-read by the card, whose session post did not change.
  const [closedCount, setClosedCount] = useState(0)

  // The card's deliveries are its saved draft's (a board card is one draft); an
  // older chat's shadow that was scheduled itself still shows its own.
  const deliveryPostId = cardDeliveryPostId(post)
  // A read-only view: the owner's rows the session read returned, never the owner-only list.
  const readOnlyRows = post.readOnlyDeliveries
  const loadScheduledRows = useCallback(async (): Promise<ScheduledPost[]> => {
    if (readOnlyRows) return readOnlyRows
    if (!deliveryPostId) return []
    return (await listScheduledPosts({ postId: deliveryPostId })).scheduledPosts
  }, [deliveryPostId, readOnlyRows])
  const refreshScheduledRows = useCallback(
    () => loadScheduledRows().then(setScheduledRows, () => setScheduledRows([])),
    [loadScheduledRows],
  )

  // The order the reads were asked in: one overtaken by a newer read never brings its messages back.
  const readsRef = useRef({ asked: 0, shown: 0 })
  const readSession = useCallback(async (posts: boolean) => {
    if (!sessionId) return
    const read = ++readsRef.current.asked
    try {
      const { getSession } = await import("@/services/sessions")
      const session = await getSession(sessionId)
      const newest = read > readsRef.current.shown
      if (newest) readsRef.current.shown = read
      if (posts) onPostUpdate?.(session, newest ? { messages: true } : undefined)
      else if (newest) onPostUpdate?.(session, { messages: true, posts: false })
    } catch {
      // The next load reads it.
    }
  }, [sessionId, onPostUpdate])
  // The card's status line and the chat's receipts read where its draft stands from the session's GET.
  const refreshSession = useCallback(() => readSession(true), [readSession])
  // The chat's image cards alone, which say where each image is: an open thread editor is never rebuilt.
  const refreshMessages = useCallback(() => readSession(false), [readSession])

  // Where the draft stands changed outside the card (a receipt's Cancel, a Plan move): its rows are read again,
  // or a cancelled delivery's account stays in the header until a reload.
  const placement = post.placement
  const placementKey = placement
    ? [placement.state, placement.at, placement.connectionIds.join(","), Object.keys(placement.sent ?? {}).join(",")].join("|")
    : ""

  // The rows are set from the read's callback, never in the effect's body; a card
  // whose draft changed meanwhile drops the older read.
  useEffect(() => {
    let current = true
    loadScheduledRows().then(
      (rows) => { if (current) setScheduledRows(rows) },
      () => { if (current) setScheduledRows([]) },
    )
    return () => { current = false }
  }, [loadScheduledRows, placementKey])

  /**
   * `saveThread` flushes unsaved thread edits first so the schedule preview
   * and DB post reflect all parts + per-part media. `fallbackPost` builds the
   * preview from the card when the DB post cannot be re-fetched.
   */
  const openSchedule = async (
    saveThread: () => Promise<boolean>,
    flushInline: () => Promise<boolean>,
    fallbackPost: (dbPostId: string) => Post,
    onAttemptStart?: () => void,
    onAttemptFail?: () => void,
    options?: { scheduleAll?: boolean; publishNow?: boolean; at?: string },
  ) => {
    if (!sessionId) return false
    if (openingScheduleRef.current) return false
    openingScheduleRef.current = true
    setScheduleAll(!!options?.scheduleAll)
    setPublishNow(!!options?.publishNow)
    setScheduleAt(options?.at)
    setIsCreatingForSchedule(true)
    let opened = false
    try {
      onAttemptStart?.()
      if (!(await saveThread())) return false
      if (!(await flushInline())) return false

      // The modal edits and schedules the card's one draft (the save path of the
      // card's Queue and Save): saved now if it never was, else updated in place
      // with any edit. Scheduling a separate shadow made a second post the card
      // never knew of.
      let saved: Post
      try {
        saved = (await createPostFromSession(sessionId, post.id)).post
      } catch (err) {
        // Limit hit already shows the global upgrade dialog.
        if (!isLimitError(err)) {
          toast.error(studioMutationError(err, formatMessage({ id: "post_studio.post.prepare_failed", defaultMessage: "Failed to prepare post for editing" }), formatMessage))
        }
        return false
      }
      const [fresh, rows] = await Promise.all([
        getPost(saved.id).catch(() => saved),
        listScheduledPosts({ postId: saved.id }).then((r) => r.scheduledPosts).catch(() => [] as ScheduledPost[]),
      ])
      setScheduledRows(rows)
      setSchedulePost(fresh)
      setIsScheduleOpen(true)
      opened = true
      void refreshSession()
      return true
    } finally {
      openingScheduleRef.current = false
      setIsCreatingForSchedule(false)
      if (!opened) onAttemptFail?.()
    }
  }

  const applyContent = async (
    content: string,
    parts: PartInput[] | null,
    contentOverrides: Record<string, string>,
    partsOverrides: Record<string, PartInput[]>,
    settings?: {
      topicTag: string | null
      communityId: string | null
      shareWithFollowers: boolean
      isGhost: boolean
      socialConnectionId?: string | null
      connectionPlatformSettings: Record<string, ConnectionPlatformSettingsInput>
      eventDate?: string
      targetConnectionIds?: string[]
      mediaSwaps?: MediaSwap[]
      connectors?: readonly { id: string }[]
    },
  ) => {
    if (!sessionId) return
    const { updateSessionPost } = await import("@/services/sessions")
    // The composer's current accounts when it gives them (one it connected is
    // one of them), else the card's; the server checks every id is the user's.
    const scope = settings?.connectors ?? connectors
    const { connectionContentOverrides, connectionPartsOverrides } = versionPayload({
      contentOverrides, partsOverrides, stored: post.perConnectionSettings, connectors: scope,
    })
    // The card keeps its main account: the modal's main follows the one account a
    // Publish now, a Schedule or a review ("check B's copy before posting") goes
    // to, and sending it moved the card onto that account and dropped the old
    // main's version (a Bluesky-only Publish now left an X+Bluesky card
    // Bluesky-only). The modal's top-level settings are that account's, so the
    // main's own entry stands for them. Only a main the user unticked in the
    // modal gives way. The card's accounts change only when the user changed
    // them there (`targetConnectionIds`), never by a one-off delivery.
    // A post owns its accounts: a change here is this post's alone.
    const targets = settings?.targetConnectionIds?.filter((id) => isSendableVariantId(id, scope))
    const keepsMain = !!settings?.socialConnectionId && !!primaryId && settings.socialConnectionId !== primaryId
      && (targets === undefined || targets.includes(primaryId))
    const mainEntry = keepsMain && primaryId ? settings?.connectionPlatformSettings[primaryId] ?? {} : null
    const sharedFields = settings ? {
      ...(mainEntry
        ? Object.fromEntries((["topicTag", "communityId", "shareWithFollowers", "isGhost"] as const)
          .filter((key) => mainEntry[key] !== undefined).map((key) => [key, mainEntry[key]]))
        : {
          topicTag: settings.topicTag,
          communityId: settings.communityId,
          shareWithFollowers: settings.shareWithFollowers,
          isGhost: settings.isGhost,
          ...(settings.socialConnectionId ? { socialConnectionId: settings.socialConnectionId } : {}),
        }),
      connectionPlatformSettings: scopeForVariantPayload(settings.connectionPlatformSettings, scope),
      eventDate: settings.eventDate,
      ...(targets !== undefined ? { targetConnectionIds: targets } : {}),
      mediaSwaps: settings.mediaSwaps,
    } : {}
    const updatedSession = await updateSessionPost(
      sessionId,
      post.id,
      parts
        ? {
            post: content,
            parts,
            connectionContentOverrides,
            connectionPartsOverrides,
            ...sharedFields,
          }
        : {
            post: content,
            connectionContentOverrides,
            connectionPartsOverrides,
            ...sharedFields,
          },
    )
    onPostUpdate?.(updatedSession)
    // The modal is open on the card's saved draft: the edit goes onto it in place
    // (what it schedules or publishes is that draft's text), then the card re-reads.
    if (schedulePost) {
      await createPostFromSession(sessionId, post.id)
      await refreshSession()
    }
  }

  const handleScheduledChange = (_postId?: string, outcome?: { title: string; kind?: "published" | "scheduled" }) => {
    void refreshScheduledRows()
    void refreshSession()
    if (outcome?.kind === "published") return
    toast.success(outcome?.title ?? formatMessage({ id: "post_studio.schedule.changes_saved", defaultMessage: "Changes saved" }), {
      description: formatMessage({ id: "post_studio.schedule.calendar_hint", defaultMessage: "You can check it on the Calendar" }),
      action: {
        label: formatMessage({ id: "post_studio.schedule.view", defaultMessage: "View" }),
        onClick: () => router.push("/calendar"),
      },
    })
  }

  // Closed: the receipts and the card re-read (an Update Schedule's old receipt stops offering Cancel).
  const changeScheduleOpen = useCallback((open: boolean) => {
    setIsScheduleOpen(open)
    if (open) return
    setClosedCount((count) => count + 1)
    void refreshSession()
  }, [refreshSession])

  return {
    scheduledRows,
    isScheduleOpen,
    setIsScheduleOpen: changeScheduleOpen,
    schedulePost,
    isCreatingForSchedule,
    scheduleAll,
    publishNow,
    scheduleAt,
    openSchedule,
    applyContent,
    handleScheduledChange,
    refreshSession,
    refreshMessages,
    closedCount,
  }
}
