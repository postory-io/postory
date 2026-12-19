import { apiRequest } from "./api";
import { notifyConnectorsChanged } from "./connectors";
import type { ConnectorResponse } from "@/types/connector";

/** YouTube connect: preview-gated on the server, one channel per Google consent. */
export function getYouTubeAuthUrl() {
  return apiRequest<{ auth_url: string }>("/api/accounts/youtube/auth-url");
}

export async function connectYouTube(code: string, state: string, entryPoint?: string) {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/youtube/callback", {
    method: "POST", body: { code, state, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}
