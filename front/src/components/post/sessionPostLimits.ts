import { postCharHardLimit, postCharLimit } from "@/types/post"
import { platformName } from "@/lib/platformNames"
import { graphemeLength, postLength } from "@/lib/postLength"
import type { SessionPost } from "@/types/session"
import type { ConnectorResponse } from "@/types/connector"

type LimitConnector = Pick<ConnectorResponse, "platform"> & Partial<Pick<ConnectorResponse, "text_limits">>

/**
 * The per-post limit to write for on the account a Studio post goes to — its
 * connector's `text_limits.limit`, computed by the backend's network registry
 * (X 280 unless the account is known Premium, Premium Basic included: 25,000).
 * A connector without it (not from `/api/accounts`) gets its platform's base.
 */
export function accountCharHardLimit(connector: LimitConnector): number {
  return connector.text_limits?.limit ?? postCharLimit(connector.platform)
}

/**
 * The limit a delivery to this account is refused past — its connector's
 * `text_limits.publish_limit` (X 280 only for an account X told us is free; an
 * account whose subscription is not read yet may be Premium Basic and keeps
 * 25,000). A connector without it gets its platform's widest ceiling.
 */
export function accountPublishCharLimit(connector: LimitConnector): number {
  return connector.text_limits?.publish_limit ?? postCharHardLimit(connector.platform)
}

/** `text`'s length as the network, and the account's own server (Mastodon), counts it. */
export function accountPostLength(connector: LimitConnector, text: string): number {
  return postLength(connector.platform, text, connector.text_limits?.url_chars)
}

/**
 * The accounts with their Mastodon content warning taken off their limits: every part carries it and the
 * server counts it with the text, so it is the room left that counters, issues and the assistant write for.
 */
export function withContentWarnings<C extends LimitConnector & { id: string }>(
  connectors: C[], networkSettingsOf: (id: string) => Record<string, unknown> | null | undefined,
): C[] {
  let changed = false
  const out = connectors.map((connector) => {
    const warning = connector.platform === "mastodon" ? networkSettingsOf(connector.id)?.spoiler_text : null
    const chars = typeof warning === "string" ? graphemeLength(warning.trim()) : 0
    if (!chars) return connector
    changed = true
    return { ...connector, contentWarningChars: chars, text_limits: {
      ...connector.text_limits,
      limit: Math.max(0, accountCharHardLimit(connector) - chars),
      publish_limit: Math.max(0, accountPublishCharLimit(connector) - chars),
    } }
  })
  return changed ? out : connectors
}

/** An X ceiling under X's Premium one is the free tier's: the notice says "without Premium". */
export function isXFreeTierLimit(connector: LimitConnector, limit: number): boolean {
  return connector.platform === "x" && limit < postCharHardLimit("x")
}

/** Measure every part in each destination's units and report the tightest margin. */
export function strictestTextLimit(
  connectors: readonly (LimitConnector | undefined)[],
  texts: readonly string[],
  limitFor = accountPublishCharLimit,
): { platform: string; limit: number; count: number } | null {
  let best: { platform: string; limit: number; count: number } | null = null
  for (const connector of connectors) {
    if (!connector) continue
    const platform = connector.platform
    const limit = limitFor(connector)
    const count = Math.max(0, ...texts.map((text) => accountPostLength(connector, text)))
    if (!best || limit - count < best.limit - best.count) best = { platform, limit, count }
  }
  return best
}

/** The platform's display name in the over-limit notice; an unknown id keeps its raw id. */
export function platformDisplayName(platform: string | null | undefined): string {
  return platformName(platform)
}

interface SessionPostLimitOptions {
  post: SessionPost
  editedContent: string
  threadEditing: boolean
  pendingParts?: string[]
  postIsThread: boolean
  singleDeliveryConnectionId: string | null
  activeConnector?: ConnectorResponse
  activePlatform: string | null
  /** An account's own version being edited, as typed now. */
  live?: { accountId: string; parts: string[] }
  /** The card has version tabs: an account's own version stands before the shared parts being typed on All. */
  ownFirst?: boolean
}

export function sessionPostLimits({
  post, editedContent, threadEditing, pendingParts, postIsThread,
  singleDeliveryConnectionId, activeConnector, activePlatform, live, ownFirst = false,
}: SessionPostLimitOptions) {
  const targetTexts = (connector: ConnectorResponse, justSavedParts?: string[]): string[] => {
    const settingsForTarget = post.perConnectionSettings?.[connector.id]
    if (live?.accountId === connector.id && live.parts.length) return live.parts
    if (ownFirst && settingsForTarget?.partsOverride?.length) return settingsForTarget.partsOverride
    if (ownFirst && singleDeliveryConnectionId !== connector.id && typeof settingsForTarget?.contentOverride === "string") {
      return [settingsForTarget.contentOverride]
    }
    const parts = justSavedParts
      ?? (threadEditing ? pendingParts : null)
      ?? settingsForTarget?.partsOverride
      ?? (postIsThread ? post.parts : null)
    if (parts?.length) return parts
    // `""` too: an Instagram/Facebook account's own blank caption.
    const ownText = settingsForTarget?.contentOverride
    return [singleDeliveryConnectionId === connector.id || typeof ownText !== "string"
      ? editedContent
      : ownText]
  }
  const overLimitForConnector = (connector: ConnectorResponse, justSavedParts?: string[]): number => {
    const limit = accountCharHardLimit(connector)
    return Math.max(0, ...targetTexts(connector, justSavedParts).map((part) => accountPostLength(connector, part) - limit))
  }
  const overLimitBy = activeConnector
    ? overLimitForConnector(activeConnector)
    : activePlatform
      ? Math.max(0, ...((threadEditing ? pendingParts : null)
        ?? (postIsThread ? post.parts : null)
        ?? [editedContent]).map((content) => postLength(activePlatform, content) - postCharHardLimit(activePlatform)))
      : 0
  // The thread parts over the active account's limit, 1-based: named on the card.
  const activeTexts = activeConnector ? targetTexts(activeConnector) : []
  const overParts = activeConnector && activeTexts.length > 1
    ? activeTexts.flatMap((text, index) =>
      accountPostLength(activeConnector, text) > accountCharHardLimit(activeConnector) ? [index + 1] : [])
    : []
  const accountLimit = activeConnector ? accountCharHardLimit(activeConnector) : null
  return { overLimitForConnector, overLimitBy, overParts, accountLimit, targetTexts }
}
