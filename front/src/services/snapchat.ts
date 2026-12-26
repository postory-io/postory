import { apiRequest } from "./api";
import { notifyConnectorsChanged } from "./connectors";
import type { ConnectorResponse } from "@/types/connector";

/** Snapchat connect (a Public Profile): preview-gated on the server. */
export function getSnapchatAuthUrl() {
  return apiRequest<{ auth_url: string }>("/api/accounts/snapchat/auth-url");
}

export async function connectSnapchat(code: string, state: string, entryPoint?: string) {
  const connected = await apiRequest<ConnectorResponse>("/api/accounts/snapchat/callback", {
    method: "POST", body: { code, state, entry_point: entryPoint },
  });
  notifyConnectorsChanged();
  return connected;
}
