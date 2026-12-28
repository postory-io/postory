"use client";

import { useEffect, useState } from "react";
import { useIntl } from "react-intl";

import { PlatformConnectModal } from "@/components/connectors/PlatformConnectModal";
import { offerFailedDeliveryRetry } from "@/components/connectors/failedDeliveryRetry";
import { reconnectHandleFor } from "@/components/connectors/platformConnectConfig";
import type { ReconnectRequest } from "@/components/connectors/reconnect";
import { useOfferedConnectKeys } from "@/components/connectors/useOfferedConnectKeys";
import { connectKeyFor, offeredKeyFor } from "@/lib/connectablePlatforms";
import { listConnectors, notifyConnectorsChanged } from "@/services/connectors";
import type { ConnectorResponse } from "@/types/connector";

interface ReconnectDialogProps {
  request: ReconnectRequest | null;
  onClose: () => void;
}

/**
 * The one reconnect every surface opens (`reconnectChannel`): the account's
 * connect flow over the page, the same drawer Settings → Channels opens. A
 * request that names the account reads its row first, for its Instagram way in
 * and the handle a network's sign-in asks for. Once connected: every open list reads the
 * accounts again, its failed deliveries are offered again, and the surface's
 * own `onConnected` runs.
 */
export function ReconnectDialog({ request, onClose }: ReconnectDialogProps) {
  const intl = useIntl();
  const offered = useOfferedConnectKeys();
  const [row, setRow] = useState<{ request: ReconnectRequest; connection: ConnectorResponse | undefined } | null>(null);

  useEffect(() => {
    if (!request?.connectionId) return;
    let cancelled = false;
    listConnectors()
      .then((res) => { if (!cancelled) setRow({ request, connection: res.connectors.find((c) => c.id === request.connectionId) }); })
      // The network's own flow still reconnects it, its handle unfilled.
      .catch(() => { if (!cancelled) setRow({ request, connection: undefined }); });
    return () => { cancelled = true; };
  }, [request]);

  if (!request) return null;
  const read = row?.request === request ? row : null;
  if (request.connectionId && !read) return null;
  const connection = read?.connection;
  const own = (connection && connectKeyFor(connection.platform, connection.auth_variant)) || request.tile;
  const tile = offeredKeyFor(own, offered) ?? own;

  return (
    <PlatformConnectModal
      key={`${tile}:${request.connectionId ?? ""}`}
      platform={tile}
      open
      initialHandle={reconnectHandleFor(tile, connection)}
      onOpenChange={(open) => { if (!open) onClose(); }}
      manageUrl={connection?.manage_url}
      reconnecting={connection}
      entryPoint={request.entryPoint}
      onConnected={(connected) => {
        notifyConnectorsChanged();
        void offerFailedDeliveryRetry(connected, intl);
        request.onConnected?.(connected);
      }}
    />
  );
}
