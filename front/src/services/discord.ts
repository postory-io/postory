import { apiRequest } from "./api";
import { notifyConnectorsChanged } from "./connectors";
import type { ConnectorResponse } from "@/types/connector";

/** Discord connect: Postory's bot added to a server the user manages. */
export function getDiscordAuthUrl() {
  return apiRequest<{ auth_url: string }>("/api/accounts/discord/auth-url");
}

export async function connectDiscord(code: string, state: string, entryPoint?: string) {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/discord/callback", {
    method: "POST", body: { code, state, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}
