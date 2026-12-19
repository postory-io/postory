import { apiRequest } from "./api";
import { notifyConnectorsChanged } from "./connectors";
import type { ConnectorResponse } from "@/types/connector";

/** Pinterest connect: preview-gated on the server. */
export function getPinterestAuthUrl() {
  return apiRequest<{ auth_url: string }>("/api/accounts/pinterest/auth-url");
}

export async function connectPinterest(code: string, state: string, entryPoint?: string) {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/pinterest/callback", {
    method: "POST", body: { code, state, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}
