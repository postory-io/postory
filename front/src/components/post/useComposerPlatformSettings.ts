import { useState, useCallback, useMemo } from "react"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"
import type { ConnectionPlatformSettingsInput } from "@/services/posts"
import type { ComposerStateStage } from "@/components/post/composerContext"
import { settingsSchema } from "@/lib/networkLimits"
import { useNetworks } from "@/contexts/NetworksContext"
import { rememberedFields, useLastSettings, withLastChoices } from "@/services/lastSettings"

export type ComposerPlatformSettings = Required<ConnectionPlatformSettingsInput>

export const DEFAULT_PLATFORM_SETTINGS: ComposerPlatformSettings = {
  topicTag: null,
  communityId: null,
  shareWithFollowers: true,
  isGhost: false,
  networkSettings: {},
}

export function hydratePlatformSettings(post: Post): Record<string, ComposerPlatformSettings> {
  const hydrated = Object.fromEntries(
    Object.entries(post.perConnectionSettings ?? {}).map(([connectionId, entry]) => [
      connectionId,
      {
        topicTag: entry.topicTag ?? null,
        communityId: entry.communityId ?? null,
        shareWithFollowers: entry.shareWithFollowers ?? true,
        isGhost: entry.isGhost ?? false,
        networkSettings: entry.networkSettings ?? {},
      },
    ]),
  )
  if (post.socialConnectionId) {
    const entry = post.perConnectionSettings?.[post.socialConnectionId]
    hydrated[post.socialConnectionId] = {
      topicTag: entry?.topicTag ?? post.topicTag,
      communityId: entry?.communityId ?? post.communityId,
      shareWithFollowers: entry?.shareWithFollowers ?? post.shareWithFollowers,
      isGhost: entry?.isGhost ?? post.isGhost,
      networkSettings: entry?.networkSettings ?? {},
    }
  }
  return hydrated
}

/** Settings with their own composer field; the network's others ride in `networkSettings`. */
const LEGACY_SETTING_KEYS = new Set(["topic_tag", "community_id", "share_with_followers", "is_ghost"])

/**
 * What the save sends for one account: Threads' topic and ghost flag, X's
 * community, and every other field its network's settings schema declares
 * (`reply_settings`, `reply_control`, the Bluesky gates). Null when nothing applies.
 */
export function settingsPayload(
  platform: string | undefined,
  settings: ComposerPlatformSettings,
): ConnectionPlatformSettingsInput | null {
  const schemaFields = Object.keys((settingsSchema(platform)?.properties ?? {}) as Record<string, unknown>)
  const network = Object.fromEntries(
    Object.entries(settings.networkSettings ?? {})
      .filter(([key]) => schemaFields.includes(key) && !LEGACY_SETTING_KEYS.has(key)),
  )
  const networkPart = Object.keys(network).length ? { networkSettings: network } : {}
  if (platform === "threads") return { topicTag: settings.topicTag, isGhost: settings.isGhost, ...networkPart }
  if (platform === "x") {
    return { communityId: settings.communityId, shareWithFollowers: settings.shareWithFollowers, ...networkPart }
  }
  return Object.keys(network).length ? { networkSettings: network } : null
}

const NO_CONNECTORS: ConnectorResponse[] = []

export function useComposerPlatformSettings(ctx: ComposerStateStage) {
  const {
    connectors, newPostConnectionId, setHasPendingEdits, planResolved, open,
    selectedScheduleAccounts, selectedPublishAccounts, heldPostAccounts,
  } = ctx

  // One home per account: the composer's own account reads its settings from
  // the same map as every other (the post-level fields are derived, never a copy).
  const [connectionPlatformSettings, setConnectionPlatformSettings] = useState<
    Record<string, ComposerPlatformSettings>
  >({})

  // A setting the network remembers (TikTok's audience) opens as last chosen on that account.
  useNetworks()
  const last = useLastSettings(open ? connectors : NO_CONNECTORS)
  const settingsForConnection = useCallback(
    (connectionId: string): ComposerPlatformSettings => {
      const own = connectionPlatformSettings[connectionId] ?? DEFAULT_PLATFORM_SETTINGS
      const networkSettings = withLastChoices(own.networkSettings, last[connectionId]?.value)
      return networkSettings === own.networkSettings ? own : { ...own, networkSettings }
    },
    [connectionPlatformSettings, last],
  )
  const lastPending = useCallback((connectionId: string): boolean => !last[connectionId]
    && rememberedFields(connectors.find((connector) => connector.id === connectionId)?.platform).length > 0, [last, connectors])
  const primarySettings = newPostConnectionId ? settingsForConnection(newPostConnectionId) : DEFAULT_PLATFORM_SETTINGS
  const newPostTopicTag = primarySettings.topicTag
  const newPostCommunityId = primarySettings.communityId
  const newPostShareWithFollowers = primarySettings.shareWithFollowers
  const newPostIsGhost = primarySettings.isGhost

  const patchConnectionPlatformSettings = useCallback((
    connectionId: string,
    patch: Partial<ComposerPlatformSettings>,
  ) => {
    setHasPendingEdits(true)
    setConnectionPlatformSettings((previous) => ({
      ...previous,
      [connectionId]: { ...(previous[connectionId] ?? DEFAULT_PLATFORM_SETTINGS), ...patch },
    }))
  }, [setHasPendingEdits])

  const connectionPlatformSettingsPayload = useMemo(() => {
    const byId = new Map(connectors.map((connector) => [connector.id, connector]))
    // Only the post's accounts say their settings: a channel unticked in this
    // opening keeps what it had on the server (re-ticked, its edits come back
    // from state), and a value typed there before the untick — no longer on
    // screen — never refuses the save (a YouTube title 422'd an X draft).
    // Before the post's rows are read the selection is not its accounts yet.
    const members = new Set([...selectedScheduleAccounts, ...selectedPublishAccounts, ...heldPostAccounts])
    const payload: Record<string, ConnectionPlatformSettingsInput> = {}
    for (const [connectionId, settings] of Object.entries(connectionPlatformSettings)) {
      if (planResolved && connectionId !== newPostConnectionId && !members.has(connectionId)) continue
      const entry = settingsPayload(byId.get(connectionId)?.platform, settings)
      if (entry) payload[connectionId] = entry
    }
    // The saved account always says its settings, its network's defaults when untouched.
    if (newPostConnectionId && !payload[newPostConnectionId]) {
      const entry = settingsPayload(byId.get(newPostConnectionId)?.platform, DEFAULT_PLATFORM_SETTINGS)
      if (entry) payload[newPostConnectionId] = entry
    }
    return payload
  }, [
    connectionPlatformSettings, connectors, newPostConnectionId, planResolved,
    selectedScheduleAccounts, selectedPublishAccounts, heldPostAccounts,
  ])

  return {
    newPostTopicTag, newPostCommunityId, newPostShareWithFollowers, newPostIsGhost,
    connectionPlatformSettings, setConnectionPlatformSettings, settingsForConnection,
    patchConnectionPlatformSettings, connectionPlatformSettingsPayload, lastPending,
  }
}
