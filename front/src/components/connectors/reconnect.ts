"use client";

import { useCallback } from "react";

import { connectKeyFor, type ConnectKey } from "@/lib/connectablePlatforms";
import { launchesInSameTab } from "@/components/connectors/connectLaunch";
import { isComposerOpen, openChannelSettings } from "@/components/post/composerChannels";
import type { ConnectorResponse } from "@/types/connector";

/** The account to reconnect: its network, and where known its row. */
export interface ReconnectTarget {
  platform: string | null | undefined;
  /** Instagram: the row's `auth_variant`, so its own way in reopens (the dialog reads it from the row by its id). */
  authVariant?: string | null;
  /** Which account: the flow prefills its handle and the retry offer reads its failed deliveries. */
  connectionId?: string | null;
}

/** A connected account's row as a target; none (unknown) → Channels. */
export function accountTarget(
  account: Pick<ConnectorResponse, "id" | "platform" | "auth_variant"> | null | undefined,
): ReconnectTarget | null {
  return account ? { platform: account.platform, authVariant: account.auth_variant, connectionId: account.id } : null;
}

export interface ReconnectRequest {
  tile: ConnectKey;
  connectionId: string | null;
  entryPoint: string;
  onConnected?: (connection: ConnectorResponse) => void;
}

let handler: ((request: ReconnectRequest) => void) | null = null;

/** ReconnectHost registers the one dialog every Reconnect opens. */
export function setReconnectHandler(next: ((request: ReconnectRequest) => void) | null): void {
  handler = next;
}

/** Settings → Channels straight into this account's reconnect (`?connect=…&reconnect=1&account=…`). */
export function reconnectQuery(tile: ConnectKey | null, connectionId?: string | null): string {
  if (!tile) return "";
  return `?connect=${tile}&reconnect=1` + (connectionId ? `&account=${encodeURIComponent(connectionId)}` : "");
}

/**
 * Reconnect an account, from any surface: its network's connect flow opens here,
 * over the page, and once it lands every open list reads the accounts again and
 * the account's failed deliveries are offered again (ReconnectHost). With no
 * account named (several need it), Settings → Channels in another tab.
 *
 * In another tab instead, straight into that account's reconnect: a network with
 * no connect flow here, and a flow that would leave this page (X on Android)
 * while a composer holds an unsaved post.
 */
export function reconnectChannel(
  target: ReconnectTarget | null | undefined,
  entryPoint: string,
  onConnected?: (connection: ConnectorResponse) => void,
): void {
  const tile = target ? connectKeyFor(target.platform, target.authVariant) : null;
  if (!tile || !handler || (isComposerOpen() && launchesInSameTab(tile))) {
    openChannelSettings(reconnectQuery(tile, target?.connectionId));
    return;
  }
  handler({
    tile,
    connectionId: target?.connectionId ?? null,
    entryPoint,
    onConnected,
  });
}

/** `reconnectChannel` bound to the surface it starts from (analytics' entry point). */
export function useReconnect(entryPoint: string): (target: ReconnectTarget | null | undefined) => void {
  return useCallback((target) => reconnectChannel(target, entryPoint), [entryPoint]);
}
