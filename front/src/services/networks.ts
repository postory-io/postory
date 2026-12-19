import { apiRequest } from "@/services/api"
import type { NetworksCatalog } from "@/lib/networkLimits"
import type { PerConnectionSettings } from "@/types/post"
import type { ConnectionPlatformSettingsInput } from "@/services/posts"

/** Every network's text limits, media rules, capabilities and settings schema. */
export async function fetchNetworks(): Promise<NetworksCatalog> {
  return apiRequest<NetworksCatalog>("/api/networks", { method: "GET" })
}

/** The composer's per-account settings as the API takes them (post and Studio saves alike). */
export function serializeConnectionPlatformSettings(
  settings: Record<string, ConnectionPlatformSettingsInput>,
) {
  return Object.fromEntries(
    Object.entries(settings).map(([connectionId, entry]) => [
      connectionId,
      {
        ...(entry.topicTag !== undefined ? { topic_tag: entry.topicTag } : {}),
        ...(entry.communityId !== undefined ? { community_id: entry.communityId } : {}),
        ...(entry.shareWithFollowers !== undefined
          ? { share_with_followers: entry.shareWithFollowers }
          : {}),
        ...(entry.isGhost !== undefined ? { is_ghost: entry.isGhost } : {}),
        ...(entry.networkSettings ?? {}),
      },
    ]),
  )
}

export interface BackendPerConnectionSettings {
  content_override?: string | null
  parts_override?: string[] | null
  topic_tag?: string | null
  community_id?: string | null
  share_with_followers?: boolean
  is_ghost?: boolean
  /** This account is one of the draft's targets (beside the primary). */
  target?: boolean
  /** This account's own first comment ("" = none on it). */
  comment_override?: string
  /** The network's other per-account settings (`reply_settings`, `reply_gate`, …), by their schema names. */
  [networkSetting: string]: unknown
}

/** Entry keys with their own field on `PerConnectionSettings`; the rest are network settings. */
const MAPPED_ENTRY_KEYS = new Set([
  "content_override", "parts_override", "topic_tag", "community_id", "share_with_followers", "is_ghost", "target",
  "comment_override",
])

/** An entry's network settings, only when it holds any (an entry keeps its shape otherwise). */
export function networkSettingsOf(entry: BackendPerConnectionSettings | undefined): Pick<PerConnectionSettings, "networkSettings"> {
  const rest = Object.entries(entry ?? {}).filter(([key]) => !MAPPED_ENTRY_KEYS.has(key))
  return rest.length ? { networkSettings: Object.fromEntries(rest) } : {}
}
