import type { ConnectorResponse } from "@/types/connector";

interface ConnectorCredentialState {
  token_status?: ConnectorResponse["token_status"] | null;
  requires_reauth?: boolean | null;
}

/** Known credential states that require the user to reconnect the account. */
export function connectorNeedsReconnect(
  connector: ConnectorCredentialState,
): boolean {
  return (
    connector.requires_reauth === true ||
    connector.token_status === "expired" ||
    connector.token_status === "refresh_failed" ||
    connector.token_status === "revoked"
  );
}

type AutoPickConnector = Pick<ConnectorResponse, "id" | "is_plan_paused" | "suspended"> & ConnectorCredentialState;

/**
 * The account a Studio composer writes for while the user has chosen none (and
 * stored none): the first one that can post — not needing a reconnect, not
 * paused or suspended by the plan — in the order the accounts list shows them.
 * One account only: each extra one is a network version that costs credits.
 * Null when none qualifies. (No "default account" reaches the app: the MCP
 * default, `users.mcp_default_connection_id`, is for AI apps only.)
 */
export function autoPickConnectionId(
  connectors: readonly AutoPickConnector[] | null | undefined,
): string | null {
  const usable = connectors?.find(
    (c) => !connectorNeedsReconnect(c) && c.is_plan_paused !== true && c.suspended !== true,
  );
  return usable?.id ?? null;
}
