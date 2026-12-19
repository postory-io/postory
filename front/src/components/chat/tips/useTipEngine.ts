"use client"

import { useState, useEffect, useRef, useCallback } from "react"
import { listGrants } from "@/services/mcp"
import { getTelegramStatus } from "@/services/telegram"
import { ensureNetworksLoaded } from "@/contexts/NetworksContext"
import { isPublishableNetwork } from "@/lib/networkLimits"
import { hasAccountData } from "@/lib/accountDataPlatforms"
import { connectorNeedsReconnect } from "@/lib/connectorStatus"
import { anySlotsOn } from "@/lib/postingSlots"
import { safeLocalStorage } from "@/lib/safeStorage"
import type { TipContext, TipDefinition, TipScope } from "./tipDefinitions"
import { recordShown, selectTip, type ChatTipState, type TipTrackerData } from "./tipSelection"

const STORAGE_KEY = "postory:tips-tracker"
/** Tip 32 stays quiet while some channel was refreshed within this long. */
const RECENT_REFRESH_MS = 7 * 24 * 60 * 60 * 1000

function loadTracker(): TipTrackerData {
  try {
    const raw = safeLocalStorage.getItem(STORAGE_KEY)
    if (raw) return JSON.parse(raw)
  } catch {
    // ignore
  }
  return { lastShownAt: 0, tips: {} }
}

function saveTracker(data: TipTrackerData) {
  try {
    safeLocalStorage.setItem(STORAGE_KEY, JSON.stringify(data))
  } catch {
    // ignore
  }
}

/**
 * One remote signal, fetched at most once per chat: concurrent callers share the
 * request, a success is kept, a failure answers `null` ("unknown", so every tip
 * that reads it stays hidden) and is retried at the next pick.
 */
interface MemoSlot<T> {
  value?: T
  pending?: Promise<T | null>
}

function memoFetch<T>(slot: MemoSlot<T>, fetcher: () => Promise<T>): Promise<T | null> {
  if (slot.value !== undefined) return Promise.resolve(slot.value)
  if (slot.pending) return slot.pending
  const pending = fetcher()
    .then(
      (value) => {
        slot.value = value
        return value
      },
      () => null,
    )
    .finally(() => {
      slot.pending = undefined
    })
  slot.pending = pending
  return pending
}

interface SignalSlots {
  aiApp: MemoSlot<boolean>
  telegram: MemoSlot<boolean | null>
}

function emptySlots(): SignalSlots {
  return { aiApp: {}, telegram: {} }
}

async function buildContext(
  scope: TipScope,
  slots: SignalSlots,
): Promise<TipContext> {
  // Every network with an archive (the catalog's `archive` capability) imports
  // into Account data, and the writer reads it.
  await ensureNetworksLoaded().catch(() => undefined)
  const dataAccounts = scope.connectors.filter((c) => hasAccountData(c.platform))
  const publishAccounts = scope.connectors.filter((c) =>
    isPublishableNetwork(c.platform) && !c.suspended && !c.is_plan_paused &&
    !connectorNeedsReconnect(c),
  )
  const hasPublishAccount = publishAccounts.length > 0

  const [hasAiApp, telegramConnected] = await Promise.all([
    // AI apps publish where the user may post (their catalog); without such an account neither AI-app tip applies.
    hasPublishAccount
      ? memoFetch(slots.aiApp, async () =>
          (await listGrants()).grants.some((grant) => grant.status === "active"),
        )
      : Promise.resolve(null),
    // No bot on this server: nothing to connect, so no tip offers it (null).
    memoFetch(slots.telegram, async () => {
      const status = await getTelegramStatus()
      return status.available === false ? null : status.connected
    }),
  ])

  return {
    surface: scope.surface,
    studioSource: scope.studioSource,
    hasPublishAccount,
    hasDataAccount: dataAccounts.length > 0,
    dataRefreshedRecently: dataAccounts.some((c) => {
      const at = c.data_summary?.refreshed_at;
      return !!at && Date.now() - new Date(at).getTime() < RECENT_REFRESH_MS;
    }),
    hasImportedPosts: dataAccounts.some((c) => (c.data_summary?.posts ?? 0) > 0),
    chatPostCount: scope.postCount ?? 0,
    publishAccountsCount: publishAccounts.length,
    hasSlotsAccount: anySlotsOn(publishAccounts),
    hasAiApp,
    telegramConnected,
  }
}

/**
 * Picks at most one tip each time a run starts (`isProcessing` flips to true).
 * No `scope` — read-only and landing-demo transcripts — means no tips at all.
 */
export function useTipEngine(
  isProcessing: boolean,
  messageCount: number,
  scope?: TipScope | null,
) {
  const [activeTip, setActiveTip] = useState<TipDefinition | null>(null)
  const [tipInsertIndex, setTipInsertIndex] = useState<number | null>(null)
  const hasEvaluatedRef = useRef(false)
  const chatStateRef = useRef<ChatTipState>({ tipsShown: 0, guaranteedDone: false, lastShownTip: false })
  const slotsRef = useRef<SignalSlots>(emptySlots())

  // The latest inputs, read when a run starts. Kept out of the evaluation
  // effect's deps so a message streaming in (messageCount) or a re-rendered scope
  // does not cancel a pick that is still waiting on its signals.
  const latestRef = useRef({ scope, messageCount })
  useEffect(() => {
    latestRef.current = { scope, messageCount }
  })

  useEffect(() => {
    if (!isProcessing) {
      hasEvaluatedRef.current = false
      return
    }

    if (hasEvaluatedRef.current) return
    hasEvaluatedRef.current = true

    const { scope: tipScope, messageCount: insertAt } =
      latestRef.current
    if (!tipScope) return

    // Skip one message after a tip was shown
    if (chatStateRef.current.lastShownTip) {
      chatStateRef.current.lastShownTip = false
      return
    }

    let cancelled = false
    const tracker = loadTracker()
    const loadContext = () =>
      buildContext(tipScope, slotsRef.current)

    selectTip(tipScope.surface, loadContext, tracker, chatStateRef.current).then((tip) => {
      if (cancelled || !tip) return
      saveTracker(recordShown(tracker, tip, Date.now()))
      setActiveTip(tip)
      setTipInsertIndex(insertAt)

      chatStateRef.current.tipsShown += 1
      chatStateRef.current.lastShownTip = true
      if (tip.guaranteed) {
        chatStateRef.current.guaranteedDone = true
      }
    })

    return () => {
      cancelled = true
    }
  }, [isProcessing])

  const dismissTip = useCallback(() => {
    setActiveTip(null)
    setTipInsertIndex(null)
  }, [])

  return { activeTip, tipInsertIndex, dismissTip }
}
