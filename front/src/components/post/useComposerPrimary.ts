import { useEffect, useRef } from "react"
import { useIntl } from "react-intl"
import { canThread, canGhost } from "@/types/post"
import { networksSnapshot, threadMode } from "@/lib/networkLimits"
import { networkName } from "@/lib/capabilities"
import { accountLabel } from "@/lib/platformNames"
import type { ConnectorResponse } from "@/types/connector"
import { DEFAULT_PLATFORM_SETTINGS } from "@/components/post/useComposerPlatformSettings"
import type { ComposerArchiveStage } from "@/components/post/composerContext"
import { useGhostDisabledReason } from "@/components/post/useGhostDisabledReason"

/**
 * The post's saved account (`social_connection_id`) follows the channel row:
 * the first selected channel, null once every channel is unticked. There is
 * no "primary account" to pick; this hook keeps the stored one in line and
 * derives the editor's identity, the active tab's settings, and the ghost
 * and thread rules from the selection.
 */
export function useComposerPrimary(ctx: ComposerArchiveStage) {
  const {
    open, connectors, user, setNewPostConnectionId, newPostConnectionId,
    setConnectionPlatformSettings, isThread,
    setIsThread, threadPartsRef, activeCopyTarget, settingsForConnection,
    postConnectionIds, variantConnectionIds, variantConnectors, hasMedia, selectedConnector,
  } = ctx
  const intl = useIntl()

  const hasDeliveryTargets = variantConnectors.length > 0
  const hasMultipleDeliveryTargets = variantConnectors.length > 1
  const composerConnector = variantConnectors.length === 1
    ? variantConnectors[0]
    : selectedConnector
  const avatarUrl = composerConnector?.platform_avatar_url ?? user?.avatar_url
  const platform = hasMultipleDeliveryTargets ? null : (composerConnector?.platform ?? null)
  const assistantTargetConnector = activeCopyTarget === "shared"
    ? null
    : connectors.find((connector) => connector.id === activeCopyTarget)
  const activeComposerConnector = assistantTargetConnector ?? composerConnector
  const activeSettingsConnector = hasMultipleDeliveryTargets
    ? assistantTargetConnector
    : composerConnector
  const activeSettings = activeSettingsConnector
    ? settingsForConnection(activeSettingsConnector.id)
    : DEFAULT_PLATFORM_SETTINGS
  // Which version the assistant edits, said only when it is not obvious: a
  // channel's own tab names its handle; All channels says nothing.
  const assistantTargetHandle = assistantTargetConnector?.platform_username
    ? accountLabel(assistantTargetConnector)
    : null
  // The network of the version being edited (its own tab, or the one account):
  // its catalog thread mode says whether a part can be added and what it is.
  const threadPlatform = hasMultipleDeliveryTargets ? (assistantTargetConnector?.platform ?? null) : platform
  // All channels of several: parts are on while any channel takes them (one
  // that does not gets a warning and its own version, ComposerEditorPane);
  // off when none does (two LinkedIn accounts). Unknown until the catalog lands.
  const sharedNoThreads = hasMultipleDeliveryTargets && !assistantTargetConnector && networksSnapshot() !== null
    && !variantConnectors.some((connector) => canThread(connector.platform))
  const refusingPlatform = threadPlatform
  const threadingAllowed = !sharedNoThreads && (!threadPlatform || canThread(threadPlatform))
  // The shared (All channels) editor always says both, as a global
  // editor should — none, one or many ticked; an account's own tab says its
  // network's word.
  const partMode: "thread" | "comment" | "mixed" = !assistantTargetConnector
    ? "mixed"
    : threadMode(threadPlatform) === "comment" ? "comment" : "thread"
  const threadDisabledReason = threadingAllowed ? null : intl.formatMessage(
    { id: "composer.editor.no_threads", defaultMessage: "Threads and comments aren't available on {network}" },
    // All of several where none takes them: every one named, as the chat card says it.
    { network: sharedNoThreads
      ? intl.formatList([...new Set(variantConnectors.map((connector) => networkName(connector.platform)))], { type: "conjunction" })
      : networkName(refusingPlatform) },
  )

  // Ghost posts are Threads-only, text-only, single-part. The toggle is enabled
  // only when there's no media and we're not threading.
  const ghostEligible = canGhost(platform)
  const ghostDisabledReason = useGhostDisabledReason(isThread, hasMedia)

  // Defensive: clear the ghost flag if the post somehow gains media or becomes
  // a thread, so we never persist/publish an invalid ghost.
  useEffect(() => {
    if (!hasMedia && !isThread) return
    setConnectionPlatformSettings((previous) => {
      if (!Object.values(previous).some((entry) => entry.isGhost)) return previous
      return Object.fromEntries(
        Object.entries(previous).map(([connectionId, entry]) => [
          connectionId,
          entry.isGhost ? { ...entry, isGhost: false } : entry,
        ]),
      )
    })
  }, [setConnectionPlatformSettings, hasMedia, isThread])

  const ghostDeliveryConnection = [...variantConnectionIds]
    .map((connectionId) => ({
      connectionId,
      settings: settingsForConnection(connectionId),
      connector: connectors.find((item) => item.id === connectionId),
    }))
    .find(({ connector, settings }) => connector?.platform === "threads" && settings.isGhost)
  const mediaDisabledForGhost = !!ghostDeliveryConnection
  const mediaGhostTooltip = ghostDeliveryConnection?.connector
    ? intl.formatMessage(
        { id: "composer.account.ghost_blocks_media", defaultMessage: "Turn off Ghost post for {handle} to add media" },
        { handle: accountLabel(ghostDeliveryConnection.connector) },
      )
    : intl.formatMessage({ id: "posts.card.ghost_unavailable", defaultMessage: "Not available for ghost posts" })
  const threadBlockedByGhost = !!ghostDeliveryConnection
  const threadSettingsTooltip = ghostDeliveryConnection?.connector
    ? intl.formatMessage(
        { id: "composer.account.ghost_blocks_thread", defaultMessage: "Turn off Ghost post for {handle} to make a thread" },
        { handle: accountLabel(ghostDeliveryConnection.connector) },
      )
    : intl.formatMessage({ id: "posts.card.ghost_unavailable", defaultMessage: "Not available for ghost posts" })

  /**
   * Make `connector` the saved account. Its settings are its own map entry, so
   * nothing of the previous account's (a topic, a community) carries over.
   */
  const adoptPrimary = (connector: ConnectorResponse) => {
    setNewPostConnectionId(connector.id)
    if (!canThread(connector.platform) && variantConnectors.length === 1) {
      setIsThread(false)
      threadPartsRef.current = []
    }
  }

  // The first selected channel is the saved account; with none selected after
  // the user had some, the post has no account (a draft for no one).
  const hadSelectionRef = useRef(false)
  useEffect(() => {
    if (!open) {
      hadSelectionRef.current = false
      return
    }
    if (variantConnectors.length === 0) {
      if (hadSelectionRef.current && newPostConnectionId !== null) {
        setNewPostConnectionId(null)
      }
      return
    }
    hadSelectionRef.current = true
    // One the post already went to stays its account when more channels are added.
    if (connectors.some((connector) => connector.id === newPostConnectionId && postConnectionIds.has(connector.id))) return
    const first = variantConnectors.find((connector) => connector.id === [...variantConnectionIds][0])
      ?? variantConnectors[0]
    adoptPrimary(first)
    // adoptPrimary is an event helper; the selection and the saved id are what trigger this.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, variantConnectors, newPostConnectionId])

  return {
    hasDeliveryTargets, hasMultipleDeliveryTargets, composerConnector, avatarUrl,
    platform, activeComposerConnector, activeSettingsConnector, activeSettings,
    assistantTargetHandle, threadingAllowed, partMode, threadDisabledReason, ghostEligible, ghostDisabledReason,
    mediaDisabledForGhost, mediaGhostTooltip, threadBlockedByGhost, threadSettingsTooltip,
  }
}
