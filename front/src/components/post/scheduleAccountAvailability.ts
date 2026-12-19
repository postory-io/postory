import { isPublishableNetwork } from "@/lib/networkLimits"
import type { ConnectorResponse } from "@/types/connector"

/**
 * Reminder delivery only creates a notification, so it does not need working
 * platform credentials. Auto-publish does: both an invalid token and an
 * explicit OAuth migration requirement must be treated as reconnect-required.
 */
/** What the token checks read of an account (a roster entry or a `ConnectorResponse`). */
export type TokenHealth = Pick<ConnectorResponse, "token_status" | "requires_reauth">

export function requiresReconnectForAutoPublish(
  connector: TokenHealth,
): boolean {
  return (
    connector.requires_reauth === true ||
    (!!connector.token_status && connector.token_status !== "valid")
  )
}

/**
 * Accounts Publish now can go to (one immediate publish task each): a network
 * the user's catalog lists and has not paused (`isPublishableNetwork`: a
 * preview network only for whom it is open), not suspended by the plan.
 */
export function eligibleMultiPublishConnectors(connectors: ConnectorResponse[]) {
  return connectors.filter((connector) => isPublishableNetwork(connector.platform) && !connector.suspended)
}

/** The account can publish now: its token is good and it needs no reconnect. */
export function isReadyToPublish(connector: TokenHealth) {
  return (
    (!connector.token_status || connector.token_status === "valid") &&
    !connector.requires_reauth
  )
}
