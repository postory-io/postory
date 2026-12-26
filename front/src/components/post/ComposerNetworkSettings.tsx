"use client"

import { useEffect, useState } from "react"
import { useIntl } from "react-intl"
import { AccountPublishExtras } from "@/components/post/AccountPublishExtras"
import { chainsReplies } from "@/lib/deliveryPlanPreview"
import type { ComposerView } from "@/components/post/composerContext"
import type { ComposerPlatformSettings } from "@/components/post/useComposerPlatformSettings"
import { NetworkSettingsPanel } from "@/components/post/NetworkSettingsPanel"
import { OPEN_NETWORK_SETTINGS_EVENT } from "@/components/post/composerIssues"

/** One channel: the toolbar's Ghost post toggle already shows its ghost field. */
const TOOLBAR_FIELDS: ReadonlySet<string> = new Set(["is_ghost"])

/** A delivery already on the network (or going out): its post type can no longer change. */
export function isOutChannel(state: string): boolean {
  return state === "published" || state === "tiktok_inbox" || state === "publishing"
}

/** What a delivery already out shows but can no longer change: the type it went out as. */
const LOCKED_WHEN_OUT: ReadonlySet<string> = new Set(["post_type"])

/** The composer's settings for one account, by the schema's field names. */
export function settingsValues(settings: ComposerPlatformSettings): Record<string, unknown> {
  return {
    ...settings.networkSettings,
    topic_tag: settings.topicTag,
    community_id: settings.communityId,
    share_with_followers: settings.shareWithFollowers,
    is_ghost: settings.isGhost,
  }
}

/** A panel change as the composer's settings patch, keeping its old pairings. */
export function settingsPatch(
  current: ComposerPlatformSettings,
  patch: Record<string, unknown>,
): Partial<ComposerPlatformSettings> {
  const out: Partial<ComposerPlatformSettings> = {}
  const network: Record<string, unknown> = { ...current.networkSettings }
  for (const [field, value] of Object.entries(patch)) {
    if (field === "topic_tag") out.topicTag = (value as string | null) ?? null
    else if (field === "community_id") {
      out.communityId = (value as string | null) ?? null
      // Sharing with followers only means something inside a Community.
      if (!value) out.shareWithFollowers = true
    } else if (field === "share_with_followers") out.shareWithFollowers = Boolean(value)
    else if (field === "is_ghost") {
      out.isGhost = Boolean(value)
      if (value) out.topicTag = null
    } else network[field] = value
  }
  // Only a reel can be a trial: another type ends it (the server refuses the pair).
  if (patch.post_type !== undefined && patch.post_type !== "reel" && network.trial_reel) network.trial_reel = "off"
  if (Object.keys(network).length !== Object.keys(current.networkSettings).length
    || Object.entries(network).some(([key, value]) => current.networkSettings[key] !== value)) {
    out.networkSettings = network
  }
  return out
}

/**
 * The network settings block of the account being edited: every field of its
 * network's schema on a multi-account post's version tab; on a single-account
 * post the fields the account bar does not already show.
 */
export function ComposerNetworkSettings({ c }: { c: ComposerView }) {
  const { formatMessage } = useIntl()
  const {
    activeSettingsConnector, hasMultipleDeliveryTargets, settingsForConnection,
    patchConnectionPlatformSettings, isThread, hasMedia, commentOverrides,
    setCommentOverride, publishPrefs, ensurePublishPrefs, storePublishPrefs, channelStateOf, effectivePartsFor, lastPending,
  } = c
  // The comment and the finisher exist only where replies chain.
  const chainId = activeSettingsConnector && chainsReplies(activeSettingsConnector.platform)
    ? activeSettingsConnector.id
    : null
  useEffect(() => {
    if (chainId) ensurePublishPrefs(chainId)
  }, [chainId, ensurePublishPrefs])
  // An issue in this account's settings (its own first comment) opens them.
  const [openRequest, setOpenRequest] = useState(0)
  const settingsId = activeSettingsConnector?.id
  useEffect(() => {
    const onRequest = (event: Event) => {
      if ((event as CustomEvent<string>).detail === settingsId) setOpenRequest((value) => value + 1)
    }
    window.addEventListener(OPEN_NETWORK_SETTINGS_EVENT, onRequest)
    return () => window.removeEventListener(OPEN_NETWORK_SETTINGS_EVENT, onRequest)
  }, [settingsId])
  if (!activeSettingsConnector) return null
  const known = new Map([...c.threadInitialParts.flatMap((part) => part.media), ...c.threadMedia, ...c.newPostMedia].map((item) => [item.id, item]))
  const media = (effectivePartsFor(activeSettingsConnector.id)[0]?.mediaIds ?? [])
    .flatMap((id) => known.get(id) ?? [])
    .filter((item) => item.status !== "removed")
  const settings = settingsForConnection(activeSettingsConnector.id)
  const override = chainId ? commentOverrides[chainId] : undefined
  const prefs = chainId ? publishPrefs[chainId] : undefined
  const extraSummary = [
    ...(override !== undefined
      ? [override
          ? formatMessage({ id: "composer.comment_override.summary", defaultMessage: "Own comment" })
          : formatMessage({ id: "composer.comment_override.summary_none", defaultMessage: "No comment" })]
      : []),
    ...(prefs?.finisher_enabled
      ? [formatMessage({ id: "composer.finisher.summary", defaultMessage: "Finisher: on" })]
      : []),
  ]
  return (
    // No key: open or closed stays as it was when another version tab is picked.
    <NetworkSettingsPanel
      connector={activeSettingsConnector}
      values={settingsValues(settings)}
      onChange={(patch) => patchConnectionPlatformSettings(activeSettingsConnector.id, settingsPatch(settings, patch))}
      context={{ isThread, hasMedia, lastPending: lastPending(activeSettingsConnector.id) }}
      hiddenFields={hasMultipleDeliveryTargets ? undefined : TOOLBAR_FIELDS}
      lockedFields={isOutChannel(channelStateOf(activeSettingsConnector)) ? LOCKED_WHEN_OUT : undefined}
      itemCount={media.length}
      mediaKind={media[0]?.mediaType}
      media={media}
      extraSummary={extraSummary}
      openRequest={openRequest}
    >
      {chainId && (
        <AccountPublishExtras
          key={chainId}
          connector={activeSettingsConnector}
          // With one destination its own comment is the shared one; one it
          // already has stays shown, or nothing could fix or remove it.
          showCommentOverride={hasMultipleDeliveryTargets || override !== undefined}
          commentOverride={override}
          onCommentOverride={(value) => setCommentOverride(chainId, value)}
          prefs={prefs}
          onPrefsSaved={storePublishPrefs}
        />
      )}
    </NetworkSettingsPanel>
  )
}
