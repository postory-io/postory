"use client"

import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { studioMutationError } from "@/lib/studioMutationError"
import type { Post, PerConnectionSettings } from "@/types/post"

/** The post fields the per-account settings cache is seeded and merged from. */
export interface PostCardSettingsSource {
  perConnectionSettings?: Record<string, PerConnectionSettings>
  socialConnectionId: string | null
  topicTag: string | null
  communityId: string | null
  shareWithFollowers: boolean
  isGhost: boolean
}

/** One per-account settings write, as both the posts and the sessions API take it. */
export interface PostCardSettingsPatch {
  socialConnectionId: string | null
  topicTag?: string | null
  communityId?: string | null
  shareWithFollowers?: boolean
  isGhost?: boolean
}

export interface PostCardSettingsOptions {
  source: PostCardSettingsSource
  /** Seeds the active entry when the post has no account of its own (the chat's bound account). */
  fallbackConnectionId?: string | null
  /** The account whose settings the card shows and edits. */
  effectiveConnectionId: string | null
  /**
   * Persists one settings write. A returned Post is merged back into the
   * cache; null means this card cannot save yet — every handler is a no-op.
   */
  save: ((patch: PostCardSettingsPatch) => Promise<Post | void>) | null
  /** While true, edits are refused with a warning (the chat agent is running). */
  isLocked?: boolean
}

/**
 * Per-account platform settings (Threads topic tag, X community + share flag,
 * Threads ghost) shared by PostCard and SessionPostCard. Owns the cache and its
 * server-merge effect; call it where the card ran that effect.
 */
export function usePostCardSettings({
  source,
  fallbackConnectionId,
  effectiveConnectionId,
  save,
  isLocked = false,
}: PostCardSettingsOptions) {
  const { formatMessage } = useIntl()
  const warnLocked = () => toast.warning(formatMessage({
    id: "post_studio.settings.locked_warning",
    defaultMessage: "Can't save while agent is running. Try when it finishes.",
  }))
  const {
    perConnectionSettings,
    socialConnectionId,
    topicTag,
    communityId,
    shareWithFollowers,
    isGhost,
  } = source
  const [isSaving, setIsSaving] = useState(false)

  // Per-account settings cache. Seeded from server state, including the
  // currently-active connection's top-level values as a backfill so posts
  // created before this feature existed still have their active values.
  const [settingsMap, setSettingsMap] = useState<Record<string, PerConnectionSettings>>(() => {
    const map: Record<string, PerConnectionSettings> = { ...(perConnectionSettings ?? {}) }
    const activeId = socialConnectionId ?? fallbackConnectionId ?? null
    if (activeId && !map[activeId]) {
      map[activeId] = {
        topicTag: topicTag ?? null,
        communityId: communityId ?? null,
        shareWithFollowers: shareWithFollowers ?? true,
        isGhost: isGhost ?? false,
      }
    }
    return map
  })

  const mergeSettingsFromServer = useCallback((next: Post) => {
    setSettingsMap((prev) => {
      const merged: Record<string, PerConnectionSettings> = { ...prev, ...(next.perConnectionSettings ?? {}) }
      if (next.socialConnectionId && !merged[next.socialConnectionId]) {
        merged[next.socialConnectionId] = {
          topicTag: next.topicTag ?? null,
          communityId: next.communityId ?? null,
          shareWithFollowers: next.shareWithFollowers ?? true,
          isGhost: next.isGhost ?? false,
        }
      }
      return merged
    })
  }, [])

  useEffect(() => {
    // Whenever the server-side post changes (parent reload), re-merge any
    // new per-connection settings into our local cache.
    setSettingsMap((prev) => {
      const merged: Record<string, PerConnectionSettings> = { ...prev, ...(perConnectionSettings ?? {}) }
      const activeId = socialConnectionId ?? fallbackConnectionId ?? null
      if (activeId && !merged[activeId]) {
        merged[activeId] = {
          topicTag: topicTag ?? null,
          communityId: communityId ?? null,
          shareWithFollowers: shareWithFollowers ?? true,
          isGhost: isGhost ?? false,
        }
      }
      return merged
    })
  }, [perConnectionSettings, socialConnectionId, topicTag, communityId, shareWithFollowers, isGhost, fallbackConnectionId])

  const activeId = effectiveConnectionId ?? null
  const activeSettings: PerConnectionSettings = (activeId && settingsMap[activeId]) || {}
  const editedTopicTag = activeSettings.topicTag ?? null
  const editedCommunityId = activeSettings.communityId ?? null
  const editedShareWithFollowers = activeSettings.shareWithFollowers ?? true
  const editedIsGhost = activeSettings.isGhost ?? false

  const patchActiveSettings = (patch: Partial<PerConnectionSettings>) => {
    if (!activeId) return
    setSettingsMap((prev) => ({
      ...prev,
      [activeId]: { ...(prev[activeId] ?? {}), ...patch },
    }))
  }

  // Seed a blank entry for a newly chosen connection — per-account settings
  // should NOT carry over from the previous account.
  const seedConnection = (connectionId: string) => {
    setSettingsMap((prev) =>
      prev[connectionId]
        ? prev
        : {
            ...prev,
            [connectionId]: { topicTag: null, communityId: null, shareWithFollowers: true, isGhost: false },
          }
    )
  }

  // One write: persist, merge what the server returned, or run `revert`.
  const persist = async (patch: Omit<PostCardSettingsPatch, "socialConnectionId">, revert: () => void) => {
    if (!save) return
    setIsSaving(true)
    try {
      const updated = await save({ socialConnectionId: activeId, ...patch })
      if (updated) mergeSettingsFromServer(updated)
    } catch (error) {
      revert()
      toast.error(studioMutationError(error, formatMessage({ id: "post_studio.post.setting_failed", defaultMessage: "Couldn't save setting. Try again." }), formatMessage))
    } finally {
      setIsSaving(false)
    }
  }

  const setTopicTagLocal = (value: string | null) => {
    patchActiveSettings({ topicTag: value })
  }

  const handleTopicTagBlur = async (committedValue?: string | null) => {
    if (!save) return
    const tagToSave = committedValue !== undefined ? committedValue : editedTopicTag
    const prevEntry = activeId ? settingsMap[activeId] : undefined
    const previousTag = prevEntry?.topicTag ?? null
    if (tagToSave === previousTag) return
    if (isLocked) {
      warnLocked()
      patchActiveSettings({ topicTag: previousTag })
      return
    }
    patchActiveSettings({ topicTag: tagToSave })
    await persist({ topicTag: tagToSave }, () => patchActiveSettings({ topicTag: previousTag }))
  }

  const setCommunityIdLocal = (value: string | null) => {
    patchActiveSettings({ communityId: value })
  }

  const handleCommunityIdBlur = async (committedValue?: string | null) => {
    if (!save) return
    const idToSave = committedValue !== undefined ? committedValue : editedCommunityId
    const prevEntry = activeId ? settingsMap[activeId] : undefined
    const previousCommunity = prevEntry?.communityId ?? null
    if (idToSave === previousCommunity) return
    if (isLocked) {
      warnLocked()
      patchActiveSettings({ communityId: previousCommunity })
      return
    }
    const wasEmpty = previousCommunity === null
    const nextShare = idToSave
      ? (wasEmpty ? true : (prevEntry?.shareWithFollowers ?? true))
      : true
    patchActiveSettings({ communityId: idToSave, shareWithFollowers: nextShare })
    await persist(
      { communityId: idToSave, shareWithFollowers: nextShare },
      () => patchActiveSettings({
        communityId: previousCommunity,
        shareWithFollowers: prevEntry?.shareWithFollowers ?? true,
      }),
    )
  }

  const handleShareWithFollowersChange = async (value: boolean) => {
    if (!save) return
    if (isLocked) {
      warnLocked()
      return
    }
    const prev = activeId ? settingsMap[activeId]?.shareWithFollowers ?? true : true
    patchActiveSettings({ shareWithFollowers: value })
    await persist({ shareWithFollowers: value }, () => patchActiveSettings({ shareWithFollowers: prev }))
  }

  const handleGhostChange = async (value: boolean) => {
    if (!save) return
    if (isLocked) {
      warnLocked()
      return
    }
    const prev = activeId ? settingsMap[activeId]?.isGhost ?? false : false
    patchActiveSettings({ isGhost: value })
    await persist({ isGhost: value }, () => patchActiveSettings({ isGhost: prev }))
  }

  return {
    settingsMap,
    isSaving,
    setIsSaving,
    editedTopicTag,
    editedCommunityId,
    editedShareWithFollowers,
    editedIsGhost,
    mergeSettingsFromServer,
    seedConnection,
    setTopicTagLocal,
    handleTopicTagBlur,
    setCommunityIdLocal,
    handleCommunityIdBlur,
    handleShareWithFollowersChange,
    handleGhostChange,
  }
}
