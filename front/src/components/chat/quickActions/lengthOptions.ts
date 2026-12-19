import { CUT_OPTIONS } from "@/config/quickActions"
import { accountCharHardLimit } from "@/components/post/sessionPostLimits"
import type { ConnectorResponse } from "@/types/connector"

type LimitConnector = Pick<ConnectorResponse, "id" | "platform"> & Partial<Pick<ConnectorResponse, "text_limits">>

/**
 * The longest post the chat's accounts take: the widest of their own limits (X 280 unless
 * Premium, Threads 500, …); null with none chosen. A length past it fits no network the post
 * goes to (1,000 offered for an X post, charged, then cut to 280).
 */
export function chatMaxChars(connectors: readonly LimitConnector[], selectedIds: readonly string[]): number | null {
  const chosen = connectors.filter((c) => selectedIds.includes(c.id))
  return chosen.length ? Math.max(...chosen.map(accountCharHardLimit)) : null
}

/** The length choices that fit `maxChars` (all of them when it is unknown). */
export function lengthOptionsFor(maxChars: number | null | undefined): typeof CUT_OPTIONS {
  return maxChars ? CUT_OPTIONS.filter((o) => Number(o.value) <= maxChars) : CUT_OPTIONS
}
