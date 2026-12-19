"use client";

import { useCallback } from "react";

import { reconnectChannel } from "@/components/connectors/reconnect";
import { connectKeyFor } from "@/lib/connectablePlatforms";
import type { ConnectorResponse } from "@/types/connector";

export interface UseAccountReconnectOptions {
  /** The account's platform; one with no connect flow gets no reconnect. */
  platform: string | null | undefined;
  /** Instagram only: the row's `auth_variant`, so its own tile reopens. */
  authVariant?: string | null;
  /** The account's row. */
  connectionId?: string | null;
  /** Analytics: which surface the reconnect started from. */
  entryPoint: string;
  /** The account is connected again — the page re-reads what it shows. */
  onReconnected: (connection: ConnectorResponse) => void;
}

/**
 * An account page's reconnect: the one every surface opens (`reconnectChannel`),
 * plus the page's own re-read once it lands. It is what an account page hands
 * its Data drawer, so a start the server refuses until the account is
 * reconnected (`x_user_id_missing` / `platform_user_id_missing`) offers
 * Reconnect there too — the page's "Import data" is the main way in for a
 * revoked account.
 *
 * `reconnect` is undefined where the platform has no connect flow.
 */
export function useAccountReconnect({
  platform,
  authVariant,
  connectionId,
  entryPoint,
  onReconnected,
}: UseAccountReconnectOptions): { reconnect: (() => void) | undefined } {
  const reconnect = useCallback(
    () => reconnectChannel({ platform, authVariant, connectionId }, entryPoint, onReconnected),
    [platform, authVariant, connectionId, entryPoint, onReconnected],
  );
  return { reconnect: connectKeyFor(platform, authVariant) ? reconnect : undefined };
}
