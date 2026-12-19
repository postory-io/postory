"use client";

import { useIntl } from "react-intl";
import { Badge } from "@/components/ui/badge";
import { connectorNeedsReconnect } from "@/lib/connectorStatus";
import type { ConnectorResponse } from "@/types/connector";

/**
 * The card's ONE badge slot.
 *
 * The chain below is mutually exclusive and its ORDER is the product rule
 * (suspended wins over reconnect wins over processing …). Mirroring it once, as
 * a machine-readable state, is what lets `ConnectorCard.data.test.tsx`
 * assert the rule instead of the copy that happens to express it today.
 *
 * Account-data state (refreshing, last refresh failed) is
 * deliberately NOT in this chain: it is not a connection problem, it never
 * blocks the account, and pushing it in here would silently outrank a dead
 * token. It lives on its own line — see `ConnectorDataLine`.
 */
export type ConnectorCardState =
  | "suspended"
  | "reconnect"
  | "processing"
  | "error"
  | "stale"
  | "connected";

export interface ConnectorCardFlags {
  isSuspended: boolean;
  isProcessing: boolean;
  isError: boolean;
  hasTokenError: boolean;
  requiresReauth: boolean;
  hasFreshnessWarning: boolean;
  needsReplyReconnect: boolean;
  statusState: ConnectorCardState;
}

export function connectorCardFlags(
  connection: ConnectorResponse,
): ConnectorCardFlags {
  // Paused by the channel cap (1 free + the channels paid this period): can't be
  // used/refreshed/reconnected, only disconnected. Takes visual priority over
  // every other connection state.
  const isSuspended = !!connection.suspended;
  const isProcessing = connection.processing_status === "processing";
  const isError = connection.processing_status === "error";
  const hasTokenError = connectorNeedsReconnect(connection);
  // Legacy OAuth 1.0a X connection: healthy token, but must reconnect via OAuth 2.0
  // before it can be used again. Drives the same reconnect UI with distinct copy.
  const requiresReauth = !!connection.requires_reauth;
  const hasFreshnessWarning =
    connection.processing_status === "completed" &&
    !!(connection.processing_error || connection.processing_error_code);
  // Threads accounts connected before we gained the reply scopes lack reply
  // permission. Show a reconnect prompt so they can enable reply insights +
  // multi-part thread posts. Suppressed when a full reconnect is already being
  // asked for (token error / suspended / processing / error) since that flow
  // re-grants the reply scopes too.
  const needsReplyReconnect =
    connection.platform === "threads" &&
    connection.reply_permission === false &&
    !isSuspended &&
    !hasTokenError &&
    !isProcessing &&
    !isError;

  const statusState: ConnectorCardState = isSuspended
    ? "suspended"
    : hasTokenError
      ? "reconnect"
      : isProcessing
        ? "processing"
        : isError
          ? "error"
          : hasFreshnessWarning
            ? "stale"
            : "connected";

  return {
    isSuspended,
    isProcessing,
    isError,
    hasTokenError,
    requiresReauth,
    hasFreshnessWarning,
    needsReplyReconnect,
    statusState,
  };
}

export function ConnectorStatusBadge({ state }: { state: ConnectorCardState }) {
  const intl = useIntl();
  const common = {
    "data-testid": "connector-status",
    "data-state": state,
  } as const;

  if (state === "suspended") {
    return (
      <Badge variant="wait" size="sm" className="text-xs sm:text-[10px]" {...common}>
        {intl.formatMessage({ id: "connectors.status.suspended", defaultMessage: "Paused" })}
      </Badge>
    );
  }
  if (state === "reconnect") {
    return (
      <Badge variant="wait" size="sm" className="text-xs sm:text-[10px]" {...common}>
        {intl.formatMessage({ id: "connectors.status.reconnect", defaultMessage: "Reconnect needed" })}
      </Badge>
    );
  }
  if (state === "processing") {
    return (
      <Badge variant="outline" size="sm" className="text-xs sm:text-[10px]" {...common}>
        {intl.formatMessage({ id: "connectors.status.processing", defaultMessage: "Analysing posts..." })}
      </Badge>
    );
  }
  if (state === "error") {
    return (
      <Badge variant="block" size="sm" className="text-xs sm:text-[10px]" {...common}>
        {intl.formatMessage({ id: "connectors.status.error", defaultMessage: "Error" })}
      </Badge>
    );
  }
  if (state === "stale") {
    return (
      <Badge variant="wait" size="sm" className="text-xs sm:text-[10px]" {...common}>
        {intl.formatMessage({ id: "connectors.status.stale", defaultMessage: "Data may be stale" })}
      </Badge>
    );
  }
  return (
    <Badge variant="run" size="sm" className="text-xs sm:text-[10px]" {...common}>
      {intl.formatMessage({ id: "connectors.status.connected", defaultMessage: "Connected" })}
    </Badge>
  );
}
