"use client"

import { useIntl } from "react-intl"
import { accountTarget, reconnectChannel } from "@/components/connectors/reconnect"
import type { ConnectorResponse } from "@/types/connector"

/**
 * An account row's Reconnect: one real button. It opens the account's connect
 * flow over the composer (`reconnectChannel`), so the post being written stays
 * and the row reads the account again once it is back. It may sit inside a
 * row's label, so its click must not toggle the row.
 */
export function ReconnectAccountButton({ id, connector }: { id?: string; connector: Pick<ConnectorResponse, "id" | "platform" | "auth_variant"> }) {
  const intl = useIntl()
  return (
    <button
      id={id}
      type="button"
      onClick={(event) => {
        event.preventDefault()
        event.stopPropagation()
        reconnectChannel(accountTarget(connector), "composer")
      }}
      className="inline-flex items-center gap-1 rounded-lg border border-destructive/30 bg-destructive/10 px-2 py-0.5 text-[11px] text-block-text hover:bg-destructive/20"
    >
      {intl.formatMessage({ id: "schedule_row.reconnect", defaultMessage: "Reconnect" })}
    </button>
  )
}
