import { apiRequest } from "./api";
import type { ConnectorResponse } from "@/types/connector";

/**
 * Google Business Profile connect, preview-gated on the server:
 * Google's consent, then the business locations to pick. Typed here until the
 * generated contract carries `GoogleBusiness*` (`api.generated.ts`).
 */

export interface GoogleBusinessCandidate {
  /** The location's resource name, `locations/{id}`. */
  id: string;
  name: string;
  address?: string | null;
  already_connected?: boolean;
}

export type GoogleBusinessCallbackResponse =
  | { status: "connected"; connections: ConnectorResponse[] }
  | { status: "select"; grant_id?: string | null; candidates: GoogleBusinessCandidate[] };

/** The refusals the callback names by code (`ApiError.code`). */
export const GOOGLE_BUSINESS_ERROR = {
  stateInvalid: "google_business_state_invalid",
  /** Google has not opened the Business Profile APIs to Postory (quota 0 until it approves). */
  apiUnavailable: "google_business_api_unavailable",
  networkNotAvailable: "network_not_available",
} as const;

export function getGoogleBusinessAuthUrl() {
  return apiRequest<{ auth_url: string; state: string }>("/api/accounts/google_business/auth-url");
}

export function googleBusinessCallback(code: string, state: string, entryPoint?: string) {
  return apiRequest<GoogleBusinessCallbackResponse>("/api/accounts/google_business/callback", {
    method: "POST", body: { code, state, entry_point: entryPoint },
  });
}

export function googleBusinessSelect(grantId: string, ids: readonly string[]) {
  return apiRequest<{ connections: ConnectorResponse[] }>("/api/accounts/google_business/select", {
    method: "POST", body: { grant_id: grantId, ids },
  });
}
