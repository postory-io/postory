import { apiRequest } from "./api";
import { notifyConnectorsChanged } from "./connectors";
import type { ConnectorResponse } from "@/types/connector";

/** Mastodon connect on any server: blank → mastodon.social. */
export function getMastodonAuthUrl(instance?: string) {
  return apiRequest<{ auth_url: string; state: string; instance: string }>("/api/accounts/mastodon/auth-url", {
    method: "POST", body: { instance: instance || null },
  });
}

export async function connectMastodon(code: string, state: string, entryPoint?: string) {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/mastodon/callback", {
    method: "POST", body: { code, state, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}
