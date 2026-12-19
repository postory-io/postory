"use client"

import { useCallback } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { reconnectChannel } from "@/components/connectors/reconnect"
import { useRoster } from "@/components/calendar/heldConnections"
import { notifyXReauth } from "@/services/api"
import { isReadyToPublish, type TokenHealth } from "./scheduleAccountAvailability"

/** What a Publish now check reads of an account: the roster entry or a `ConnectorResponse`. */
export type PublishNowAccount = { id: string; platform?: string | null } & TokenHealth

/**
 * The one check every "Publish now" runs before its confirm,
 * with the composer's answer (`useComposerPublish.handlePublishClick`): a legacy
 * X account opens the reconnect-to-X modal, any other account whose token is not
 * good gets "Reconnect this channel before publishing." with Reconnect now.
 *
 * `usePublishNowCheck()` returns `check(accounts)`: pass accounts or their ids
 * (an id resolves through the calendar's roster, `useRoster`); `true` = go on to
 * the confirm, `false` = the reconnect was shown. An id the roster does not hold
 * passes: the server still refuses what it cannot send.
 */
export function usePublishNowCheck() {
  const { formatMessage } = useIntl()
  const roster = useRoster()
  return useCallback(
    (accounts: ReadonlyArray<PublishNowAccount | string | null | undefined> | PublishNowAccount | string | null | undefined): boolean => {
      const list = Array.isArray(accounts) ? accounts : [accounts]
      for (const entry of list) {
        const account = typeof entry === "string" ? roster.find((c) => c.id === entry) : entry
        if (!account || isReadyToPublish(account)) continue
        if (account.requires_reauth) {
          notifyXReauth()
          return false
        }
        toast.error(formatMessage({ id: "schedule_row.reconnect_before_publishing", defaultMessage: "Reconnect this channel before publishing." }), {
          action: {
            label: formatMessage({ id: "posts.card.reconnect_now", defaultMessage: "Reconnect now" }),
            onClick: () => reconnectChannel({ platform: account.platform, connectionId: account.id }, "publish_now"),
          },
        })
        return false
      }
      return true
    },
    [formatMessage, roster],
  )
}
