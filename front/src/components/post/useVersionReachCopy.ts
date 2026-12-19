import { useIntl } from "react-intl"
import { dataPlatformName } from "@/lib/accountDataPlatforms"
import type { ConnectorResponse } from "@/types/connector"
import type { SessionPost } from "@/types/session"
import { accountLabel } from "@/lib/platformNames"

/** A delivery account keeps its own version: its own text or its own thread parts. */
export function hasOwnVersion(post: Pick<SessionPost, "perConnectionSettings">, connectionId: string): boolean {
  const entry = post.perConnectionSettings?.[connectionId]
  // `""` too: an Instagram/Facebook account's own blank caption.
  return typeof entry?.contentOverride === "string" || Boolean(entry?.partsOverride?.length)
}

/**
 * The Studio card's multi-account line in plain words: which accounts the shared
 * text (and an edit of it) goes to, and which have their own version ("Shared text
 * goes to X · Threads, Bluesky have their own version"). Counting text versions only, the card
 * said "Used by all 3 accounts" while Drafts said "Used by 1 of 3 · 2 customized".
 */
export function useVersionReachCopy(
  post: Pick<SessionPost, "perConnectionSettings">,
  connectionIds: string[],
  connectors: ConnectorResponse[],
) {
  const { formatMessage } = useIntl()
  const customizedIds = connectionIds.filter((id) => hasOwnVersion(post, id))
  if (connectionIds.length < 2 || customizedIds.length === 0) {
    return { customizedCount: customizedIds.length, description: undefined }
  }
  const names = (ids: string[]) => {
    const placed = connectors.filter((connector) => ids.includes(connector.id))
    const perPlatform = new Map<string, number>()
    for (const c of placed) perPlatform.set(c.platform, (perPlatform.get(c.platform) ?? 0) + 1)
    return placed
      .map((c) => ((perPlatform.get(c.platform) ?? 0) > 1 ? accountLabel(c) : dataPlatformName(c.platform)))
      .join(", ")
  }
  const sharedIds = connectionIds.filter((id) => !customizedIds.includes(id))
  const description = sharedIds.length === 0
    ? formatMessage({ id: "post_studio.versions.all_own", defaultMessage: "Each channel has its own version" })
    : formatMessage(
      {
        id: "post_studio.versions.reach",
        defaultMessage: "Shared text goes to {shared} · {count, plural, one {{customized} has its own version} other {{customized} have their own version}}",
      },
      { shared: names(sharedIds), customized: names(customizedIds), count: customizedIds.length },
    )
  return { customizedCount: customizedIds.length, description }
}
