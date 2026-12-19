import { isPublishableNetwork } from "@/lib/networkLimits"
import { requiresReconnectForAutoPublish } from "@/components/post/scheduleAccountAvailability"
import type { ConnectorResponse } from "@/types/connector"
import type { ScheduledPost } from "@/types/scheduled-post"

export { isPublishableNetwork }

/**
 * The most channels one post can go to: the API's cap on a post's
 * `target_connection_ids` and on a schedule call's entries (20).
 */
export const MAX_POST_CHANNELS = 20

/**
 * The most accounts one chat post (a draft) can go to: the server's `MAX_DRAFT_ACCOUNTS`, the same on the card,
 * the agent, MCP and the API.
 */
export const MAX_DRAFT_ACCOUNTS = 10

/**
 * The composer's channel row: every connected account a post can go to (not
 * suspended by the plan, on a network that takes posts), plus any account the
 * post already goes to — an opened plan never hides one of its own.
 */
export function channelConnectors(
  connectors: readonly ConnectorResponse[],
  selectedIds: ReadonlySet<string>,
): ConnectorResponse[] {
  return connectors.filter((connector) =>
    selectedIds.has(connector.id)
    || (!connector.suspended && isPublishableNetwork(connector.platform)))
}

/** What a channel's avatar says about it, most important first. */
export type ChannelState = "published" | "deleted" | "tiktok_inbox" | "publishing" | "failed" | "reconnect" | "ready"

export function channelState(
  connector: ConnectorResponse,
  row: Pick<ScheduledPost, "status" | "tiktokInbox" | "platformDeleted"> | undefined,
): ChannelState {
  // Published, then deleted from its platform by Postory; a TikTok upload is
  // delivered once it is in the creator's TikTok inbox.
  if (row?.status === "published") return row.platformDeleted ? "deleted" : row.tiktokInbox ? "tiktok_inbox" : "published"
  // A failure the account got later through another delivery.
  if (row?.status === "superseded") return "published"
  if (row?.status === "publishing") return "publishing"
  if (row?.status === "failed") return "failed"
  if (requiresReconnectForAutoPublish(connector)) return "reconnect"
  return "ready"
}

let openComposers = 0

/**
 * An open composer holds an unsaved post: a flow that would leave the page
 * (X's reconnect, its OAuth in this tab) goes to Channels in another tab while
 * one is open. Returns the composer's release.
 */
export function holdComposerOpen(): () => void {
  openComposers += 1
  let released = false
  return () => {
    if (released) return
    released = true
    openComposers -= 1
  }
}

export const isComposerOpen = (): boolean => openComposers > 0

/** Window event: the composer opened Channels in another tab; reread the accounts on return. */
export const CHANNELS_OPENED_EVENT = "postory:composer-channels-opened"

/**
 * Open Settings → Channels (to reconnect or connect an account) in a new tab, so
 * the post being written stays; the composer rereads its accounts when the user
 * comes back to this tab.
 */
export function openChannelSettings(query = ""): void {
  window.open(`/settings/channels${query}`, "_blank", "noopener")
  window.dispatchEvent(new Event(CHANNELS_OPENED_EVENT))
}
